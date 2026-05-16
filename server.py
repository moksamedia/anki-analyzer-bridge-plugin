"""Local HTTP server exposing Anki card/deck JSON to companion web apps.

Threading: the HTTP server runs on a daemon thread. Each request handler
that touches the Anki collection marshals work onto the Qt main thread via
mw.taskman.run_on_main + concurrent.futures.Future. The handler blocks
until the main thread returns.
"""
from __future__ import annotations

import concurrent.futures
import functools
import json
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from aqt import mw

from .context.card_context import build_card_context
from .context.deck_summary import (
    get_or_build_summary,
    refresh_summary,
    all_cached_summaries,
)


_server_lock = threading.Lock()
_server: ThreadingHTTPServer | None = None
_server_thread: threading.Thread | None = None


def _config() -> dict[str, Any]:
    return mw.addonManager.getConfig(_package_name()) or {}


def _package_name() -> str:
    return mw.addonManager.addonFromModule(__name__)


def _on_main(timeout: float) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator: run wrapped function on Anki's main thread, block until it returns."""
    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            fut: concurrent.futures.Future = concurrent.futures.Future()

            def runner() -> None:
                try:
                    fut.set_result(fn(*args, **kwargs))
                except Exception as e:
                    fut.set_exception(e)

            mw.taskman.run_on_main(runner)
            return fut.result(timeout=timeout)
        return wrapper
    return decorator


# --- collection access (all must run on main thread) ---------------------


def _list_decks_impl() -> list[dict[str, Any]]:
    return [{"id": d.id, "name": d.name} for d in mw.col.decks.all_names_and_ids()]


def _current_card_impl(cfg: dict) -> dict[str, Any] | None:
    if mw.reviewer is None or mw.reviewer.card is None:
        return None
    return build_card_context(mw.reviewer.card, cfg)


def _card_impl(card_id: int, cfg: dict) -> dict[str, Any] | None:
    try:
        card = mw.col.get_card(card_id)
    except Exception:
        return None
    return build_card_context(card, cfg)


def _deck_summary_impl(deck_id: int, cfg: dict) -> dict[str, Any]:
    return get_or_build_summary(deck_id, cfg)


def _deck_refresh_impl(deck_id: int, cfg: dict) -> dict[str, Any]:
    return refresh_summary(deck_id, cfg)


def _health_impl() -> dict[str, Any]:
    return {
        "ok": True,
        "collection_loaded": mw.col is not None,
        "current_card_id": mw.reviewer.card.id if (mw.reviewer and mw.reviewer.card) else None,
    }


# --- request handler -----------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    server_version = "AnkiAIBridge/0.1"

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        # Suppress default stderr logging; Anki users don't need request spam.
        return

    def _cors_headers(self) -> None:
        cfg = _config()
        origin = cfg.get("allow_origins", "*")
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def _send_json(self, status: int, body: Any) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self._cors_headers()
        self.end_headers()
        self.wfile.write(data)

    def _send_error(self, status: int, message: str) -> None:
        self._send_json(status, {"error": message})

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors_headers()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def _dispatch(self, method: str) -> None:
        cfg = _config()
        timeout = float(cfg.get("main_thread_timeout_secs", 15))
        path = self.path.split("?", 1)[0]
        parts = [p for p in path.split("/") if p]

        try:
            if method == "GET" and parts == ["health"]:
                result = _on_main(timeout)(_health_impl)()
                self._send_json(200, result)
                return

            if method == "GET" and parts == ["decks"]:
                result = _on_main(timeout)(_list_decks_impl)()
                self._send_json(200, result)
                return

            if method == "GET" and parts == ["current-card"]:
                if mw.col is None:
                    self._send_error(503, "Collection not loaded")
                    return
                result = _on_main(timeout)(_current_card_impl)(cfg)
                if result is None:
                    self._send_error(404, "No card currently in review")
                    return
                self._send_json(200, result)
                return

            if method == "GET" and len(parts) == 2 and parts[0] == "card":
                try:
                    card_id = int(parts[1])
                except ValueError:
                    self._send_error(400, "Invalid card id")
                    return
                if mw.col is None:
                    self._send_error(503, "Collection not loaded")
                    return
                result = _on_main(timeout)(_card_impl)(card_id, cfg)
                if result is None:
                    self._send_error(404, f"Card {card_id} not found")
                    return
                self._send_json(200, result)
                return

            if method == "GET" and len(parts) == 3 and parts[0] == "deck" and parts[2] == "summary":
                try:
                    deck_id = int(parts[1])
                except ValueError:
                    self._send_error(400, "Invalid deck id")
                    return
                if mw.col is None:
                    self._send_error(503, "Collection not loaded")
                    return
                result = _on_main(timeout)(_deck_summary_impl)(deck_id, cfg)
                self._send_json(200, result)
                return

            if method == "POST" and len(parts) == 3 and parts[0] == "deck" and parts[2] == "refresh":
                try:
                    deck_id = int(parts[1])
                except ValueError:
                    self._send_error(400, "Invalid deck id")
                    return
                if mw.col is None:
                    self._send_error(503, "Collection not loaded")
                    return
                result = _on_main(timeout)(_deck_refresh_impl)(deck_id, cfg)
                self._send_json(200, result)
                return

            if method == "GET" and parts == ["deck-summaries"]:
                result = all_cached_summaries()
                self._send_json(200, result)
                return

            self._send_error(404, f"Unknown route: {method} {path}")
        except concurrent.futures.TimeoutError:
            self._send_error(504, f"Main thread did not respond within {timeout}s")
        except Exception as e:
            trace = traceback.format_exc()
            print(f"[anki-ai-bridge] handler error: {e}\n{trace}")
            self._send_error(500, str(e))


# --- server lifecycle ----------------------------------------------------


def start_server() -> None:
    """Bind and start the HTTP server on a daemon thread. Idempotent."""
    global _server, _server_thread
    with _server_lock:
        if _server is not None:
            return
        cfg = _config()
        host = cfg.get("host", "127.0.0.1")
        port = int(cfg.get("port", 8766))
        try:
            _server = ThreadingHTTPServer((host, port), _Handler)
        except OSError as e:
            print(f"[anki-ai-bridge] could not bind {host}:{port} — {e}")
            _server = None
            return
        _server_thread = threading.Thread(
            target=_server.serve_forever,
            name="anki-ai-bridge",
            daemon=True,
        )
        _server_thread.start()
        print(f"[anki-ai-bridge] listening on http://{host}:{port}")


def stop_server() -> None:
    global _server, _server_thread
    with _server_lock:
        if _server is None:
            return
        try:
            _server.shutdown()
            _server.server_close()
        finally:
            _server = None
            _server_thread = None

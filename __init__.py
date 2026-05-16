"""Anki addon entrypoint: starts an HTTP server that exposes card/deck data."""
from __future__ import annotations

from aqt import gui_hooks

from .server import start_server, stop_server


def _on_profile_loaded() -> None:
    # Wait for the collection to be open before serving any requests.
    start_server()


def _on_profile_will_close() -> None:
    stop_server()


gui_hooks.profile_did_open.append(_on_profile_loaded)
gui_hooks.profile_will_close.append(_on_profile_will_close)

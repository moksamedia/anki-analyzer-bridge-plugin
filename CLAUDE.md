# AI Bridge — Anki addon

Local HTTP server that exposes Anki card scheduling, FSRS memory state, review history, and cached deck summaries to companion tools. Pairs with `anki-ai-analysis` but does not depend on it. Used by `anki-analyzer`'s "Current card" tab.

## Install / dev workflow

```sh
ln -s /Users/andrew/Development/anki-ai-bridge \
  "/Users/andrew/Library/Application Support/Anki2/addons21/anki_ai_bridge"
```

Restart Anki. Server starts on `http://127.0.0.1:8766` when a profile is loaded.

```sh
python3 -m compileall -q .   # syntax check
```

## Architecture

- `__init__.py` — `gui_hooks.profile_did_open` → `start_server()`, `profile_will_close` → `stop_server()`. Server only runs while a collection is open.
- `server.py` — `ThreadingHTTPServer` on a daemon thread. Every handler that touches `mw.col` is wrapped in `_on_main(timeout)`, which posts the work to Qt's main thread via `mw.taskman.run_on_main` and blocks the worker thread on a `concurrent.futures.Future` until the main thread returns a result. This is the same pattern AnkiConnect uses; raw multi-threaded SQLite access would be unsafe.
- `context/` — duplicated from `anki-ai-analysis/context/`. Cross-addon imports are fragile; the modules are small enough that hand-syncing is easier than a shared package.

## API surface

Full payload shapes documented in `README.md`. Endpoints:

| Method | Path | Returns |
|---|---|---|
| GET | `/health` | server + collection state |
| GET | `/decks` | all decks (id, name) |
| GET | `/current-card` | card on screen in reviewer (404 if no review) |
| GET | `/card/{id}` | per-card context with FSRS, history, siblings |
| GET | `/deck/{id}/summary` | cached deck summary (builds on first hit) |
| POST | `/deck/{id}/refresh` | force-recompute one deck |
| GET | `/deck-summaries` | all cached summaries (debug) |

CORS is permissive by default (`Access-Control-Allow-Origin: *`) so any localhost web app can talk to the bridge; restrict via `allow_origins` in `config.json`.

## Key design decisions

- **Why a separate addon and not AnkiConnect?** AnkiConnect's `cardsInfo` does not expose `card.memory_state` (FSRS D / S), FSRS retrievability, or sampled D / S percentiles. Forking AnkiConnect to add them would diverge from upstream forever; the bridge runs alongside AnkiConnect on a different port (8766 vs 8765).
- **`_on_main(timeout)` is the load-bearing primitive.** SQLite access is main-thread-only in Anki; the decorator marshals each handler onto the Qt event loop while the HTTP request thread blocks on the future. The `main_thread_timeout_secs` config caps how long a request waits before returning 504.
- **Server lifecycle is profile-scoped.** `profile_did_open` → start, `profile_will_close` → stop. Profile switches see a brief restart blip but never expose an invalid `mw.col` to handlers.
- **`context/` is duplicated, not shared.** See `anki-ai-analysis/CLAUDE.md` — the modules are small and stable; cross-addon Python imports are fragile.

## Related projects

- `../anki-ai-analysis/` — sibling Anki addon with the in-reviewer chat. Source of the duplicated `context/` modules.
- `../anki-analyzer/` — Vue web app consumer. Its `useAnkiBridge.js` calls these endpoints from the "Current card" tab.

## Manual test plan

After restarting Anki:

```sh
curl -s http://127.0.0.1:8766/health | python3 -m json.tool
curl -s http://127.0.0.1:8766/decks | python3 -m json.tool
curl -s http://127.0.0.1:8766/current-card | python3 -m json.tool   # during review
```

Watch for `504` if a request times out — usually means Anki is in a long-running sync or backup.

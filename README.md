# AI Bridge — Anki addon

Exposes a local HTTP API for companion AI tools (notably the `anki-analyzer` web app). Pairs with `anki-ai-analysis` but does not depend on it.

## Install (dev)

```sh
ln -s /Users/andrew/Development/anki-ai-bridge \
  "/Users/andrew/Library/Application Support/Anki2/addons21/anki_ai_bridge"
```

Restart Anki. The server starts when a profile is loaded and stops when the profile closes. Default address: `http://127.0.0.1:8766`.

## API

Base URL: `http://{host}:{port}` (defaults `127.0.0.1:8766`).

All responses are JSON. Errors use HTTP status codes with `{"error": "..."}` bodies.

### `GET /health`

Liveness probe + minimal collection state.

```json
{ "ok": true, "collection_loaded": true, "current_card_id": 1700230353732 }
```

### `GET /decks`

```json
[ { "id": 1, "name": "Default" }, { "id": 17234, "name": "LRZTP" }, … ]
```

### `GET /current-card`

The card currently on screen in the reviewer, or `404` if no review is active.

Response shape: see `/card/{id}` below.

### `GET /card/{card_id}`

Per-card context. Same payload shape as `anki-ai-analysis` uses internally.

```json
{
  "captured_at": 1747422000,
  "deck": "LRZTP::05",
  "deck_id": 1700123456789,
  "note": {
    "id": 1700230353000,
    "notetype": "Basic+Reverse",
    "tags": ["chapter5", "vessel"],
    "fields": { "Front": "ཆུ་ཟོམ", "Back": "water bucket", "Morphemes": "…" }
  },
  "card": {
    "id": 1700230353732,
    "template": "Card 1",
    "queue": "review",
    "ivl_days": 50,
    "due": 19850,
    "reps": 8,
    "lapses": 2,
    "ease_factor_pct": 240.0
  },
  "scheduling": {
    "scheduler": "fsrs",
    "stability_days": 24.0,
    "difficulty": 8.4,
    "desired_retention": 0.9
  },
  "history": [
    { "timestamp_ms": …, "button": "Again", "interval_days_after": 0,
      "interval_days_before": 1, "ease_factor_pct": 250.0,
      "time_taken_secs": 6.9, "review_type": "learn" },
    …
  ],
  "siblings": [
    { "template": "Card 2 (reverse)", "queue": "review", "ivl_days": 30,
      "lapses": 1, "reps": 8 }
  ]
}
```

For SM-2 decks, `scheduling` returns `{ "scheduler": "sm2", "ease_factor": 240.0, "ivl_days": 50 }`.

### `GET /deck/{deck_id}/summary`

Cached deck summary; built on first request. Includes counts, interval/ease/lapse percentiles, top leeches, FSRS params (if FSRS enabled), FSRS D/S percentiles (sampled), recent review velocity.

```json
{
  "name": "LRZTP::05",
  "computed_at": 1747422000,
  "counts": { "new": 312, "learning": 84, "review": 4210, "suspended": 7, "buried": 0 },
  "interval_percentiles_days": { "min": 1, "p25": 4, "p50": 21, "p75": 90, "p95": 365, "max": 1200, "mean": 67.4 },
  "ease_percentiles_pct": { … },
  "lapse_percentiles": { … },
  "top_leeches": [ { "card_id": …, "note_id": …, "lapses": 12, "sort_field": "…" }, … ],
  "review_velocity": { "window_days": 14, "review_count": 1842, "reviews_per_day": 131.6,
                       "again_rate": 0.12, "retention_estimate": 0.88 },
  "fsrs": { "param_key": "fsrsParams6", "params": [0.4, 0.6, …], "desired_retention": 0.9 },
  "fsrs_card_stats": {
    "difficulty_percentiles": { "min": 1.2, "p25": 3.8, "p50": 5.4, "p75": 7.1, "p95": 9.0, "max": 10, "mean": 5.6 },
    "difficulty_sample_size": 300,
    "stability_percentiles_days": { … }
  }
}
```

### `POST /deck/{deck_id}/refresh`

Recomputes and persists the deck summary for that deck. Body ignored. Returns the new summary.

### `GET /deck-summaries`

Returns the entire cached `deck_summary.json` (all decks). Useful for the web app to show what's been cached.

## Threading model

The HTTP server runs on a daemon `threading.Thread`. Each request handler that touches `mw.col` marshals the work onto Anki's Qt main thread via `mw.taskman.run_on_main`, blocking on a `concurrent.futures.Future` until the main thread returns. This is the same pattern AnkiConnect uses; raw multi-threaded SQLite access would be unsafe.

If the main thread is busy (e.g., a long-running sync), requests will block. The `main_thread_timeout_secs` config (default 15) caps how long a request waits before returning `504`.

## CORS

Default `Access-Control-Allow-Origin: *` so any localhost web app can talk to the bridge. Restrict via the `allow_origins` config field.

## Why a separate addon and not AnkiConnect?

AnkiConnect's `cardsInfo` doesn't expose FSRS memory state, stability percentiles, or FSRS retrievability — all of which the analyzer wants. Forking AnkiConnect to add these would diverge from upstream; this addon keeps a clean separation and runs alongside AnkiConnect on a different port (8766 vs 8765).

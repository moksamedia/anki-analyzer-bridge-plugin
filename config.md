# AI Bridge — configuration

- **host** — Interface to bind. Default `127.0.0.1` (local connections only — recommended). Set to `0.0.0.0` only if you need to reach Anki from another machine on your LAN.
- **port** — TCP port for the HTTP server. Default `8766` (AnkiConnect uses `8765`).
- **allow_origins** — `Access-Control-Allow-Origin` header value. Default `*` so any local web app can talk to the bridge. Set to a specific origin (e.g., `http://localhost:5173`) to restrict.
- **include_revlog_entries** — Per-card review history entries returned per call.
- **strip_html_in_fields** — Strip HTML from note fields before serializing.
- **max_field_length** — Truncate any single field longer than this (characters).
- **deck_summary_top_leeches** — Top-N high-lapse cards included in each deck summary.
- **deck_summary_recent_days** — Window for the deck velocity/retention metric.
- **deck_summary_difficulty_sample** — FSRS D/S percentile sample size. Set `0` to skip.
- **main_thread_timeout_secs** — How long an HTTP request will wait for the Anki main thread to answer before returning 503. Raise if you see timeouts on huge collections.

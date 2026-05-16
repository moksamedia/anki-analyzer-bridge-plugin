"""Compact deck-level summary cached in user_files/deck_summary.json.

Mirrors anki-ai-analysis/context/deck_summary.py with the async refresh path
replaced by a synchronous `refresh_summary` since HTTP requests already run
off-thread (and marshal back to main for collection access).
"""
from __future__ import annotations

import json
import os
import statistics
import time
from typing import Any, Optional

from aqt import mw


def _addon_dir() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _cache_path() -> str:
    user_files = os.path.join(_addon_dir(), "user_files")
    os.makedirs(user_files, exist_ok=True)
    return os.path.join(user_files, "deck_summary.json")


def _load_cache() -> dict[str, Any]:
    path = _cache_path()
    if not os.path.exists(path):
        return {"generated_at": 0, "decks": {}}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {"generated_at": 0, "decks": {}}


def _save_cache(cache: dict[str, Any]) -> None:
    with open(_cache_path(), "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=2, ensure_ascii=False)


def _percentiles(values: list[float]) -> dict[str, float]:
    if not values:
        return {}
    values = sorted(values)
    n = len(values)

    def pct(p: float) -> float:
        idx = int(round(p * (n - 1)))
        return values[idx]

    return {
        "min": values[0],
        "p25": pct(0.25),
        "p50": pct(0.50),
        "p75": pct(0.75),
        "p95": pct(0.95),
        "max": values[-1],
        "mean": statistics.fmean(values),
    }


def _descendant_deck_ids(col, did: int) -> list[int]:
    deck = col.decks.get(did)
    if not deck:
        return [did]
    name = deck["name"]
    out = [did]
    for d in col.decks.all_names_and_ids():
        if d.name == name or d.name.startswith(name + "::"):
            if d.id != did:
                out.append(d.id)
    return out


def _fsrs_card_percentiles(col, deck_ids: list[int], max_sample: int) -> dict[str, Any]:
    if max_sample <= 0:
        return {}
    placeholders = ",".join("?" for _ in deck_ids)
    rows = col.db.all(
        f"SELECT id FROM cards WHERE did IN ({placeholders}) AND queue >= 0 "
        f"ORDER BY RANDOM() LIMIT ?",
        *deck_ids, max_sample,
    )
    difficulties: list[float] = []
    stabilities: list[float] = []
    for (cid,) in rows:
        try:
            c = col.get_card(cid)
        except Exception:
            continue
        ms = getattr(c, "memory_state", None)
        if ms is None:
            continue
        d = getattr(ms, "difficulty", None)
        s = getattr(ms, "stability", None)
        if d is not None:
            difficulties.append(float(d))
        if s is not None:
            stabilities.append(float(s))
    out: dict[str, Any] = {}
    if difficulties:
        out["difficulty_percentiles"] = _percentiles(difficulties)
        out["difficulty_sample_size"] = len(difficulties)
    if stabilities:
        out["stability_percentiles_days"] = _percentiles(stabilities)
    return out


def _fsrs_params(col, did: int) -> Optional[dict[str, Any]]:
    try:
        conf = col.decks.config_dict_for_deck_id(did)
    except Exception:
        return None
    if not conf:
        return None
    for key in ("fsrsParams6", "fsrsParams5", "fsrsWeights"):
        if key in conf and conf[key]:
            return {
                "param_key": key,
                "params": list(conf[key]),
                "desired_retention": conf.get("desiredRetention"),
            }
    return {"param_key": None, "params": None, "desired_retention": conf.get("desiredRetention")}


def _build_for_deck(col, did: int, cfg: dict) -> dict[str, Any]:
    ids = _descendant_deck_ids(col, did)
    placeholders = ",".join("?" for _ in ids)

    counts_rows = col.db.all(
        f"SELECT queue, COUNT(*) FROM cards WHERE did IN ({placeholders}) GROUP BY queue",
        *ids,
    )
    counts: dict[str, int] = {"new": 0, "learning": 0, "review": 0, "suspended": 0, "buried": 0}
    queue_map = {0: "new", 1: "learning", 2: "review", 3: "learning",
                 -1: "suspended", -2: "buried", -3: "buried"}
    for q, c in counts_rows:
        counts[queue_map.get(q, "other")] = counts.get(queue_map.get(q, "other"), 0) + c

    review_ivls = [r[0] for r in col.db.all(
        f"SELECT ivl FROM cards WHERE did IN ({placeholders}) AND queue = 2", *ids)]
    factors = [r[0] / 10.0 for r in col.db.all(
        f"SELECT factor FROM cards WHERE did IN ({placeholders}) AND queue = 2 AND factor > 0", *ids)]
    lapse_counts = [r[0] for r in col.db.all(
        f"SELECT lapses FROM cards WHERE did IN ({placeholders}) AND lapses > 0", *ids)]

    top_n = cfg.get("deck_summary_top_leeches", 10)
    leech_rows = col.db.all(
        f"""
        SELECT c.id, c.nid, c.lapses, n.sfld
        FROM cards c JOIN notes n ON n.id = c.nid
        WHERE c.did IN ({placeholders}) AND c.lapses > 0
        ORDER BY c.lapses DESC LIMIT ?
        """,
        *ids, top_n,
    )
    top_leeches = [
        {"card_id": cid, "note_id": nid, "lapses": lap, "sort_field": (sfld or "")[:120]}
        for cid, nid, lap, sfld in leech_rows
    ]

    recent_days = cfg.get("deck_summary_recent_days", 14)
    cutoff_ms = int((time.time() - recent_days * 86400) * 1000)
    velocity_rows = col.db.all(
        f"""
        SELECT r.ease FROM revlog r
        JOIN cards c ON c.id = r.cid
        WHERE c.did IN ({placeholders}) AND r.id >= ? AND r.type IN (0,1,2)
        """,
        *ids, cutoff_ms,
    )
    review_count = len(velocity_rows)
    pass_count = sum(1 for (e,) in velocity_rows if e >= 2)
    again_count = sum(1 for (e,) in velocity_rows if e == 1)

    fsrs_info = _fsrs_params(col, did)
    fsrs_card_stats: dict[str, Any] = {}
    if fsrs_info and fsrs_info.get("params"):
        sample_cap = int(cfg.get("deck_summary_difficulty_sample", 300))
        fsrs_card_stats = _fsrs_card_percentiles(col, ids, sample_cap)

    deck = col.decks.get(did)
    return {
        "name": deck["name"] if deck else f"deck:{did}",
        "computed_at": int(time.time()),
        "counts": counts,
        "interval_percentiles_days": _percentiles([float(v) for v in review_ivls]),
        "ease_percentiles_pct": _percentiles(factors),
        "lapse_percentiles": _percentiles([float(v) for v in lapse_counts]) if lapse_counts else {},
        "top_leeches": top_leeches,
        "review_velocity": {
            "window_days": recent_days,
            "review_count": review_count,
            "reviews_per_day": review_count / recent_days if recent_days else 0,
            "again_rate": (again_count / review_count) if review_count else None,
            "retention_estimate": (pass_count / review_count) if review_count else None,
        },
        "fsrs": fsrs_info,
        "fsrs_card_stats": fsrs_card_stats,
    }


def get_or_build_summary(did: int, cfg: dict) -> dict[str, Any]:
    cache = _load_cache()
    key = str(did)
    if key in cache["decks"]:
        return cache["decks"][key]
    summary = _build_for_deck(mw.col, did, cfg)
    cache["decks"][key] = summary
    cache["generated_at"] = int(time.time())
    _save_cache(cache)
    return summary


def refresh_summary(did: int, cfg: dict) -> dict[str, Any]:
    """Force-recompute a single deck's summary and persist it."""
    cache = _load_cache()
    summary = _build_for_deck(mw.col, did, cfg)
    cache["decks"][str(did)] = summary
    cache["generated_at"] = int(time.time())
    _save_cache(cache)
    return summary


def all_cached_summaries() -> dict[str, Any]:
    return _load_cache()

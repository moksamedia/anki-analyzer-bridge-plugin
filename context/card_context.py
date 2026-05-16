"""Extract a JSON-serializable context dict from a card.

Mirrors anki-ai-analysis/context/card_context.py; kept in sync by hand.
"""
from __future__ import annotations

import re
import time
from typing import Any

from aqt import mw
from anki.cards import Card


_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _strip_html(text: str) -> str:
    return _WS_RE.sub(" ", _TAG_RE.sub(" ", text)).strip()


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + f"… [truncated, original {len(text)} chars]"


def _format_field(value: str, strip_html: bool, limit: int) -> str:
    if strip_html:
        value = _strip_html(value)
    return _truncate(value, limit)


def _fsrs_state(card: Card) -> dict[str, Any]:
    ms = getattr(card, "memory_state", None)
    if ms is None:
        return {
            "scheduler": "sm2",
            "ease_factor": card.factor / 10.0,
            "ivl_days": card.ivl,
        }
    return {
        "scheduler": "fsrs",
        "stability_days": getattr(ms, "stability", None),
        "difficulty": getattr(ms, "difficulty", None),
        "desired_retention": getattr(card, "desired_retention", None),
    }


def _queue_label(queue: int) -> str:
    return {
        -3: "user_buried",
        -2: "sched_buried",
        -1: "suspended",
        0: "new",
        1: "learning",
        2: "review",
        3: "day_learning",
        4: "preview",
    }.get(queue, f"unknown({queue})")


def _card_history(card_id: int, limit: int) -> list[dict[str, Any]]:
    rows = mw.col.db.all(
        """
        SELECT id, ease, ivl, lastIvl, factor, time, type
        FROM revlog WHERE cid = ? ORDER BY id DESC LIMIT ?
        """,
        card_id,
        limit,
    )
    button_label = {1: "Again", 2: "Hard", 3: "Good", 4: "Easy"}
    type_label = {0: "learn", 1: "review", 2: "relearn", 3: "cram", 4: "manual", 5: "rescheduled"}
    out = []
    for rid, ease, ivl, last_ivl, factor, t_ms, rtype in rows:
        out.append({
            "timestamp_ms": rid,
            "button": button_label.get(ease, str(ease)),
            "interval_days_after": ivl,
            "interval_days_before": last_ivl,
            "ease_factor_pct": factor / 10.0 if factor else None,
            "time_taken_secs": t_ms / 1000.0,
            "review_type": type_label.get(rtype, str(rtype)),
        })
    return list(reversed(out))


def _siblings(note, current_cid: int) -> list[dict[str, Any]]:
    out = []
    for c in note.cards():
        if c.id == current_cid:
            continue
        try:
            tmpl_name = c.template()["name"]
        except Exception:
            tmpl_name = "?"
        out.append({
            "template": tmpl_name,
            "queue": _queue_label(c.queue),
            "ivl_days": c.ivl,
            "lapses": c.lapses,
            "reps": c.reps,
        })
    return out


def build_card_context(card: Card, cfg: dict) -> dict[str, Any]:
    note = card.note()
    notetype = note.note_type()
    strip_html = cfg.get("strip_html_in_fields", True)
    field_limit = cfg.get("max_field_length", 4000)

    fields = {fld["name"]: _format_field(note[fld["name"]], strip_html, field_limit)
              for fld in notetype["flds"]}

    try:
        tmpl_name = card.template()["name"]
    except Exception:
        tmpl_name = "?"

    deck = mw.col.decks.get(card.did)
    deck_name = deck["name"] if deck else f"deck:{card.did}"

    return {
        "captured_at": int(time.time()),
        "deck": deck_name,
        "deck_id": card.did,
        "note": {
            "id": note.id,
            "notetype": notetype["name"],
            "tags": note.tags,
            "fields": fields,
        },
        "card": {
            "id": card.id,
            "template": tmpl_name,
            "queue": _queue_label(card.queue),
            "ivl_days": card.ivl,
            "due": card.due,
            "reps": card.reps,
            "lapses": card.lapses,
            "ease_factor_pct": card.factor / 10.0 if card.factor else None,
        },
        "scheduling": _fsrs_state(card),
        "history": _card_history(card.id, cfg.get("include_revlog_entries", 50)),
        "siblings": _siblings(note, card.id),
    }

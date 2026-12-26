"""Round-robin scheduler.

Rules encoded here:
1. Every registered user gets ONE pending assignment at a time.
2. When a helper confirms (clicks "I did it"), the assignment closes and the
   target's slot counter increments. Once `slots_needed` helpers have clicked
   for a target, the target flips to `ready` and enters the daily draw.
3. Once per `deadline_hours`, the scheduler picks the oldest `ready` target as
   the winner and returns it so the bot can broadcast it.
4. Targets that run past their deadline while still `open` are expired and
   their owner is told to re-enter.
"""

from __future__ import annotations

import asyncio
import logging
import time

import db

log = logging.getLogger("scheduler")


def assign_if_idle(helper_id: int, own_code: str | None = None) -> dict | None:
    """Hand a helper their next pending target (or None if queue is empty)."""
    if db.pending_assignment(helper_id):
        return None
    t = db.next_open_target(exclude_user=helper_id, exclude_code=own_code, helper_id=helper_id)
    if not t:
        return None
    return db.assign_helper(helper_id, t["id"], t["code"])


def tick(force_winner: bool = False) -> dict:
    """One scheduler pass. Returns what changed so the bot can broadcast."""
    out = {"expired": 0, "winner": None, "ready": []}
    out["expired"] = db.expire_stale()
    out["ready"] = [dict(r) for r in db.queue_ready()]
    last = int(db.get_state("last_winner_at", "0") or 0)
    if force_winner or time.time() - last >= 24 * 3600:
        w = db.pick_daily_winner()
        if w:
            out["winner"] = w
    return out


async def loop(on_event) -> None:
    """Background loop. `on_event(kind, payload)` is awaited for broadcasts."""
    while True:
        try:
            res = tick()
            if res["expired"]:
                await on_event("expired", res["expired"])
            for t in res["ready"]:
                await on_event("ready", t)
            if res["winner"]:
                await on_event("winner", res["winner"])
        except Exception:
            log.exception("scheduler tick failed")
        await asyncio.sleep(60)

"""Round-robin scheduler + cheat detection.

Rules encoded here:
1. Every registered user gets ONE pending assignment at a time.
2. "I clicked it" closes the assignment and fills a slot; the target flips to
   `ready` once `slots_needed` distinct helpers confirm.
3. A user who never helps anyone (helps_done == 0) or has 3+ active strikes is
   NOT eligible to be picked as the daily winner; their target is pushed back.
4. One winner per `deadline_hours`, chosen from `ready` targets only.
5. Skip streaks and impossibly-fast clicks raise strikes. Three strikes = auto-ban
   (configurable), and the admin panel shows the whole trail.
"""

from __future__ import annotations

import asyncio
import logging
import time

import db

log = logging.getLogger("scheduler")

FAST_CLICK_SECONDS = 8          # a real click can't happen in under 8s
SKIP_STREAK_LIMIT = 3           # this many skips in a row -> strike
AUTO_BAN_STRIKES = 3            # this many active strikes -> banned


def assign_if_idle(helper_id: int, own_code: str | None = None) -> dict | None:
    if db.is_banned(helper_id):
        return None
    if db.pending_assignment(helper_id):
        return None
    t = db.next_open_target(exclude_user=helper_id, exclude_code=own_code, helper_id=helper_id)
    if not t:
        return None
    return db.assign_helper(helper_id, t["id"], t["code"])


def tick(force_winner: bool = False) -> dict:
    """One scheduler pass. Returns what changed so the bot can broadcast."""
    out = {"expired": 0, "winner": None, "ready": [], "requeued": 0}
    out["expired"] = db.expire_stale()
    out["requeued"] = db.requeue_ready_without_help()
    out["ready"] = [dict(r) for r in db.queue_ready()]
    last = int(db.get_state("last_winner_at", "0") or 0)
    if force_winner or time.time() - last >= 24 * 3600:
        w = db.pick_daily_winner()
        if w:
            ok, why = db.eligible_for_winner(w["user_id"])
            if ok:
                out["winner"] = w
            else:
                # not eligible -> undo pick and requeue
                with db.conn() as c:
                    c.execute("UPDATE targets SET status='open' WHERE id=?", (w["id"],))
                db.log_event("winner_reject", w["user_id"], why)
    return out


async def loop(on_event) -> None:
    while True:
        try:
            res = tick()
            if res["expired"]:
                await on_event("expired", res["expired"])
            if res["requeued"]:
                await on_event("requeued", res["requeued"])
            for t in res["ready"]:
                await on_event("ready", t)
            if res["winner"]:
                await on_event("winner", res["winner"])
        except Exception:
            log.exception("scheduler tick failed")
        await asyncio.sleep(60)

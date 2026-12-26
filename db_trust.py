"""Trust, cheating and logging layer for the bot DB (split from db.py to stay small)."""

from __future__ import annotations

import time

from db import conn, now

# ───────────────────────────── trust / cheat layer ─────────────────────────────


def log_event(kind: str, user_id: int | None = None, detail: str = "") -> None:
    with conn() as c:
        c.execute(
            "INSERT INTO bot_log(kind,user_id,detail,created_at) VALUES(?,?,?,?)",
            (kind, user_id, detail, now()),
        )


def add_strike(user_id: int, kind: str, detail: str = "") -> int:
    """Record a cheat-ish event. Returns the user's active strike count."""
    with conn() as c:
        c.execute(
            "INSERT INTO strikes(user_id,kind,detail,created_at) VALUES(?,?,?,?)",
            (user_id, kind, detail, now()),
        )
        return c.execute(
            "SELECT COUNT(*) n FROM strikes WHERE user_id=? AND active=1", (user_id,)
        ).fetchone()["n"]


def active_strikes(user_id: int) -> int:
    with conn() as c:
        return c.execute(
            "SELECT COUNT(*) n FROM strikes WHERE user_id=? AND active=1", (user_id,)
        ).fetchone()["n"]


def clear_strikes(user_id: int) -> int:
    with conn() as c:
        cur = c.execute("UPDATE strikes SET active=0 WHERE user_id=? AND active=1", (user_id,))
        return cur.rowcount


def ban_user(user_id: int, reason: str = "") -> None:
    with conn() as c:
        c.execute("UPDATE users SET banned=1 WHERE user_id=?", (user_id,))
        c.execute("UPDATE assignments SET status='skipped' WHERE helper_id=? AND status='pending'", (user_id,))
    log_event("ban", user_id, reason)


def unban_user(user_id: int, reason: str = "") -> None:
    with conn() as c:
        c.execute("UPDATE users SET banned=0 WHERE user_id=?", (user_id,))
    log_event("unban", user_id, reason)


def is_banned(user_id: int) -> bool:
    with conn() as c:
        r = c.execute("SELECT banned FROM users WHERE user_id=?", (user_id,)).fetchone()
        return bool(r and r["banned"])


def eligible_for_winner(user_id: int) -> tuple[bool, str]:
    """A target only enters the daily draw if its owner is actually helping others."""
    with conn() as c:
        u = c.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
        if not u or u["banned"]:
            return False, "banned"
        if active_strikes(user_id) >= 3:
            return False, "too_many_strikes"
        if u["helps_done"] <= 0:
            return False, "never_helped"
        return True, "ok"


def requeue_ready_without_help(grace_hours: int = 12) -> int:
    """Any 'ready' target whose owner never helped gets pushed back to open,
    after a grace window so brand-new members aren't punished instantly."""
    cutoff = now() - grace_hours * 3600
    with conn() as c:
        rows = c.execute(
            "SELECT t.*, u.helps_done FROM targets t JOIN users u ON u.user_id=t.user_id"
            " WHERE t.status='ready'"
        ).fetchall()
        n = 0
        for r in rows:
            old_enough = r["created_at"] <= cutoff
            if not old_enough:
                continue
            if r["helps_done"] <= 0 or active_strikes(r["user_id"]) >= 3:
                c.execute("UPDATE targets SET status='open' WHERE id=?", (r["id"],))
                c.execute(
                    "INSERT INTO bot_log(kind,user_id,detail,created_at) VALUES(?,?,?,?)",
                    ("requeue", r["user_id"], "ready_without_help", now()),
                )
                n += 1
        return n


def today_str() -> str:
    return time.strftime("%Y-%m-%d")


def streak_bump(user_id: int) -> int:
    with conn() as c:
        d = today_str()
        r = c.execute("SELECT * FROM streak WHERE user_id=?", (user_id,)).fetchone()
        if not r:
            c.execute("INSERT INTO streak(user_id,day,helps) VALUES(?,?,1)", (user_id, d))
            return 1
        if r["day"] == d:
            c.execute("UPDATE streak SET helps=helps+1 WHERE user_id=?", (user_id,))
            return int(r["helps"]) + 1
        # new day: only carry over if yesterday
        y = time.strftime("%Y-%m-%d", time.localtime(now() - 86400))
        if r["day"] == y:
            c.execute("UPDATE streak SET day=?, helps=1 WHERE user_id=?", (d, user_id))
            return 1
        c.execute("UPDATE streak SET day=?, helps=1 WHERE user_id=?", (d, user_id))
        return 1


def leaderboard(limit: int = 10) -> list:
    with conn() as c:
        return c.execute(
            "SELECT u.user_id, u.username, u.first_name, u.helps_done,"
            " (SELECT COUNT(*) FROM streak s WHERE s.user_id=u.user_id AND s.day=?) AS today"
            " FROM users u WHERE u.banned=0 ORDER BY u.helps_done DESC LIMIT ?",
            (today_str(), limit),
        ).fetchall()


def cheaters(limit: int = 25) -> list:
    """Users with active strikes — who never helps the others."""
    with conn() as c:
        return c.execute(
            "SELECT u.user_id, u.username, u.first_name, u.helps_done,"
            " (SELECT COUNT(*) FROM strikes s WHERE s.user_id=u.user_id AND s.active=1) AS strikes,"
            " (SELECT GROUP_CONCAT(DISTINCT kind) FROM strikes s WHERE s.user_id=u.user_id AND s.active=1) AS kinds"
            " FROM users u"
            " WHERE (SELECT COUNT(*) FROM strikes s WHERE s.user_id=u.user_id AND s.active=1) > 0"
            " ORDER BY strikes DESC, u.user_id LIMIT ?",
            (limit,),
        ).fetchall()


def recent_log(limit: int = 20) -> list:
    with conn() as c:
        return c.execute(
            "SELECT * FROM bot_log ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()


def stale_helpers(hours: int = 24, limit: int = 25) -> list:
    """Users whose last_help_at is older than `hours` but who have a pending task."""
    cutoff = now() - hours * 3600
    with conn() as c:
        return c.execute(
            "SELECT u.* FROM users u WHERE u.banned=0 AND u.last_help_at < ?"
            " AND EXISTS(SELECT 1 FROM assignments a WHERE a.helper_id=u.user_id AND a.status='pending')"
            " ORDER BY u.last_help_at ASC LIMIT ?",
            (cutoff, limit),
        ).fetchall()


def all_users(limit: int = 200) -> list:
    with conn() as c:
        return c.execute("SELECT * FROM users ORDER BY joined_at DESC LIMIT ?", (limit,)).fetchall()


def user_full(user_id: int) -> dict | None:
    with conn() as c:
        u = c.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
        if not u:
            return None
        t = c.execute("SELECT * FROM targets WHERE user_id=?", (user_id,)).fetchone()
        s = c.execute(
            "SELECT COUNT(*) n FROM strikes WHERE user_id=? AND active=1", (user_id,)
        ).fetchone()["n"]
        return {"user": dict(u), "target": dict(t) if t else None, "strikes": int(s)}

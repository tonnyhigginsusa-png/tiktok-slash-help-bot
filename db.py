"""SQLite state: users, invite codes, helper assignments, daily winners, help log.

Core model
----------
* every user registers with the invite code they want HELPED (their target code)
* the round-robin scheduler assigns each new helper to exactly ONE target at a time
* a target is "done" once it has `slots_per_split` new helpers (the bang-once rule)
* when a target is done it enters the QUEUE; the scheduler lifts one queued
  target per `deadline_hours` as the daily winner and broadcasts it
* every user must contribute at least `min_helps_per_day` before they qualify
  for the daily winner slot, so the participation loop closes
"""

from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from config import CONFIG

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id     INTEGER PRIMARY KEY,
    username    TEXT,
    first_name  TEXT,
    joined_at   INTEGER NOT NULL,
    helps_done  INTEGER NOT NULL DEFAULT 0,
    helps_today INTEGER NOT NULL DEFAULT 0,
    last_help_at INTEGER NOT NULL DEFAULT 0,
    banned      INTEGER NOT NULL DEFAULT 0,
    is_admin    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS targets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    code        TEXT NOT NULL,
    label_code TEXT,
    created_at  INTEGER NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open',      -- open | ready | winner | expired
    slots_filled INTEGER NOT NULL DEFAULT 0,
    slots_needed INTEGER NOT NULL DEFAULT 3,
    deadline_at INTEGER NOT NULL,
    helped_by   TEXT NOT NULL DEFAULT '',          -- csv of helper user_ids
    UNIQUE(user_id)
);

CREATE TABLE IF NOT EXISTS assignments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    helper_id   INTEGER NOT NULL,
    target_id   INTEGER NOT NULL,
    code        TEXT NOT NULL,
    assigned_at INTEGER NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',   -- pending | done | skipped
    done_at     INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS help_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    helper_id   INTEGER NOT NULL,
    target_id   INTEGER NOT NULL,
    code        TEXT NOT NULL,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS campaign (
    k TEXT PRIMARY KEY,
    v TEXT
);

CREATE TABLE IF NOT EXISTS streak (
    user_id     INTEGER PRIMARY KEY,
    day         TEXT NOT NULL,
    helps       INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS strikes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    kind        TEXT NOT NULL,            -- skipped | too_fast | idle | spam_code
    detail      TEXT,
    created_at  INTEGER NOT NULL,
    active      INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS bot_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    user_id     INTEGER,
    detail      TEXT,
    created_at  INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_targets_status ON targets(status, deadline_at);
CREATE INDEX IF NOT EXISTS idx_assign_helper ON assignments(helper_id, status);
CREATE INDEX IF NOT EXISTS idx_strikes_user ON strikes(user_id, active);
"""


def now() -> int:
    return int(time.time())


@contextmanager
def conn():
    c = sqlite3.connect(CONFIG.db_path, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init_db() -> None:
    with conn() as c:
        c.executescript(SCHEMA)


def get_state(k: str, default: str | None = None) -> str | None:
    with conn() as c:
        r = c.execute("SELECT v FROM campaign WHERE k=?", (k,)).fetchone()
        return r["v"] if r else default


def set_state(k: str, v: str) -> None:
    with conn() as c:
        c.execute(
            "INSERT INTO campaign(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (k, v),
        )


def register_user(user_id: int, username: str | None, first_name: str | None) -> bool:
    with conn() as c:
        exists = c.execute("SELECT 1 FROM users WHERE user_id=?", (user_id,)).fetchone()
        if exists:
            c.execute(
                "UPDATE users SET username=?, first_name=? WHERE user_id=?",
                (username, first_name, user_id),
            )
            return False
        is_admin = 1 if user_id in CONFIG.admin_ids else 0
        c.execute(
            "INSERT INTO users(user_id,username,first_name,joined_at,is_admin) VALUES(?,?,?,?,?)",
            (user_id, username, first_name, now(), is_admin),
        )
        return True


def get_user(user_id: int) -> sqlite3.Row | None:
    with conn() as c:
        return c.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()


def set_target(user_id: int, code: str, label_code: str | None = None) -> dict:
    """Create or update the user's own target (the code they want helped)."""
    with conn() as c:
        cur = c.execute("SELECT * FROM targets WHERE user_id=?", (user_id,)).fetchone()
        if cur:
            c.execute(
                "UPDATE targets SET code=?, label_code=? WHERE user_id=?",
                (code.strip(), label_code, user_id),
            )
            return dict(c.execute("SELECT * FROM targets WHERE user_id=?", (user_id,)).fetchone())
        deadline = now() + CONFIG.deadline_hours * 3600
        c.execute(
            "INSERT INTO targets(user_id,code,label_code,created_at,deadline_at,slots_needed)"
            " VALUES(?,?,?,?,?,?)",
            (user_id, code.strip(), label_code, now(), deadline, CONFIG.slots_per_split),
        )
        return dict(c.execute("SELECT * FROM targets WHERE user_id=?", (user_id,)).fetchone())


def get_target_by_user(user_id: int) -> sqlite3.Row | None:
    with conn() as c:
        return c.execute("SELECT * FROM targets WHERE user_id=?", (user_id,)).fetchone()


def pending_assignment(helper_id: int) -> sqlite3.Row | None:
    with conn() as c:
        return c.execute(
            "SELECT a.*, t.code AS t_code, t.user_id AS target_user FROM assignments a"
            " JOIN targets t ON t.id=a.target_id"
            " WHERE a.helper_id=? AND a.status='pending' ORDER BY a.id LIMIT 1",
            (helper_id,),
        ).fetchone()


def next_open_target(exclude_user: int, exclude_code: str | None = None, helper_id: int | None = None):
    """Spread help evenly: least-filled open target first, oldest deadline as tiebreak,
    and never hand a helper a target they already helped."""
    with conn() as c:
        already = ""
        params: list = []
        if helper_id is not None:
            rows = c.execute(
                "SELECT target_id FROM help_log WHERE helper_id=?", (helper_id,)
            ).fetchall()
            already = ",".join(str(r["target_id"]) for r in rows) or "-1"
        q = (
            "SELECT t.* FROM targets t WHERE t.status='open'"
            " AND t.slots_filled < t.slots_needed"
            " AND t.user_id != ? AND t.code != ?"
        )
        params.extend([exclude_user, exclude_code or ""])
        q += f" AND t.id NOT IN ({already})"
        # fairness: prefer the target with fewest filled slots relative to need
        q += " ORDER BY (CAST(t.slots_filled AS REAL)/t.slots_needed) ASC, t.deadline_at ASC, t.id ASC LIMIT 1"
        return c.execute(q, params).fetchone()


def assign_helper(helper_id: int, target_id: int, code: str) -> dict:
    with conn() as c:
        cur = c.execute(
            "INSERT INTO assignments(helper_id,target_id,code,assigned_at) VALUES(?,?,?,?)",
            (helper_id, target_id, code, now()),
        )
        return dict(c.execute("SELECT * FROM assignments WHERE id=?", (cur.lastrowid,)).fetchone())


def complete_assignment(assignment_id: int) -> dict | None:
    with conn() as c:
        a = c.execute("SELECT * FROM assignments WHERE id=?", (assignment_id,)).fetchone()
        if not a or a["status"] != "pending":
            return None
        c.execute("UPDATE assignments SET status='done', done_at=? WHERE id=?", (now(), assignment_id))
        c.execute(
            "INSERT INTO help_log(helper_id,target_id,code,created_at) VALUES(?,?,?,?)",
            (a["helper_id"], a["target_id"], a["code"], now()),
        )
        c.execute(
            "UPDATE users SET helps_done=helps_done+1, helps_today=helps_today+1,"
            " last_help_at=? WHERE user_id=?",
            (now(), a["helper_id"]),
        )
        t = c.execute("SELECT * FROM targets WHERE id=?", (a["target_id"],)).fetchone()
        helped = [x for x in (t["helped_by"] or "").split(",") if x]
        if str(a["helper_id"]) not in helped:
            helped.append(str(a["helper_id"]))
        filled = int(t["slots_filled"]) + 1
        status = "ready" if filled >= int(t["slots_needed"]) else "open"
        c.execute(
            "UPDATE targets SET slots_filled=?, helped_by=?, status=? WHERE id=?",
            (filled, ",".join(helped), status, a["target_id"]),
        )
        return dict(c.execute("SELECT * FROM targets WHERE id=?", (a["target_id"],)).fetchone())


def skip_assignment(assignment_id: int) -> None:
    with conn() as c:
        c.execute(
            "UPDATE assignments SET status='skipped', done_at=? WHERE id=?",
            (now(), assignment_id),
        )


def daily_reset() -> None:
    with conn() as c:
        c.execute("UPDATE users SET helps_today=0")


def queue_ready() -> list[sqlite3.Row]:
    with conn() as c:
        return c.execute(
            "SELECT * FROM targets WHERE status='ready' ORDER BY deadline_at ASC, id ASC"
        ).fetchall()


def pick_daily_winner() -> sqlite3.Row | None:
    """Lift one 'ready' target as the daily winner. Spreads across users."""
    with conn() as c:
        win = c.execute(
            "SELECT * FROM targets WHERE status='ready' ORDER BY deadline_at ASC, id ASC LIMIT 1"
        ).fetchone()
        if not win:
            return None
        c.execute("UPDATE targets SET status='winner' WHERE id=?", (win["id"],))
        set_state("last_winner_at", str(now()))
        return dict(c.execute("SELECT * FROM targets WHERE id=?", (win["id"],)).fetchone())


def expire_stale() -> int:
    with conn() as c:
        cur = c.execute(
            "UPDATE targets SET status='expired' WHERE status='open' AND deadline_at < ?",
            (now(),),
        )
        return cur.rowcount


def stats() -> dict:
    with conn() as c:
        return {
            "users": c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"],
            "open": c.execute("SELECT COUNT(*) n FROM targets WHERE status='open'").fetchone()["n"],
            "ready": c.execute("SELECT COUNT(*) n FROM targets WHERE status='ready'").fetchone()["n"],
            "winners": c.execute("SELECT COUNT(*) n FROM targets WHERE status='winner'").fetchone()["n"],
            "helps": c.execute("SELECT COUNT(*) n FROM help_log").fetchone()["n"],
        }


# ── re-export the trust layer so `import db` exposes everything ──
from db_trust import (  # noqa: E402,F401
    active_strikes,
    add_strike,
    all_users,
    ban_user,
    cheaters,
    clear_strikes,
    eligible_for_winner,
    is_banned,
    leaderboard,
    log_event,
    recent_log,
    requeue_ready_without_help,
    stale_helpers,
    streak_bump,
    today_str,
    unban_user,
    user_full,
)

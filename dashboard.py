"""Admin dashboard — inline-button driven panels, one message, many views.

Sections
--------
* overview      — users / open / ready / winners / helps + live actions
* cheaters      — users with active strikes (who never helps) + ban/unban/msg
* leaderboard   — top helpers today + all time
* pending       — who has a task sitting unclicked + nudge
* log           — latest bot events
* user(x)       — per-user card: ban, unban, clear strikes, DM, reset target
"""

from __future__ import annotations

import html
import time

from aiogram import Router, F
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

import db
from config import CONFIG

router = Router(name="dashboard")


def admin_only(user_id: int) -> bool:
    return user_id in CONFIG.admin_ids


def _btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def kb_main() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [ _btn("Overview", "adm:overview"), _btn("Cheaters", "adm:cheaters") ],
            [ _btn("Leaderboard", "adm:lb"), _btn("Pending", "adm:pending") ],
            [ _btn("Log", "adm:log"), _btn("Refresh", "adm:overview") ],
        ]
    )


def kb_back() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_btn("« Back", "adm:overview")]])


def kb_user(uid: int, banned: bool) -> InlineKeyboardMarkup:
    rows = [
        [_btn("Unban" if banned else "Ban", f"adm:ban:{uid}:{0 if banned else 1}")],
        [_btn("Clear strikes", f"adm:clr:{uid}")],
        [_btn("Message user", f"adm:msg:{uid}")],
        [_btn("« Back", "adm:cheaters")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def overview_text() -> str:
    s = db.stats()
    last_win = db.get_state("last_winner_at", "0") or "0"
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(int(last_win))) if int(last_win) else "never"
    return (
        "<b>Admin dashboard</b>\n\n"
        f"users: <b>{s['users']}</b>\n"
        f"open targets: <b>{s['open']}</b>\n"
        f"ready: <b>{s['ready']}</b>\n"
        f"winners: <b>{s['winners']}</b>\n"
        f"helps total: <b>{s['helps']}</b>\n"
        f"last winner: <b>{when}</b>"
    )


@router.callback_query(F.data == "adm:overview")
async def cb_overview(cb: CallbackQuery) -> None:
    if not admin_only(cb.from_user.id):
        await cb.answer("admin only", show_alert=True)
        return
    await cb.message.edit_text(overview_text(), reply_markup=kb_main())
    await cb.answer()


@router.callback_query(F.data == "adm:cheaters")
async def cb_cheaters(cb: CallbackQuery) -> None:
    if not admin_only(cb.from_user.id):
        await cb.answer("admin only", show_alert=True)
        return
    rows = db.cheaters()
    if not rows:
        await cb.message.edit_text(
            "<b>Cheaters</b>\n\nNobody has strikes right now.",
            reply_markup=kb_main(),
        )
        await cb.answer()
        return
    lines = ["<b>Cheaters / non-helpers</b>\n"]
    kb = []
    for r in rows[:10]:
        name = html.escape(r["username"] or r["first_name"] or str(r["user_id"]))
        lines.append(
            f"• <code>{r['user_id']}</code> {name} — helps <b>{r['helps_done']}</b>, "
            f"strikes <b>{r['strikes']}</b> ({html.escape(r['kinds'] or '')})"
        )
        kb.append([_btn(f"User {r['user_id']}", f"adm:user:{r['user_id']}")])
    kb.append([_btn("« Back", "adm:overview")])
    await cb.message.edit_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))
    await cb.answer()


@router.callback_query(F.data.startswith("adm:user:"))
async def cb_user(cb: CallbackQuery) -> None:
    if not admin_only(cb.from_user.id):
        await cb.answer("admin only", show_alert=True)
        return
    uid = int(cb.data.split(":")[2])
    info = db.user_full(uid)
    if not info:
        await cb.answer("no such user", show_alert=True)
        return
    u = info["user"]
    t = info["target"]
    banned = bool(u["banned"])
    lines = [
        f"<b>User {uid}</b>",
        f"name: {html.escape(u['username'] or u['first_name'] or '—')}",
        f"joined: {time.strftime('%Y-%m-%d', time.localtime(u['joined_at']))}",
        f"helps: <b>{u['helps_done']}</b> (today {u['helps_today']})",
        f"strikes: <b>{info['strikes']}</b>",
        f"banned: <b>{'YES' if banned else 'no'}</b>",
    ]
    if t:
        lines += [
            f"code: <code>{html.escape(t['code'])}</code>",
            f"slots: <b>{t['slots_filled']}/{t['slots_needed']}</b> ({t['status']})",
            f"deadline: {time.strftime('%Y-%m-%d %H:%M', time.localtime(t['deadline_at']))}",
        ]
    await cb.message.edit_text("\n".join(lines), reply_markup=kb_user(uid, banned))
    await cb.answer()


@router.callback_query(F.data.startswith("adm:ban:"))
async def cb_ban(cb: CallbackQuery) -> None:
    if not admin_only(cb.from_user.id):
        await cb.answer("admin only", show_alert=True)
        return
    _, _, uid_s, val_s = cb.data.split(":")
    uid, val = int(uid_s), int(val_s)
    if val == 1:
        db.ban_user(uid, "admin")
    else:
        db.unban_user(uid, "admin")
    await cb.answer("Banned" if val else "Unbanned")
    await cb_user(cb)


@router.callback_query(F.data.startswith("adm:clr:"))
async def cb_clr(cb: CallbackQuery) -> None:
    if not admin_only(cb.from_user.id):
        await cb.answer("admin only", show_alert=True)
        return
    uid = int(cb.data.split(":")[2])
    n = db.clear_strikes(uid)
    await cb.answer(f"Cleared {n} strikes")
    await cb_user(cb)


@router.callback_query(F.data.startswith("adm:msg:"))
async def cb_msg(cb: CallbackQuery) -> None:
    if not admin_only(cb.from_user.id):
        await cb.answer("admin only", show_alert=True)
        return
    uid = int(cb.data.split(":")[2])
    await cb.answer("message queued")
    try:
        await cb.bot.send_message(uid, "Admin message: please keep helping the queue.")
    except Exception:
        pass


@router.callback_query(F.data == "adm:lb")
async def cb_lb(cb: CallbackQuery) -> None:
    if not admin_only(cb.from_user.id):
        await cb.answer("admin only", show_alert=True)
        return
    rows = db.leaderboard()
    if not rows:
        await cb.message.edit_text("<b>Leaderboard</b>\n\nEmpty.", reply_markup=kb_main())
        await cb.answer()
        return
    lines = ["<b>Leaderboard</b>\n"]
    for i, r in enumerate(rows, 1):
        nm = html.escape(r["username"] or r["first_name"] or str(r["user_id"]))
        lines.append(f"{i}. {nm} — <b>{r['helps_done']}</b> helps (today {r['today']})")
    await cb.message.edit_text("\n".join(lines), reply_markup=kb_main())
    await cb.answer()


@router.callback_query(F.data == "adm:pending")
async def cb_pending(cb: CallbackQuery) -> None:
    if not admin_only(cb.from_user.id):
        await cb.answer("admin only", show_alert=True)
        return
    rows = db.stale_helpers()
    if not rows:
        await cb.message.edit_text(
            "<b>Stale helpers</b>\n\nNo one is sitting on a pending task.",
            reply_markup=kb_main(),
        )
        await cb.answer()
        return
    lines = ["<b>Stale helpers (holding a task, not clicked)</b>\n"]
    for r in rows[:15]:
        nm = html.escape(r["username"] or r["first_name"] or str(r["user_id"]))
        lines.append(f"• <code>{r['user_id']}</code> {nm} — last help {r['last_help_at'] or 0}")
    await cb.message.edit_text("\n".join(lines), reply_markup=kb_main())
    await cb.answer()


@router.callback_query(F.data == "adm:log")
async def cb_log(cb: CallbackQuery) -> None:
    if not admin_only(cb.from_user.id):
        await cb.answer("admin only", show_alert=True)
        return
    rows = db.recent_log(20)
    if not rows:
        await cb.message.edit_text("<b>Log</b>\n\nEmpty.", reply_markup=kb_main())
        await cb.answer()
        return
    lines = ["<b>Recent events</b>\n"]
    for r in rows:
        ts = time.strftime("%m-%d %H:%M", time.localtime(r["created_at"]))
        lines.append(f"{ts} · {r['kind']} · {r['user_id'] or ''} {html.escape(r['detail'] or '')}")
    await cb.message.edit_text("\n".join(lines), reply_markup=kb_main())
    await cb.answer()

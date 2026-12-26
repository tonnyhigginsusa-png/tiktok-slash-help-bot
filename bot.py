"""Community help bot — generic claim-code queue.

Flow:
  /start -> register, then ask for the claim code you want HELPED.
  -> user submits code -> target created -> scheduler assigns helpers.
  -> each helper gets a DM with the link + "I clicked it" button.
  -> pressing the button closes the assignment and fills one slot.
  -> target fills `slots_per_split` slots -> enters the daily draw.
  -> daily winner is broadcast.
"""

from __future__ import annotations

import asyncio
import html
import logging
import time

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

import dashboard
import db
import link_engine
import scheduler
from config import CONFIG

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("bot")

dp = Dispatcher(storage=MemoryStorage())
link = link_engine.LinkResolver()

FAST_CLICK_SECONDS = 8
SKIP_STREAK_LIMIT = 3
AUTO_BAN_STRIKES = 3


class Form(StatesGroup):
    waiting_code = State()


def kb_after_start() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Enter claim code", callback_data="enter_code")],
            [InlineKeyboardButton(text="My status", callback_data="my_status")],
            [InlineKeyboardButton(text="Get my next task", callback_data="next_help")],
        ]
    )


def kb_assignment(assignment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="I clicked it", callback_data=f"done:{assignment_id}")],
            [InlineKeyboardButton(text="Skip", callback_data=f"skip:{assignment_id}")],
        ]
    )


WELCOME = (
    "<b>Community help bot</b>\n\n"
    "Every member gets one claim code in the queue.\n"
    "Helpers open it and tap the action — the code moves one step closer to the goal.\n"
    "A target needs <b>{slots}</b> helpers to be ready, then it enters the daily draw.\n"
    "One winner is picked every <b>{hours}h</b>.\n\n"
    "Tap <b>Enter claim code</b> and send your code."
)


@dp.message(CommandStart())
async def on_start(msg: Message, state: FSMContext) -> None:
    await state.clear()
    u = msg.from_user
    is_new = db.register_user(u.id, u.username, u.first_name)
    txt = WELCOME.format(slots=CONFIG.slots_per_split, hours=CONFIG.deadline_hours)
    if is_new:
        txt += "\n\n<i>Welcome. You are registered.</i>"
    await msg.answer(txt, reply_markup=kb_after_start())


@dp.callback_query(F.data == "enter_code")
async def cb_enter_code(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Form.waiting_code)
    await cb.message.edit_text(
        "Send me your <b>claim code</b> (letters and numbers).\n"
        "Send /cancel to stop."
    )
    await cb.answer()


@dp.message(Command("cancel"))
async def on_cancel(msg: Message, state: FSMContext) -> None:
    await state.clear()
    await msg.answer("Cancelled.", reply_markup=kb_after_start())


@dp.message(Form.waiting_code)
async def on_code(msg: Message, state: FSMContext) -> None:
    code = link_engine.normalize_code(msg.text or "")
    if not link_engine.valid_code(code):
        await msg.answer("That code looks off. It should be 4–40 letters/numbers. Try again or /cancel.")
        return
    res = await link.verify_code(code)
    if not res.ok:
        await msg.answer(f"Could not verify that code ({html.escape(res.reason or 'unknown')}). Try again or /cancel.")
        return
    tgt = db.set_target(msg.from_user.id, code)
    await state.clear()
    await msg.answer(
        f"Saved <code>{html.escape(code)}</code> as your target.\n"
        f"Slot count: <b>{tgt['slots_filled']}/{tgt['slots_needed']}</b>.\n"
        "Helpers will be assigned automatically. Stay active and help others back.",
        reply_markup=kb_after_start(),
    )
    await push_next_to(msg.from_user.id, msg.bot)


@dp.callback_query(F.data == "my_status")
async def cb_my_status(cb: CallbackQuery) -> None:
    t = db.get_target_by_user(cb.from_user.id)
    p = db.pending_assignment(cb.from_user.id)
    if not t:
        await cb.message.edit_text("You have no target yet. Tap <b>Enter claim code</b>.", reply_markup=kb_after_start())
        await cb.answer()
        return
    lines = [
        f"Your code: <code>{html.escape(t['code'])}</code>",
        f"Slots: <b>{t['slots_filled']}/{t['slots_needed']}</b>",
        f"Status: <b>{t['status']}</b>",
        f"Deadline in: <b>{max(0, (t['deadline_at'] - int(time.time())) // 3600)}h</b>",
    ]
    if p:
        lines.append("\nYou have a pending task — check your DM.")
    await cb.message.edit_text("\n".join(lines), reply_markup=kb_after_start())
    await cb.answer()


@dp.callback_query(F.data == "next_help")
async def cb_next_help(cb: CallbackQuery) -> None:
    a = db.pending_assignment(cb.from_user.id)
    if a:
        await send_assignment(cb.from_user.id, a)
        await cb.answer("Sent your current task")
        return
    await push_next_to(cb.from_user.id, cb.bot)
    await cb.answer("Checked the queue")


async def push_next_to(user_id: int, bot: Bot) -> bool:
    t = db.get_target_by_user(user_id)
    own = t["code"] if t else None
    a = scheduler.assign_if_idle(user_id, own_code=own)
    if not a:
        return False
    await send_assignment(user_id, a)
    return True


async def send_assignment(user_id: int, a: dict) -> None:
    code = a["code"]
    txt = (
        "<b>New task</b>\n\n"
        f"Open this code: <code>{html.escape(code)}</code>\n"
        "1. Tap the link\n"
        "2. Press the action once\n"
        "3. Come back and hit <b>I clicked it</b>\n\n"
        "One click per user per target — no spam.\n"
        f"Link: {html.escape(link_engine.share_url(code))}"
    )
    try:
        await bot.send_message(user_id, txt, reply_markup=kb_assignment(a["id"]))
    except Exception:
        log.exception("send_assignment failed for %s", user_id)


@dp.callback_query(F.data.startswith("done:"))
async def cb_done(cb: CallbackQuery) -> None:
    if db.is_banned(cb.from_user.id):
        await cb.answer("You are banned.", show_alert=True)
        return
    aid = int(cb.data.split(":")[1])
    a = db.pending_assignment(cb.from_user.id)
    if not a or a["id"] != aid:
        await cb.answer("Not your task.", show_alert=True)
        return
    elapsed = int(time.time()) - a["assigned_at"]
    if elapsed < FAST_CLICK_SECONDS:
        n = db.add_strike(cb.from_user.id, "too_fast", f"{elapsed}s")
        await cb.answer("Too fast — a real click takes at least 8s.", show_alert=True)
        if n == 2:
            try:
                await cb.bot.send_message(cb.from_user.id, "Warning: another suspicious action and you will be auto-banned.")
            except Exception:
                pass
        if n >= AUTO_BAN_STRIKES:
            db.ban_user(cb.from_user.id, "auto:fast_clicks")
        return
    row = db.complete_assignment(aid)
    if not row:
        await cb.answer("Already handled.", show_alert=True)
        return
    db.streak_bump(cb.from_user.id)
    await cb.message.edit_text(
        f"<b>Confirmed.</b> Thanks for helping <code>{html.escape(row.get('code',''))}</code>.\n"
        "Your next task is coming down.",
    )
    await cb.answer("Nice")
    if row["status"] == "ready":
        ok, why = db.eligible_for_winner(row["user_id"])
        if not ok:
            db.log_event("ready_blocked", row["user_id"], why)
        else:
            await notify_ready(cb.bot, row)
    await push_next_to(cb.from_user.id, cb.bot)


@dp.callback_query(F.data.startswith("skip:"))
async def cb_skip(cb: CallbackQuery) -> None:
    if db.is_banned(cb.from_user.id):
        await cb.answer("You are banned.", show_alert=True)
        return
    aid = int(cb.data.split(":")[1])
    a = db.pending_assignment(cb.from_user.id)
    if not a or a["id"] != aid:
        await cb.answer("Not your task.", show_alert=True)
        return
    db.skip_assignment(aid)
    n = db.add_strike(cb.from_user.id, "skipped", "skip")
    await cb.message.edit_text("Skipped. Send <b>Get my next task</b> to continue.")
    if n == 2:
        try:
            await cb.bot.send_message(cb.from_user.id, "Warning: skipping again will get you auto-banned.")
        except Exception:
            pass
    if n >= AUTO_BAN_STRIKES:
        db.ban_user(cb.from_user.id, "auto:skips")
        try:
            await cb.bot.send_message(cb.from_user.id, "You have been auto-banned for skipping.")
        except Exception:
            pass
        await cb.answer("Auto-banned for skipping too often.")
    else:
        await cb.answer(f"Skipped ({n}/{AUTO_BAN_STRIKES}).")
    await push_next_to(cb.from_user.id, cb.bot)


async def notify_ready(bot: Bot, target: dict) -> None:
    text = (
        "<b>Target ready for the daily draw</b>\n\n"
        f"User: <code>{target['user_id']}</code>\n"
        f"Code: <code>{html.escape(target['code'])}</code>\n"
        f"Slots: <b>{target['slots_filled']}/{target['slots_needed']}</b>"
    )
    for admin in CONFIG.admin_ids:
        try:
            await bot.send_message(admin, text)
        except Exception:
            pass


@dp.message(Command("status"))
async def cmd_status(msg: Message) -> None:
    s = db.stats()
    await msg.answer(
        f"users: <b>{s['users']}</b>\nopen: <b>{s['open']}</b>\n"
        f"ready: <b>{s['ready']}</b>\nwinners: <b>{s['winners']}</b>\nhelps: <b>{s['helps']}</b>"
    )


@dp.message(Command("stats"))
async def cmd_stats(msg: Message) -> None:
    if msg.from_user.id not in CONFIG.admin_ids:
        return
    s = db.stats()
    await msg.answer(
        f"<b>Admin stats</b>\nusers: {s['users']}\nopen: {s['open']}\n"
        f"ready: {s['ready']}\nwinners: {s['winners']}\nhelps: {s['helps']}"
    )


@dp.message(Command("winner"))
async def cmd_winner(msg: Message) -> None:
    if msg.from_user.id not in CONFIG.admin_ids:
        return
    w = db.pick_daily_winner()
    if not w:
        await msg.answer("No ready target in the queue yet.")
        return
    await msg.answer(
        f"<b>Winner selected</b>\nUser: <code>{w['user_id']}</code>\n"
        f"Code: <code>{html.escape(w['code'])}</code>"
    )


@dp.message(Command("help"))
async def cmd_help(msg: Message) -> None:
    await msg.answer(
        "/start — register and open the menu\n"
        "/status — global stats\n"
        "/help — this list\n\n"
        "Tap <b>Enter claim code</b> to submit your code.\n"
        "Tap <b>Get my next task</b> any time for a fresh assignment."
    )


@dp.message(Command("admin"))
async def cmd_admin(msg: Message) -> None:
    if msg.from_user.id not in CONFIG.admin_ids:
        return
    await msg.answer(dashboard.overview_text(), reply_markup=dashboard.kb_main())


@dp.message(Command("ban"))
async def cmd_ban(msg: Message) -> None:
    if msg.from_user.id not in CONFIG.admin_ids:
        return
    parts = (msg.text or "").split()
    if len(parts) < 2 or not parts[1].lstrip("-").isdigit():
        await msg.answer("Usage: /ban <user_id>")
        return
    uid = int(parts[1])
    db.ban_user(uid, "admin_cmd")
    try:
        await msg.bot.send_message(uid, "You have been banned by admin.")
    except Exception:
        pass
    await msg.answer(f"Banned <code>{uid}</code>.")


@dp.message(Command("unban"))
async def cmd_unban(msg: Message) -> None:
    if msg.from_user.id not in CONFIG.admin_ids:
        return
    parts = (msg.text or "").split()
    if len(parts) < 2 or not parts[1].lstrip("-").isdigit():
        await msg.answer("Usage: /unban <user_id>")
        return
    uid = int(parts[1])
    db.unban_user(uid, "admin_cmd")
    await msg.answer(f"Unbanned <code>{uid}</code>.")


@dp.message(Command("broadcast"))
async def cmd_broadcast(msg: Message) -> None:
    if msg.from_user.id not in CONFIG.admin_ids:
        return
    parts = (msg.text or "").split(maxsplit=1)
    if len(parts) < 2:
        await msg.answer("Usage: /broadcast <message>")
        return
    await broadcast(msg.bot, html.escape(parts[1]))
    await msg.answer("Broadcast sent.")


async def broadcast(bot: Bot, text: str) -> None:
    with db.conn() as c:
        rows = c.execute("SELECT user_id FROM users WHERE banned=0").fetchall()
    for r in rows:
        try:
            await bot.send_message(r["user_id"], text)
        except Exception:
            pass


async def scheduler_events(bot: Bot) -> None:
    async def on_event(kind: str, payload) -> None:
        if kind == "winner":
            txt = (
                "<b>Daily winner</b>\n\n"
                f"Code <code>{html.escape(payload['code'])}</code> is the chosen one today.\n"
                "Open it and root for them."
            )
            await broadcast(bot, txt)

    await scheduler.loop(on_event)


async def main() -> None:
    db.init_db()
    dp.include_router(dashboard.router)
    bot = Bot(CONFIG.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    asyncio.create_task(scheduler_events(bot))
    log.info("bot starting")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

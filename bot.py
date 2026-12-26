"""TikTok Slash & Free — community help bot.

Flow:
  /start -> register, then ask for the invite code you want HELPED.
  -> user submits code -> target created -> scheduler assigns helpers.
  -> each helper gets a DM with the hop link + "I clicked it" button.
  -> pressing the button closes the assignment and fills one slot.
  -> target fills `slots_per_split` slots -> enters daily draw.
  -> daily winner is broadcast to the group.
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

import db
import scheduler
import tiktok_client
from config import CONFIG

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("bot")

dp = Dispatcher(storage=MemoryStorage())
tt = tiktok_client.TikTokClient()


class Form(StatesGroup):
    waiting_code = State()
    waiting_tiktok_name = State()


def kb_after_start() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Enter invite code", callback_data="enter_code")],
            [InlineKeyboardButton(text="My status", callback_data="my_status")],
            [InlineKeyboardButton(text="Get my next help", callback_data="next_help")],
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
    "<b>TikTok Slash &amp; Free — community help bot</b>\n\n"
    "Every member gets one invite code in the queue.\n"
    "Helpers open it, click <b>Slash the price</b> — the code moves one step closer "
    "to <b>FREE</b>.\n"
    "A target needs <b>{slots}</b> helpers to be ready, then it enters the daily draw.\n"
    "One winner is picked every <b>{hours}h</b>.\n\n"
    "Tap <b>Enter invite code</b> and send the code from your Slash &amp; Free screen."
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
        "Send me your <b>invite code</b> (letters and numbers).\n"
        "It is the code on your Slash &amp; Free share link.\n"
        "Send /cancel to stop."
    )
    await cb.answer()


@dp.message(Command("cancel"))
async def on_cancel(msg: Message, state: FSMContext) -> None:
    await state.clear()
    await msg.answer("Cancelled.", reply_markup=kb_after_start())


@dp.message(Form.waiting_code)
async def on_code(msg: Message, state: FSMContext) -> None:
    code = tiktok_client.normalize_code(msg.text or "")
    if not tiktok_client.valid_code(code):
        await msg.answer("That code looks off. It should be 4–40 letters/numbers. Try again or /cancel.")
        return
    res = await tt.verify_code(code)
    if not res.ok:
        await msg.answer(f"Could not verify that code ({html.escape(res.reason or 'unknown')}). Try again or /cancel.")
        return
    tgt = db.set_target(msg.from_user.id, code)
    await state.clear()
    await msg.answer(
        f"Saved <code>{html.escape(code)}</code> as your target.\n"
        f"Slot count: <b>{tgt['slots_filled']}/{tgt['slots_needed']}</b>.\n"
        "Helpers will be assigned automatically. Every time a helper confirms, "
        "your bar fills. Stay active and help others back — that keeps the queue moving.",
        reply_markup=kb_after_start(),
    )
    await push_next_to(msg.from_user.id, msg.bot)


@dp.callback_query(F.data == "my_status")
async def cb_my_status(cb: CallbackQuery) -> None:
    t = db.get_target_by_user(cb.from_user.id)
    p = db.pending_assignment(cb.from_user.id)
    if not t:
        await cb.message.edit_text("You have no target yet. Tap <b>Enter invite code</b>.", reply_markup=kb_after_start())
        await cb.answer()
        return
    lines = [
        f"Your code: <code>{html.escape(t['code'])}</code>",
        f"Slots: <b>{t['slots_filled']}/{t['slots_needed']}</b>",
        f"Status: <b>{t['status']}</b>",
        f"Deadline in: <b>{max(0, (t['deadline_at'] - int(time.time())) // 3600)}h</b>",
    ]
    if p:
        lines.append("\nYou have a pending help — check your DM.")
    await cb.message.edit_text("\n".join(lines), reply_markup=kb_after_start())
    await cb.answer()


@dp.callback_query(F.data == "next_help")
async def cb_next_help(cb: CallbackQuery) -> None:
    a = db.pending_assignment(cb.from_user.id)
    if a:
        await send_assignment(cb.from_user.id, a)
        await cb.answer("Sent your current assignment")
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
        "<b>New help task</b>\n\n"
        f"Open this code: <code>{html.escape(code)}</code>\n"
        "1. Tap the link\n"
        "2. Scroll to <b>Slash the price</b>\n"
        "3. Press it once\n"
        "4. Come back and hit <b>I clicked it</b>\n\n"
        "One click per user per target — no spam.\n"
        f"Link: {html.escape(tiktok_client.share_url(code))}"
    )
    try:
        await bot.send_message(user_id, txt, reply_markup=kb_assignment(a["id"]))
    except Exception:
        log.exception("send_assignment failed for %s", user_id)


@dp.callback_query(F.data.startswith("done:"))
async def cb_done(cb: CallbackQuery) -> None:
    aid = int(cb.data.split(":")[1])
    row = db.complete_assignment(aid)
    if not row:
        await cb.answer("Already handled.", show_alert=True)
        return
    await cb.message.edit_text(
        f"<b>Confirmed.</b> Thanks for helping <code>{html.escape(row.get('code',''))}</code>.\n"
        "Your next task is coming down.",
    )
    await cb.answer("Nice")
    if row["status"] == "ready":
        await notify_ready(cb.bot, row)
    await push_next_to(cb.from_user.id, cb.bot)


@dp.callback_query(F.data.startswith("skip:"))
async def cb_skip(cb: CallbackQuery) -> None:
    aid = int(cb.data.split(":")[1])
    db.skip_assignment(aid)
    await cb.message.edit_text("Skipped. Send <b>Get my next help</b> to continue.")
    await cb.answer()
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
        "Tap <b>Enter invite code</b> to submit your code.\n"
        "Tap <b>Get my next help</b> any time for a fresh assignment."
    )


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
                "Open it, slash it, and root for them."
            )
            await broadcast(bot, txt)
        elif kind == "ready":
            pass
        elif kind == "expired":
            pass

    await scheduler.loop(on_event)


async def main() -> None:
    db.init_db()
    bot = Bot(CONFIG.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    asyncio.create_task(scheduler_events(bot))
    log.info("bot starting")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

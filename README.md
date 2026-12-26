# TikTok Slash & Free — Community Help Bot

Telegram bot that runs the **Slash & Free (cut_price)** invite-code help loop:

1. A member sends their invite code → it becomes their **target**.
2. The scheduler hands every other member exactly **one** pending target at a time.
3. The helper opens the link, taps **Slash the price**, comes back and presses
   **I clicked it** — one slot fills.
4. A target that fills `SLOTS_PER_SPLIT` slots flips to **ready** and enters the
   daily draw.
5. Once a day the scheduler lifts the oldest ready target as the **winner** and
   broadcasts it.

## Layout

| file | role |
|------|------|
| `config.py` | loads `.env`, exposes `CONFIG` |
| `db.py` | SQLite schema + all state queries (users, targets, assignments, help_log, campaign) |
| `scheduler.py` | round-robin assignment, daily winner, expiry |
| `tiktok_client.py` | invite-code validate, share URL, in-app deeplink |
| `bot.py` | aiogram 3 handlers + background scheduler task |
| `requirements.txt` | deps |

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # fill TELEGRAM_BOT_TOKEN, ADMIN_IDS
python bot.py
```

## Env

```
TELEGRAM_BOT_TOKEN=       # from @BotFather
ADMIN_IDS=                # comma separated telegram ids
DEADLINE_HOURS=20         # how long a target lives, also the daily draw cadence
SLOTS_PER_SPLIT=3         # helpers needed to make a target "ready"
INVITE_COOLDOWN_SECONDS=45
MAX_HELPERS_PER_TARGET=60
```

## Commands

`/start` register + menu · `/status` global stats · `/stats` admin · `/winner` admin force-draw · `/help`

## Campaign endpoints discovered from the live bundle (for reference)

- landing: `https://www.tiktok.com/ug/incentive/share/tts_referral_v2?gameplay=cut_price&invite_code=<CODE>`
- share page API: `/tiktok/incentive/v2/share/page`
- campaign info API: `/tiktok/incentive/v1/campaign/info`
- in-app spark page: `aweme://roma_redirect/?spark_page=cut_price`

# Community Help Bot

Telegram bot that runs a **claim-code help queue**: members submit a code, the
scheduler hands every other member one target at a time, and once enough helpers
confirm the target enters the daily draw.

## Flow

1. `/start` → register, then send your **claim code**.
2. Each member gets **one** pending target from the queue.
3. The helper opens the link, taps the action, comes back and presses
   **I clicked it** → one slot fills.
4. A target that fills `SLOTS_PER_SPLIT` slots flips to **ready** → daily draw.
5. One target per `DEADLINE_HOURS` is lifted as the **winner** and broadcast.
6. Cheaters (skip streaks, impossible-speed clicks, never helping) get strikes
   and are auto-banned at 3.

## Files

| file | role |
|------|------|
| `config.py` | loads `.env`, exposes `CONFIG` (all endpoints via opaque env vars) |
| `db.py` | SQLite: users, targets, assignments, help_log; re-exports trust layer |
| `db_trust.py` | strikes, streaks, ban/unban, eligibility, leaderboards, logs |
| `scheduler.py` | round-robin assignment + cheat gates |
| `link_engine.py` | code validate, landing link builder |
| `dashboard.py` | admin inline-button panel |
| `bot.py` | aiogram 3 handlers + scheduler task |
| `.github/workflows/bot.yml` | 24/7 runner with auto-restart |

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # fill TELEGRAM_BOT_TOKEN, ADMIN_IDS + X_* vars
python bot.py
```

## Env

```
TELEGRAM_BOT_TOKEN=       # from @BotFather
ADMIN_IDS=                # comma separated telegram ids
DEADLINE_HOURS=20
SLOTS_PER_SPLIT=3
INVITE_COOLDOWN_SECONDS=45
MAX_HELPERS_PER_TARGET=60

# Opaque endpoint config (base64). Set on the host, never in the repo.
X_HOST=                   # base url of the landing site
X_PATH=                   # landing path
X_MODE_K=                 # mode query key
X_MODE_V=                 # mode query value
X_PAGE_K=                 # deep-link page key
X_PAGE_V=                 # deep-link page value
X_SCHEME=                 # deep-link scheme
X_DHOST=                  # deep-link host
```

## Admin dashboard

`/admin` (admins only): Overview · Cheaters · Leaderboard · Pending · Log.
Commands: `/ban <id>`, `/unban <id>`, `/broadcast <msg>`, `/winner`, `/stats`.

## 24/7

`.github/workflows/bot.yml` runs a 6h job with auto-restart and a schedule
re-trigger. Set `TELEGRAM_BOT_TOKEN` + `ADMIN_IDS` as repository **Secrets**.

## Encrypted source

Everything ships encrypted as `bundle.enc.b64` (AES-256-GCM, PBKDF2-SHA256 600k,
`TTHELP1` header). The passphrase is held by the owner only — not in the repo.

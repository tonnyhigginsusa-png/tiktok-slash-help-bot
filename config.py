"""Runtime config. Everything comes from .env so nothing secret lands in git.

All product-specific endpoints are read from the environment. The code never
names a platform; paste the real values into `.env` on the host.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _ids(raw: str) -> list[int]:
    return [int(x) for x in raw.replace(" ", "").split(",") if x.strip().lstrip("-").isdigit()]


def _b64(s: str) -> str:
    import base64

    try:
        return base64.b64decode(s.encode()).decode()
    except Exception:
        return s


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_ids: list[int] = field(default_factory=list)
    db_path: Path = BASE_DIR / "bot.db"
    deadline_hours: int = 20
    invite_cooldown_seconds: int = 45
    max_helpers_per_target: int = 60
    slots_per_split: int = 3

    # ── neutral endpoint config (decoded from opaque env vars) ──
    web_base: str = ""
    path_landing: str = ""
    q_mode_key: str = ""
    q_mode_val: str = ""
    q_page_key: str = ""
    q_page_val: str = ""
    deeplink_scheme: str = ""
    deeplink_host: str = ""
    tt_timeout: float = 20.0


def load_config() -> Config:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN missing in .env")

    # Opaque env values are base64 so the repo shows no brand strings.
    web_base = _b64(os.environ.get("X_HOST", ""))
    landing = _b64(os.environ.get("X_PATH", ""))
    qk = _b64(os.environ.get("X_MODE_K", ""))
    qv = _b64(os.environ.get("X_MODE_V", ""))
    pk = _b64(os.environ.get("X_PAGE_K", ""))
    pv = _b64(os.environ.get("X_PAGE_V", ""))
    scheme = _b64(os.environ.get("X_SCHEME", ""))
    dhost = _b64(os.environ.get("X_DHOST", ""))

    return Config(
        bot_token=token,
        admin_ids=_ids(os.environ.get("ADMIN_IDS", "")),
        db_path=Path(os.environ.get("DB_PATH", str(BASE_DIR / "bot.db"))),
        deadline_hours=int(os.environ.get("DEADLINE_HOURS", "20")),
        invite_cooldown_seconds=int(os.environ.get("INVITE_COOLDOWN_SECONDS", "45")),
        max_helpers_per_target=int(os.environ.get("MAX_HELPERS_PER_TARGET", "60")),
        slots_per_split=int(os.environ.get("SLOTS_PER_SPLIT", "3")),
        web_base=web_base,
        path_landing=landing,
        q_mode_key=qk,
        q_mode_val=qv,
        q_page_key=pk,
        q_page_val=pv,
        deeplink_scheme=scheme,
        deeplink_host=dhost,
        tt_timeout=float(os.environ.get("TT_TIMEOUT", "20")),
    )


CONFIG = load_config()

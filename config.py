"""Runtime config. Everything comes from .env so nothing secret lands in git."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _ids(raw: str) -> list[int]:
    return [int(x) for x in raw.replace(" ", "").split(",") if x.strip().lstrip("-").isdigit()]


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_ids: list[int] = field(default_factory=list)
    db_path: Path = BASE_DIR / "bot.db"
    deadline_hours: int = 20
    invite_cooldown_seconds: int = 45
    max_helpers_per_target: int = 60
    # TikTok side
    tt_api_base: str = "https://api16-normal-useast5.tiktokv.us"
    tt_web_base: str = "https://www.tiktok.com"
    tt_timeout: float = 20.0
    # how many helper slots a target needs before it is marked "ready to win"
    slots_per_split: int = 3


def load_config() -> Config:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN missing in .env")
    return Config(
        bot_token=token,
        admin_ids=_ids(os.environ.get("ADMIN_IDS", "")),
        db_path=Path(os.environ.get("DB_PATH", str(BASE_DIR / "bot.db"))),
        deadline_hours=int(os.environ.get("DEADLINE_HOURS", "20")),
        invite_cooldown_seconds=int(os.environ.get("INVITE_COOLDOWN_SECONDS", "45")),
        max_helpers_per_target=int(os.environ.get("MAX_HELPERS_PER_TARGET", "60")),
        tt_api_base=os.environ.get("TT_API_BASE", "https://api16-normal-useast5.tiktokv.us"),
        tt_web_base=os.environ.get("TT_WEB_BASE", "https://www.tiktok.com"),
        tt_timeout=float(os.environ.get("TT_TIMEOUT", "20")),
        slots_per_split=int(os.environ.get("SLOTS_PER_SPLIT", "3")),
    )


CONFIG = load_config()

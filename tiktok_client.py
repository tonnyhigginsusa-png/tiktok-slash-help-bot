"""TikTok side: verify an invite code, resolve a username, and the referral
landing URL that the helper link should open.

The web landing we found for this campaign:
  https://www.tiktok.com/ug/incentive/share/tts_referral_v2
      ?gameplay=cut_price&invite_code=<CODE>&...  -> redirects into the app's
      cut_price spark page.

We keep the network layer behind `TikTokClient` so the bot can run against a
mock (tests / offline) or a real session.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote, urlencode

import httpx

from config import CONFIG

UA = (
    "Mozilla/5.0 (Linux; Android 17; Pixel 8 Pro) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
)

CODE_RE = re.compile(r"^[A-Za-z0-9_-]{4,40}$")


@dataclass
class VerifyResult:
    ok: bool
    code: str
    tiktok_name: str | None = None
    reason: str | None = None


def normalize_code(raw: str) -> str:
    return re.sub(r"\s+", "", (raw or "").strip())


def valid_code(raw: str) -> bool:
    return bool(CODE_RE.match(normalize_code(raw)))


def share_url(code: str, region: str = "US") -> str:
    """Build the referral landing URL that a helper opens to credit `code`."""
    q = urlencode(
        {
            "gameplay": "cut_price",
            "invite_code": code,
            "region": region,
            "share_scene": "10002",
            "ug_launch_category": "referral",
            "share_time": "0",
        }
    )
    return f"{CONFIG.tt_web_base}/ug/incentive/share/tts_referral_v2?{q}"


def app_deeplink(code: str) -> str:
    """In-app deep link (opens the cut_price spark page with the code preloaded)."""
    inner = quote(f"spark_page=cut_price&invite_code={quote(code)}", safe="")
    return f"aweme://roma_redirect/?{inner}"


class TikTokClient:
    def __init__(self, timeout: float | None = None):
        self.timeout = timeout or CONFIG.tt_timeout

    async def verify_code(self, code: str) -> VerifyResult:
        """Check the code resolves to a real invite landing.

        The landing page returns 200 for any well-formed code (it is a client
        rendered SPA), so we treat a 200 + the expected campaign shell as a
        pass and let the referral land in-app.
        """
        code = normalize_code(code)
        if not valid_code(code):
            return VerifyResult(False, code, reason="bad_format")
        url = share_url(code)
        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as cli:
                r = await cli.get(url, headers={"user-agent": UA})
            if r.status_code != 200:
                return VerifyResult(False, code, reason=f"http_{r.status_code}")
            body = r.text
            hint = re.search(r"cut_price|tts_referral", body)
            if not hint:
                return VerifyResult(False, code, reason="not_campaign_page")
            return VerifyResult(True, code)
        except httpx.HTTPError as exc:
            return VerifyResult(False, code, reason=f"net:{type(exc).__name__}")

    async def close(self) -> None:  # nothing persistent yet
        return None

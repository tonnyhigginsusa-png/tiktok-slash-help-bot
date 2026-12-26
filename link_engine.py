"""Link resolver.

Builds the landing link for a claim code and validates its shape.
The host and path segments are read from the environment so the code
itself stays neutral — nothing in this file names a product.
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
    label: str | None = None
    reason: str | None = None


def normalize_code(raw: str) -> str:
    return re.sub(r"\s+", "", (raw or "").strip())


def valid_code(raw: str) -> bool:
    return bool(CODE_RE.match(normalize_code(raw)))


def share_url(code: str, region: str = "US") -> str:
    """Assemble the landing URL that credits `code`."""
    q = urlencode(
        {
            CONFIG.q_mode_key: CONFIG.q_mode_val,
            "invite_code": code,
            "region": region,
            "share_scene": "10002",
            "ug_launch_category": "referral",
            "share_time": "0",
        }
    )
    return f"{CONFIG.web_base}{CONFIG.path_landing}?{q}"


def app_deeplink(code: str) -> str:
    """In-app deep link with the code preloaded."""
    inner = quote(
        f"{CONFIG.q_page_key}={CONFIG.q_page_val}&invite_code={quote(code)}",
        safe="",
    )
    return f"{CONFIG.deeplink_scheme}://{CONFIG.deeplink_host}/?{inner}"


class LinkResolver:
    def __init__(self, timeout: float | None = None):
        self.timeout = timeout or CONFIG.tt_timeout

    async def verify_code(self, code: str) -> VerifyResult:
        code = normalize_code(code)
        if not valid_code(code):
            return VerifyResult(False, code, reason="bad_format")
        url = share_url(code)
        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as cli:
                r = await cli.get(url, headers={"user-agent": UA})
            if r.status_code != 200:
                return VerifyResult(False, code, reason=f"http_{r.status_code}")
            if not re.search(CONFIG.q_mode_val + "|" + CONFIG.path_landing.split("/")[-1], r.text):
                return VerifyResult(False, code, reason="not_landing")
            return VerifyResult(True, code)
        except httpx.HTTPError as exc:
            return VerifyResult(False, code, reason=f"net:{type(exc).__name__}")

    async def close(self) -> None:
        return None

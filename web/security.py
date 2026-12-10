"""Security helpers, signed cookie payloads, allowlists, and input validators for the web dashboard."""

import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import time
from typing import Any, Dict, Optional
from urllib.parse import urlencode

DISCORD_API_BASE = "https://discord.com/api/v10"
INVITE_PERMISSIONS = "1391856053494"
SESSION_COOKIE_NAME = "rookie_session"
OAUTH_STATE_COOKIE = "rookie_oauth_state"
SESSION_TTL_SECONDS = 86400 * 7

DEFAULT_SUPPORT_URL = "https://discord.gg/BTsTUhSspt"
_EPHEMERAL_SECRET = secrets.token_hex(32)

# Allowlist error codes so untrusted ?err= query text is never reflected into HTML (XSS guard).
_DASHBOARD_ERRORS: Dict[str, str] = {
    "blacklist_limit": "Blacklist limit reached (100 max).",
    "invalid_counting_channel": "Please select a valid Counting channel.",
    "invalid_starboard_channel": "Please select a valid Starboard channel.",
    "empty_autoresponder": "Trigger and response cannot be empty.",
    "autoresponder_limit": "Auto-responder limit reached (50 max).",
    "missing_schedule_channel": "Please pick a target channel for the schedule.",
    "invalid_schedule": "Provide either an interval (1m to 30d) or valid HH:MM daily time + message.",
    "invalid_autorole": "Please choose at least one valid Member or Bot role.",
    "invalid_level_role": "Level must be between 1 and 200 and a valid role must be selected.",
    "channel_create_failed": "Could not create channel. Check channel name and bot Manage Channels permission.",
    "channel_timer_failed": "Please select a valid channel and duration/slowmode setting.",
    "invalid_ignored_channel": "Please select a valid channel and ignore scope (AutoMod or No-XP).",
    "announce_failed": "Could not send announcement embed. Choose a valid channel and enter a message.",
    "invalid_import_json": "Invalid JSON backup file. Paste valid JSON exported from RookieBot.",
}

_AUTO_CHANNEL_PRESETS: Dict[str, tuple] = {
    "mod-logs": ("mod-logs", True),
    "welcome": ("welcome", False),
    "goodbye": ("goodbye", False),
    "suggestions": ("suggestions", False),
    "ticket-transcripts": ("ticket-transcripts", True),
    "counting": ("counting", False),
    "starboard": ("starboard", False),
    "announcements": ("announcements", False),
}

_SECURITY_HEADERS: Dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
}


def _get_config() -> Dict[str, str]:
    base_url = os.getenv("WEB_BASE_URL", "http://localhost:8080").rstrip("/")
    support_url = os.getenv("SUPPORT_SERVER_URL", DEFAULT_SUPPORT_URL).strip() or DEFAULT_SUPPORT_URL
    return {
        "token": os.getenv("DISCORD_TOKEN", ""),
        "client_id": os.getenv("DISCORD_CLIENT_ID", "1573972129605492856"),
        "client_secret": os.getenv("DISCORD_CLIENT_SECRET", ""),
        "base_url": base_url,
        "redirect_uri": f"{base_url}/callback",
        "session_secret": os.getenv("WEB_SESSION_SECRET") or _EPHEMERAL_SECRET,
        "store_url": os.getenv("PREMIUM_STORE_URL", "https://discord.com/application-directory"),
        "support_url": support_url,
        "owner_id": os.getenv("BOT_OWNER_ID", "").strip(),
        "topgg_webhook_auth": os.getenv("TOPGG_WEBHOOK_AUTH", "").strip(),
        "price_label": os.getenv("PREMIUM_PRICE_LABEL", "$1/mo"),
        "port": os.getenv("WEB_PORT", "8080"),
    }


def _invite_url(client_id: str, guild_id: Optional[str] = None) -> str:
    params = {
        "client_id": client_id,
        "permissions": INVITE_PERMISSIONS,
        "scope": "bot applications.commands",
    }
    if guild_id:
        params["guild_id"] = guild_id
        params["disable_guild_select"] = "true"
    return f"https://discord.com/oauth2/authorize?{urlencode(params)}"


def sign_payload(payload: Dict[str, Any], secret: str) -> str:
    """Serialize and HMAC-SHA256 sign a JSON cookie payload."""
    data = dict(payload)
    data["_iat"] = int(time.time())
    raw = base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode("utf-8")).decode("ascii")
    sig = hmac.new(secret.encode("utf-8"), raw.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def verify_payload(token: Optional[str], secret: str, max_age: int = SESSION_TTL_SECONDS) -> Optional[Dict[str, Any]]:
    """Verify HMAC signature and expiry of a signed cookie token."""
    if not token or "." not in token:
        return None
    raw, sig = token.rsplit(".", 1)
    expected = hmac.new(secret.encode("utf-8"), raw.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(raw.encode("ascii")).decode("utf-8"))
        if int(time.time()) - int(data.get("_iat", 0)) > max_age:
            return None
        return data
    except Exception:
        return None


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _parse_guild_id(raw: str) -> Optional[int]:
    """Parse a positive ASCII snowflake/row ID (isascii blocks Unicode digits like '²' that pass isdigit)."""
    if not raw or not raw.isascii() or not raw.isdigit():
        return None
    val = int(raw)
    return val if val > 0 else None


def _has_manage_perms(perm_str: Any) -> bool:
    """Return True if Discord permissions bitmask includes ADMINISTRATOR (0x8) or MANAGE_GUILD (0x20)."""
    try:
        perms = int(perm_str)
    except (TypeError, ValueError):
        return False
    return bool((perms & 0x8) or (perms & 0x20))

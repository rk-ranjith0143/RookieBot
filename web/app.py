import asyncio
import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import time
from collections import deque
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

import aiohttp
from aiohttp import web
from dotenv import load_dotenv

import database
from cogs.reminders import parse_time_string
from cogs.scheduler import format_interval_human, format_schedule_cadence
from time_utils import TIMEZONE_PRESETS, compute_next_daily_timestamp, parse_clock_time, parse_timezone

load_dotenv()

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


def _html_response(
    title: str,
    body: str,
    session: Optional[Dict[str, Any]] = None,
    client_id: str = "1573972129605492856",
    status: int = 200,
) -> web.Response:
    return web.Response(
        text=_page_shell(title, body, session=session, client_id=client_id),
        content_type="text/html",
        status=status,
        headers=_SECURITY_HEADERS,
    )


def _has_manage_perms(perm_str: Any) -> bool:
    """Return True if Discord permissions bitmask includes ADMINISTRATOR (0x8) or MANAGE_GUILD (0x20)."""
    try:
        perms = int(perm_str)
    except (TypeError, ValueError):
        return False
    return bool((perms & 0x8) or (perms & 0x20))


def _page_shell(title: str, body: str, session: Optional[Dict[str, Any]] = None, client_id: str = "1573972129605492856") -> str:
    if session and session.get("user"):
        uname = _esc(session["user"].get("username", "User"))
        nav_right = (
            f'<a class="btn btn-secondary" href="/dashboard">Dashboard ({uname})</a>'
            f'<a class="btn btn-ghost" href="/logout">Log out</a>'
        )
    else:
        nav_right = (
            f'<a class="btn btn-secondary" href="{_esc(_invite_url(client_id))}" target="_blank" rel="noopener">Invite Bot</a>'
            f'<a class="btn btn-primary" href="/login">Login with Discord</a>'
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{_esc(title)} — RookieBot</title>
  <style>
    :root {{
      --bg: #0f1117;
      --surface: #181b24;
      --surface-2: #222634;
      --border: #2e3447;
      --text: #eef1f7;
      --muted: #9aa4bf;
      --accent: #5865f2;
      --accent-hover: #4752c4;
      --green: #3ba55d;
      --gold: #f5b942;
      --red: #ed4245;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.55;
    }}
    a {{ color: inherit; text-decoration: none; }}
    .nav {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      padding: 16px 24px;
      background: rgba(24, 27, 36, 0.92);
      border-bottom: 1px solid var(--border);
      position: sticky;
      top: 0;
      backdrop-filter: blur(8px);
      z-index: 10;
    }}
    .brand {{ display: flex; align-items: center; gap: 10px; font-weight: 800; font-size: 1.15rem; }}
    .brand-badge {{
      font-size: 0.72rem;
      background: var(--accent);
      padding: 2px 8px;
      border-radius: 999px;
      font-weight: 700;
    }}
    .nav-links {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
    .container {{ max-width: 1120px; margin: 0 auto; padding: 32px 20px 64px; }}
    .btn {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 9px 16px;
      border-radius: 8px;
      font-weight: 600;
      font-size: 0.92rem;
      border: 1px solid transparent;
      cursor: pointer;
      transition: background 0.15s ease, border-color 0.15s ease;
    }}
    .btn-primary {{ background: var(--accent); color: #fff; }}
    .btn-primary:hover {{ background: var(--accent-hover); }}
    .btn-secondary {{ background: var(--surface-2); border-color: var(--border); color: var(--text); }}
    .btn-secondary:hover {{ border-color: var(--accent); }}
    .btn-gold {{ background: var(--gold); color: #16181d; }}
    .btn-ghost {{ background: transparent; color: var(--muted); border-color: var(--border); }}
    .btn-ghost:hover {{ color: var(--text); }}
    .hero {{
      text-align: center;
      padding: 44px 20px;
      background: radial-gradient(circle at top, rgba(88,101,242,0.22), transparent 65%);
      border: 1px solid var(--border);
      border-radius: 16px;
      margin-bottom: 32px;
    }}
    .hero h1 {{ margin: 0 0 12px; font-size: clamp(1.9rem, 4vw, 2.8rem); }}
    .hero p {{ max-width: 680px; margin: 0 auto 24px; color: var(--muted); font-size: 1.05rem; }}
    .hero-actions {{ display: flex; gap: 12px; justify-content: center; flex-wrap: wrap; }}
    .grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
      gap: 16px;
      margin-bottom: 32px;
    }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 20px;
    }}
    .card h3 {{ margin-top: 0; margin-bottom: 8px; font-size: 1.06rem; }}
    .card p, .muted {{ color: var(--muted); margin: 0; }}
    .pill {{
      display: inline-block;
      padding: 3px 10px;
      border-radius: 999px;
      font-size: 0.78rem;
      font-weight: 700;
    }}
    .pill-green {{ background: rgba(59,165,93,0.18); color: #6be293; }}
    .pill-gold {{ background: rgba(245,185,66,0.18); color: #ffd479; }}
    .pill-muted {{ background: var(--surface-2); color: var(--muted); }}
    .alert {{
      padding: 12px 16px;
      border-radius: 10px;
      margin-bottom: 20px;
      background: rgba(59,165,93,0.15);
      border: 1px solid rgba(59,165,93,0.45);
    }}
    .alert-warn {{
      background: rgba(245,185,66,0.12);
      border-color: rgba(245,185,66,0.45);
      color: #ffd98a;
    }}
    form label {{ display: block; font-weight: 600; margin-bottom: 6px; font-size: 0.92rem; }}
    select, input[type="text"], textarea {{
      width: 100%;
      padding: 10px 12px;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--bg);
      color: var(--text);
      font-size: 0.94rem;
      margin-bottom: 14px;
    }}
    .toggle-row {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 10px 12px;
      background: var(--surface-2);
      border-radius: 8px;
      margin-bottom: 10px;
    }}
    .toggle-row input {{ width: 18px; height: 18px; accent-color: var(--accent); }}
    .chip {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 4px 10px;
      background: var(--surface-2);
      border: 1px solid var(--border);
      border-radius: 999px;
      font-size: 0.85rem;
      margin: 4px 6px 4px 0;
    }}
    .chip button {{
      background: none;
      border: none;
      color: var(--red);
      cursor: pointer;
      font-weight: 800;
      padding: 0 2px;
    }}
    .guild-head {{ display: flex; align-items: center; gap: 12px; }}
    .guild-icon {{
      width: 42px;
      height: 42px;
      border-radius: 10px;
      background: var(--accent);
      display: flex;
      align-items: center;
      justify-content: center;
      font-weight: 800;
      flex-shrink: 0;
      overflow: hidden;
    }}
    .guild-icon img {{ width: 100%; height: 100%; object-fit: cover; }}
    .btn-danger {{ background: rgba(237,66,69,0.18); border-color: rgba(237,66,69,0.5); color: #ff8e90; }}
    .footer {{
      border-top: 1px solid var(--border);
      padding: 24px 20px;
      text-align: center;
      color: var(--muted);
      font-size: 0.88rem;
    }}
    .footer a {{ color: var(--text); text-decoration: underline; margin: 0 8px; }}
  </style>
</head>
<body>
  <nav class="nav">
    <a class="brand" href="/">🚀 RookieBot <span class="brand-badge">31 Cogs • 91 Commands</span></a>
    <div class="nav-links">
      <a class="btn btn-ghost" href="/commands">Commands</a>
      <a class="btn btn-ghost" href="https://github.com/rk-ranjith0143/RookieBot/wiki" target="_blank" rel="noopener">Wiki</a>
      <a class="btn btn-ghost" href="/support" target="_blank" rel="noopener">Support</a>
      {nav_right}
    </div>
  </nav>
  <main class="container">
    {body}
  </main>
  <footer class="footer">
    RookieBot — Enterprise Discord Community Suite &bull;
    <a href="/invite" target="_blank" rel="noopener">Invite Bot</a>
    <a href="/support" target="_blank" rel="noopener">Support Server</a>
    <a href="/terms">Terms</a>
    <a href="/privacy">Privacy</a>
    <a href="https://github.com/rk-ranjith0143/RookieBot" target="_blank" rel="noopener">GitHub</a>
  </footer>
</body>
</html>"""


class RookieWebDashboard:
    """Lightweight aiohttp web dashboard backed by Discord OAuth2 and shared SQLite."""

    def __init__(self):
        self._http_requests_total = 0
        self._rate_buckets: Dict[str, deque] = {}
        self.app = web.Application(middlewares=[self._request_middleware])
        self.http: Optional[aiohttp.ClientSession] = None
        self._api_cache: Dict[str, tuple[float, Any]] = {}
        self.app.on_startup.append(self._on_startup)
        self.app.on_cleanup.append(self._on_cleanup)
        self.app.add_routes(
            [
                web.get("/", self.home),
                web.get("/commands", self.commands_page),
                web.get("/leaderboard/{guild_id}", self.public_leaderboard),
                web.get("/invite", self.invite_redirect),
                web.get("/support", self.support_redirect),
                web.get("/discord", self.support_redirect),
                web.get("/terms", self.terms_page),
                web.get("/privacy", self.privacy_page),
                web.get("/health", self.health),
                web.get("/metrics", self.metrics),
                web.get("/api/stats", self.api_stats),
                web.post("/webhooks/topgg", self.topgg_webhook),
                web.get("/login", self.login),
                web.get("/callback", self.callback),
                web.get("/logout", self.logout),
                web.get("/dashboard", self.dashboard_home),
                web.get("/admin/servers", self.admin_servers),
                web.get("/dashboard/{guild_id}", self.dashboard_guild_get),
                web.post("/dashboard/{guild_id}", self.dashboard_guild_post),
                web.post("/dashboard/{guild_id}/words", self.dashboard_words_post),
                web.post("/dashboard/{guild_id}/counting", self.dashboard_counting_post),
                web.post("/dashboard/{guild_id}/starboard", self.dashboard_starboard_post),
                web.post("/dashboard/{guild_id}/autoresponders", self.dashboard_autoresponders_post),
                web.post("/dashboard/{guild_id}/schedules", self.dashboard_schedules_post),
                web.post("/dashboard/{guild_id}/autoroles", self.dashboard_autoroles_post),
                web.post("/dashboard/{guild_id}/levelroles", self.dashboard_levelroles_post),
                web.post("/dashboard/{guild_id}/channels", self.dashboard_channels_post),
                web.post("/dashboard/{guild_id}/channel-timer", self.dashboard_channel_timer_post),
                web.post("/dashboard/{guild_id}/ignored-channels", self.dashboard_ignored_channels_post),
                web.post("/dashboard/{guild_id}/announce", self.dashboard_announce_post),
                web.get("/dashboard/{guild_id}/export.json", self.dashboard_export_json),
                web.post("/dashboard/{guild_id}/import-json", self.dashboard_import_json),
                web.post("/dashboard/{guild_id}/reactionroles", self.dashboard_reactionroles_post),
            ]
        )

    async def _on_startup(self, app: web.Application):
        await database.init_db()
        self.http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12))

    async def _on_cleanup(self, app: web.Application):
        if self.http and not self.http.closed:
            await self.http.close()

    @web.middleware
    async def _request_middleware(self, request: web.Request, handler):
        """Track request count and apply bounded sliding-window rate limiting per client IP."""
        self._http_requests_total += 1
        max_req = int(os.getenv("WEB_RATE_LIMIT_MAX", "180") or 180)
        if max_req > 0 and request.path not in ("/health", "/metrics"):
            ip = (request.headers.get("CF-Connecting-IP") or request.remote or "local").split(",")[0].strip()
            now = time.monotonic()
            if len(self._rate_buckets) >= 4096:
                self._rate_buckets.clear()
            bucket = self._rate_buckets.setdefault(ip, deque(maxlen=max_req + 5))
            while bucket and (now - bucket[0]) >= 60.0:
                bucket.popleft()
            if len(bucket) >= max_req:
                return web.Response(text="Too Many Requests. Please slow down.", status=429)
            bucket.append(now)
        return await handler(request)

    async def _get_session(self, request: web.Request, cfg: Dict[str, str]) -> Optional[Dict[str, Any]]:
        cookie_val = request.cookies.get(SESSION_COOKIE_NAME)
        payload = verify_payload(cookie_val, cfg["session_secret"])
        if not payload:
            return None
        sid = payload.get("sid")
        if isinstance(sid, str) and sid:
            return await database.get_web_session(sid)
        return payload

    async def _discord_bot_get(self, path: str, cfg: Dict[str, str], ttl: float = 30.0) -> Optional[Any]:
        now = time.monotonic()
        cached = self._api_cache.get(path)
        if cached and (now - cached[0]) < ttl:
            return cached[1]
        if not cfg["token"] or not self.http:
            return None
        headers = {"Authorization": f"Bot {cfg['token']}"}
        async with self.http.get(f"{DISCORD_API_BASE}{path}", headers=headers) as resp:
            if resp.status == 200:
                data = await resp.json()
                if len(self._api_cache) >= 256:
                    self._api_cache.clear()
                self._api_cache[path] = (now, data)
                return data
            return None

    async def _discord_bot_write(
        self,
        method: str,
        path: str,
        cfg: Dict[str, str],
        payload: Optional[Dict[str, Any]] = None,
    ) -> Optional[Any]:
        """Execute a mutating Discord Bot REST request (POST/PATCH/PUT) and invalidate API cache."""
        if not cfg["token"] or not self.http:
            return None
        headers = {"Authorization": f"Bot {cfg['token']}"}
        async with self.http.request(method, f"{DISCORD_API_BASE}{path}", headers=headers, json=payload) as resp:
            if resp.status in (200, 201, 204):
                self._api_cache.clear()
                if resp.status == 204:
                    return {}
                try:
                    return await resp.json()
                except Exception:
                    return {}
            return None

    async def _create_guild_text_channel(
        self, gid: int, name: str, staff_only: bool, cfg: Dict[str, str]
    ) -> Optional[int]:
        """Create a text channel (or return matching existing one) via Discord Bot REST API."""
        slug = "".join(ch if (ch.isalnum() or ch == "-") else "-" for ch in name.lower().replace(" ", "-"))
        slug = "-".join(part for part in slug.split("-") if part)[:90]
        if not slug:
            return None

        existing_channels = await self._discord_bot_get(f"/guilds/{gid:d}/channels", cfg) or []
        for ch in existing_channels:
            if ch.get("type") in (0, 5) and str(ch.get("name", "")).lower() == slug:
                return _parse_guild_id(str(ch.get("id", "")))

        payload: Dict[str, Any] = {"name": slug, "type": 0}
        if staff_only:
            payload["permission_overwrites"] = [
                {"id": str(gid), "type": 0, "deny": "1024", "allow": "0"},
            ]
        created = await self._discord_bot_write("POST", f"/guilds/{gid:d}/channels", cfg, payload=payload)
        if isinstance(created, dict) and created.get("id"):
            return _parse_guild_id(str(created["id"]))
        return None

    async def _resolve_or_create_channel(
        self, raw_val: str, gid: int, cfg: Dict[str, str]
    ) -> Optional[int]:
        """Resolve an existing channel ID or auto-create a preset channel from '__create__:<slug>'."""
        val = (raw_val or "").strip()
        if val.startswith("__create__:"):
            preset_key = val.split(":", 1)[1]
            preset = _AUTO_CHANNEL_PRESETS.get(preset_key)
            if not preset:
                return None
            ch_name, staff_only = preset
            return await self._create_guild_text_channel(gid, ch_name, staff_only, cfg)
        return _parse_guild_id(val)

    async def _resolve_user_profiles(
        self, user_ids: List[Any], cfg: Dict[str, str]
    ) -> Dict[int, Dict[str, Any]]:
        """Resolve cached usernames/avatars from SQLite with a bounded Discord API fallback."""
        unique_ids: List[int] = []
        seen = set()
        for raw_uid in user_ids:
            uid = _parse_guild_id(str(raw_uid)) if raw_uid is not None else None
            if uid and uid not in seen:
                seen.add(uid)
                unique_ids.append(uid)
        if not unique_ids:
            return {}

        profiles = await database.get_user_profiles_map(unique_ids)
        missing = [uid for uid in unique_ids if uid not in profiles][:15]
        if missing and cfg.get("token") and self.http:
            fetched: List[Dict[str, Any]] = []
            for uid in missing:
                user_data = await self._discord_bot_get(f"/users/{uid:d}", cfg, ttl=300)
                if not isinstance(user_data, dict):
                    continue
                display_name = str(user_data.get("global_name") or user_data.get("username") or "").strip()
                if not display_name:
                    continue
                av_hash = str(user_data.get("avatar") or "").strip()
                if av_hash:
                    ext = "gif" if av_hash.startswith("a_") else "png"
                    avatar_url = f"https://cdn.discordapp.com/avatars/{uid:d}/{av_hash}.{ext}?size=64"
                else:
                    avatar_url = f"https://cdn.discordapp.com/embed/avatars/{(uid >> 22) % 6}.png"
                row = {"user_id": uid, "username": display_name[:100], "avatar_url": avatar_url}
                fetched.append(row)
                profiles[uid] = row
            if fetched:
                await database.upsert_user_profiles(fetched)
        return profiles

    def _render_user_chip(
        self, prefix: str, raw_uid: Any, profiles: Dict[int, Dict[str, Any]]
    ) -> str:
        """Render an XSS-safe leaderboard user row chip with cached avatar + username."""
        uid = _parse_guild_id(str(raw_uid)) if raw_uid is not None else None
        prof = profiles.get(uid) if uid is not None else None
        if prof and prof.get("username"):
            av = str(prof.get("avatar_url") or "")
            img_html = ""
            if av.startswith("https://cdn.discordapp.com/"):
                img_html = (
                    f'<img src="{_esc(av)}" alt="" width="22" height="22" '
                    f'style="width:22px;height:22px;border-radius:50%;object-fit:cover;vertical-align:middle;" />'
                )
            label_html = f'{img_html}<strong>{_esc(prof["username"])}</strong>'
        else:
            label_html = f'User <code>{_esc(raw_uid)}</code>'
        return f'<span style="display:inline-flex;align-items:center;gap:8px;">{_esc(prefix)} {label_html}</span>'

    async def topgg_webhook(self, request: web.Request) -> web.Response:
        """Receive authenticated Top.gg upvote webhooks and store unclaimed user vote rewards."""
        cfg = _get_config()
        expected = cfg.get("topgg_webhook_auth", "")
        if not expected:
            return web.json_response({"error": "Webhook authentication is not configured."}, status=503)

        auth_hdr = request.headers.get("Authorization", "").strip()
        bearer_expected = expected if expected.lower().startswith("bearer ") else f"Bearer {expected}"
        if not (hmac.compare_digest(auth_hdr, expected) or hmac.compare_digest(auth_hdr, bearer_expected)):
            return web.json_response({"error": "Unauthorized"}, status=401)

        try:
            payload = await request.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON body"}, status=400)

        if not isinstance(payload, dict):
            return web.json_response({"error": "Invalid payload"}, status=400)

        uid = _parse_guild_id(str(payload.get("user", "")))
        if uid is None:
            return web.json_response({"error": "Invalid voter user ID"}, status=400)

        vote_type = str(payload.get("type", "upvote")).lower()
        if vote_type not in ("upvote", "test"):
            return web.json_response({"status": "ignored", "type": vote_type})

        vote_id = await database.record_user_vote(
            user_id=uid,
            source="topgg",
            is_weekend=bool(payload.get("isWeekend", False)),
        )
        return web.json_response({"status": "ok", "vote_id": vote_id})

    async def health(self, request: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "service": "rookie-web"})

    async def metrics(self, request: web.Request) -> web.Response:
        """Expose Prometheus text-format metrics for telemetry, cache efficiency, and web traffic."""
        telemetry = await database.get_bot_telemetry() or {}
        cache_stats = database.get_cache_stats()
        started_at = float(telemetry.get("started_at") or 0)
        uptime_sec = max(0, int(time.time() - started_at)) if started_at > 0 else 0
        lines = [
            "# HELP rookiebot_guilds Connected Discord servers",
            "# TYPE rookiebot_guilds gauge",
            f"rookiebot_guilds {int(telemetry.get('guild_count') or 0)}",
            "# HELP rookiebot_users Total members across connected servers",
            "# TYPE rookiebot_users gauge",
            f"rookiebot_users {int(telemetry.get('user_count') or 0)}",
            "# HELP rookiebot_commands Registered top-level slash commands",
            "# TYPE rookiebot_commands gauge",
            f"rookiebot_commands {int(telemetry.get('command_count') or 91)}",
            "# HELP rookiebot_uptime_seconds Bot process uptime in seconds",
            "# TYPE rookiebot_uptime_seconds gauge",
            f"rookiebot_uptime_seconds {uptime_sec}",
            "# HELP rookiebot_db_cache_hits SQLite read-through cache hits",
            "# TYPE rookiebot_db_cache_hits counter",
            f"rookiebot_db_cache_hits {int(cache_stats.get('hits', 0))}",
            "# HELP rookiebot_db_cache_misses SQLite read-through cache misses",
            "# TYPE rookiebot_db_cache_misses counter",
            f"rookiebot_db_cache_misses {int(cache_stats.get('misses', 0))}",
            "# HELP rookiebot_db_cache_entries Active cached config entries",
            "# TYPE rookiebot_db_cache_entries gauge",
            f"rookiebot_db_cache_entries {int(cache_stats.get('entries', 0))}",
            "# HELP rookiebot_http_requests_total Total HTTP requests handled by rookie-web",
            "# TYPE rookiebot_http_requests_total counter",
            f"rookiebot_http_requests_total {int(self._http_requests_total)}",
        ]
        return web.Response(
            text="\n".join(lines) + "\n",
            content_type="text/plain",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    async def api_stats(self, request: web.Request) -> web.Response:
        telemetry = await database.get_bot_telemetry()
        if not telemetry:
            return web.json_response(
                {"status": "ok", "online": False, "guilds": 0, "users": 0, "commands": 87, "uptime_seconds": 0}
            )
        started_at = float(telemetry.get("started_at") or 0)
        uptime_sec = max(0, int(time.time() - started_at)) if started_at > 0 else 0
        is_online = (time.time() - float(telemetry.get("updated_at") or 0)) < 900
        return web.json_response(
            {
                "status": "ok",
                "online": is_online,
                "guilds": int(telemetry.get("guild_count") or 0),
                "users": int(telemetry.get("user_count") or 0),
                "commands": int(telemetry.get("command_count") or 91),
                "uptime_seconds": uptime_sec,
            }
        )

    async def invite_redirect(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        return web.HTTPFound(_invite_url(cfg["client_id"]))

    async def support_redirect(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        return web.HTTPFound(cfg["support_url"])

    def _render_legal_doc(self, title: str, filename: str, session: Optional[Dict[str, Any]], client_id: str) -> web.Response:
        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        doc_path = os.path.join(root_dir, filename)
        try:
            with open(doc_path, "r", encoding="utf-8") as fh:
                lines = fh.read().splitlines()
        except OSError:
            lines = [f"{title} document unavailable."]

        blocks: List[str] = []
        for raw_line in lines:
            line = raw_line.strip()
            if not line or line == "---":
                continue
            if line.startswith("# "):
                blocks.append(f"<h1>{_esc(line[2:])}</h1>")
            elif line.startswith("## "):
                blocks.append(f"<h3 style='margin-top:20px;'>{_esc(line[3:])}</h3>")
            elif line.startswith("### "):
                blocks.append(f"<h4 style='margin-top:14px;color:var(--muted);'>{_esc(line[4:])}</h4>")
            elif line.startswith("- "):
                blocks.append(f"<p style='margin:4px 0 4px 14px;'>&bull; {_esc(line[2:])}</p>")
            else:
                blocks.append(f"<p style='margin:6px 0;'>{_esc(line)}</p>")

        body = f'<div class="card">{"".join(blocks)}</div>'
        return _html_response(title, body, session=session, client_id=client_id)

    async def terms_page(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        return self._render_legal_doc("Terms of Service", "TERMS.md", await self._get_session(request, cfg), cfg["client_id"])

    async def privacy_page(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        return self._render_legal_doc("Privacy Policy", "PRIVACY.md", await self._get_session(request, cfg), cfg["client_id"])

    async def commands_page(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        session = await self._get_session(request, cfg)
        sections = [
            ("🛡️ Security, Moderation & AutoMod", [
                ("/kick", "Kick a member with hierarchy check & DM alert"),
                ("/ban", "Permanently ban a user with optional message purge"),
                ("/tempban", "Temporarily ban a user (e.g. 2h, 7d) with auto-unban"),
                ("/unban", "Unban a user by their numeric Discord ID"),
                ("/timeout / /untimeout", "Mute or unmute a member (up to 28 days)"),
                ("/clear", "Bulk delete up to 100 messages (optional user filter)"),
                ("/slowmode / /lock / /unlock / /nick", "Control channel slowmode, lock channels, or manage member nicknames"),
                ("/warn / /warnings / /delwarn / /clearwarns / /modlogs / /case", "Track warnings (3/5/7 auto-escalation) & full moderation case history"),
                ("/automod status / toggle / ignore / word", "5 protection shields, channel exceptions & custom word blacklist"),
                ("/verifysetup / /verifystatus / /verifyremove", "1-click green Verify button gate"),
            ]),
            ("⚙️ Setup, Logs & Roles", [
                ("/serversetup [template]", "1-click full server builder: creates roles, channels & auto-wires modules"),
                ("/settings", "All-in-one interactive server dashboard inside Discord"),
                ("/setlogs / /setwelcome / /setleave / /testwelcome", "Audit logs (10 events) & custom/previewable join & leave cards"),
                ("/ticketsetup / /ticket add / remove / rename / close", "Private support tickets with Claim button, staff controls & .txt transcripts"),
                ("/apply setup / status / disable", "Custom 5-question modal staff applications with Accept/Deny"),
                ("/rolepanel / /rolemenu", "Persistent button panels & exclusive dropdown role menus"),
                ("/reactionrole add / remove / list", "Classic emoji reaction roles persisted in SQLite"),
                ("/temprole / /role / /autorole", "Timed auto-expiring roles, manual toggle & join auto-roles"),
                ("/serverstats setup / refresh / remove", "Live Total, Human & Bot voice counters"),
            ]),
            ("📈 Leveling, Economy & Community", [
                ("/rank / /leaderboard / /levelrole / /xp give / set / reset / ignore", "Chat & Voice XP, milestone roles, No-XP channels & admin XP tools"),
                ("/balance / /richest / /daily / /work / /pay", "Server wallets, streak-bonus daily rewards, career shifts & transfers"),
                ("/coinflip / /slots / /rob", "Coin flip, 3-reel slots (up to 10x), and heist minigame"),
                ("/shop view / add / remove / /buy / /inventory", "Buy custom role perks and items with server coins"),
                ("/counting setup / stats / leaderboard / disable", "Collaborative counting channel with safe math"),
                ("/giveaway start / list / end / reroll", "Restart-safe timed giveaways with winner rerolls"),
                ("/birthday set / view / upcoming / setup", "Birthday calendar & automated celebrations"),
                ("/invites / /inviteleaderboard / /invitebonus", "Real-time invite tracking & leaver deduction"),
                ("/suggest / /suggeststatus / /starboard / /poll", "Voting suggestions, starboard & up to 10-option polls"),
            ]),
            ("🧰 Utilities, Automation & Premium", [
                ("/schedule add / list / toggle / remove", "Recurring scheduled channel announcements (1m to 30d)"),
                ("/tag add / get / list / delete", "Custom FAQ tags with real-time autocomplete"),
                ("/sticky set / remove", "Bottom-pinned channel notices"),
                ("/autoresponder add / list / delete", "Keyword auto-replies (exact or substring match)"),
                ("/tempvc setup / /vc lock / unlock / limit / name", "Join-to-Create dynamic voice channels"),
                ("/snipe / /editsnipe", "Recover up to 10 recent deleted or edited messages per channel"),
                ("/remindme / /reminders / /afk / /embed", "Timers, reminder manager, AFK missed-ping inbox & embed builder"),
                ("/serverinfo / /userinfo / /avatar / /roll / /8ball", "Server/member diagnostics and fun utilities"),
                ("/botinfo / /ping / /vote / /botservers / /help / !help / !ping / !sync", "Live status, latency, voting links, owner server inspector & help"),
                ("/premium / /redeem / /license", "Free Tier overview, $1/mo Premium upgrade & license keys"),
            ]),
        ]

        cards_html = []
        for title, items in sections:
            rows = "".join(
                f'<div class="toggle-row cmd-item" data-search="{_esc(cmd.lower() + " " + desc.lower())}">'
                f'<code>{_esc(cmd)}</code><span class="muted" style="text-align:right;max-width:62%;">{_esc(desc)}</span></div>'
                for cmd, desc in items
            )
            cards_html.append(f'<div class="card" style="margin-bottom:18px;"><h3>{title}</h3>{rows}</div>')

        body = f"""
        <h2 style="margin-top:0;">📚 RookieBot Command Directory</h2>
        <p class="muted" style="margin-bottom:16px;">All <strong>91 slash commands</strong> and prefix commands (<strong>144</strong> total workflows).</p>
        <input id="cmdFilter" type="text" placeholder="Search commands (e.g. tempban, reactionrole, slots, counting)..." oninput="filterCmds(this.value)" />
        {"".join(cards_html)}
        <script>
        function filterCmds(q) {{
          q = q.toLowerCase().trim();
          document.querySelectorAll('.cmd-item').forEach(function(el) {{
            el.style.display = (!q || el.dataset.search.indexOf(q) !== -1) ? 'flex' : 'none';
          }});
        }}
        </script>
        """
        return _html_response("Commands", body, session=session, client_id=cfg["client_id"])

    async def home(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        session = await self._get_session(request, cfg)
        store_href = _esc(cfg["store_url"])
        price = _esc(cfg["price_label"])
        telemetry = await database.get_bot_telemetry()
        guild_str = f"{telemetry['guild_count']:,}" if telemetry and telemetry.get("guild_count") else "Live"
        user_str = f"{telemetry['user_count']:,}" if telemetry and telemetry.get("user_count") else "Active"
        cmd_str = f"{telemetry['command_count']}" if telemetry and telemetry.get("command_count") else "91"
        is_recent = bool(telemetry and (time.time() - float(telemetry.get("updated_at", 0)) < 900))
        status_pill = '<span class="pill pill-green">🟢 Bot Online 24/7</span>' if is_recent else '<span class="pill pill-muted">⚡ Ready</span>'
        dash_cta = (
            '<a class="btn btn-primary" href="/dashboard">⚙️ Open Web Dashboard</a>'
            if (session and session.get("user"))
            else '<a class="btn btn-primary" href="/login">⚙️ Open Web Dashboard</a>'
        )

        body = f"""
        <section class="hero">
          <div style="margin-bottom:12px;">{status_pill}</div>
          <h1>All-in-One Discord Moderation, Roles, Leveling & Automation</h1>
          <p>
            Configure AutoMod shields, Mod Logs, Welcome Cards, Support Tickets, Reaction/Dropdown Roles,
            Chat & Voice XP, Economy, Counting & Scheduled Announcements from Discord or your browser.
          </p>
          <div class="hero-actions">
            {dash_cta}
            <a class="btn btn-secondary" href="/invite" target="_blank" rel="noopener">➕ Invite RookieBot</a>
            <a class="btn btn-secondary" href="/support" target="_blank" rel="noopener">💬 Support Server</a>
            <a class="btn btn-gold" href="{store_href}" target="_blank" rel="noopener">⭐ Premium ({price})</a>
          </div>
        </section>

        <section class="grid">
          <div class="card"><h3>🌐 Servers Protected</h3><p style="font-size:1.5rem;font-weight:800;color:var(--text);">{guild_str}</p></div>
          <div class="card"><h3>👥 Members Reached</h3><p style="font-size:1.5rem;font-weight:800;color:var(--text);">{user_str}</p></div>
          <div class="card"><h3>⚡ Slash Commands</h3><p style="font-size:1.5rem;font-weight:800;color:var(--text);">{cmd_str}</p></div>
          <div class="card"><h3>💎 Early-Access Plan</h3><p style="font-size:1.5rem;font-weight:800;color:var(--gold);">{price}</p></div>
        </section>

        <section class="grid">
          <div class="card">
            <h3>🛡️ AutoMod & Security</h3>
            <p>5 protection shields (Anti-Invite, Word Blacklist, Anti-Spam, Mass-Mention, Anti-Raid), temporary bans, warning escalation & 1-click Verification Gate.</p>
          </div>
          <div class="card">
            <h3>📩 Tickets & Staff Apps</h3>
            <p>Private ticket channels with Claim buttons & <code>.txt</code> transcripts, plus customizable 5-question Staff Application modals.</p>
          </div>
          <div class="card">
            <h3>🎭 Every Role Style</h3>
            <p>Button panels (<code>/rolepanel</code>), Exclusive dropdowns (<code>/rolemenu</code>), Emoji Reactions (<code>/reactionrole</code>), <code>/temprole</code> & join Auto-Roles.</p>
          </div>
          <div class="card">
            <h3>📈 Chat + Voice XP & Economy</h3>
            <p>15–25 Chat XP & anti-AFK 10–20 Voice XP/min, milestone roles, wallets, slots, shop, giveaways, counting minigame & scheduled posts.</p>
          </div>
        </section>

        <section class="card">
          <h3>💎 Free Core + Early-Access Premium ({price})</h3>
          <p>
            All moderation, leveling, tickets, roles, counting, and scheduling features are <strong>Free</strong>.
            Upgrade any server for <strong>{price}</strong> via <code>/premium</code> or <code>/redeem</code> to unlock
            unlimited custom tags, unlimited sticky notices, and full live stats channels.
          </p>
        </section>
        """
        return _html_response("All-in-One Discord Suite", body, session=session, client_id=cfg["client_id"])

    async def public_leaderboard(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        gid = _parse_guild_id(request.match_info["guild_id"])
        if gid is None:
            return web.Response(text="Invalid server ID.", status=400)

        session, bot_guild, top_xp, top_eco, top_cnt, top_inv, counting_cfg = await asyncio.gather(
            self._get_session(request, cfg),
            self._discord_bot_get(f"/guilds/{gid:d}", cfg),
            database.get_top_leaderboard(gid, limit=10),
            database.get_top_balances(gid, limit=10),
            database.get_counting_leaderboard(gid, limit=10),
            database.get_invite_leaderboard(gid, limit=10),
            database.get_counting_settings(gid),
        )
        raw_name = bot_guild.get("name") if isinstance(bot_guild, dict) and bot_guild.get("name") else f"Server #{gid:d}"
        safe_guild_name = html.escape(str(raw_name), quote=True)
        all_uids = [
            item.get("user_id") or item.get("inviter_id")
            for group in (top_xp, top_eco, top_cnt, top_inv)
            for item in group
        ]
        profiles = await self._resolve_user_profiles(all_uids, cfg)
        search_q = str(request.query.get("q", "")).strip()[:64]
        q_lower = search_q.lower()

        def _matches_user(uid: Any) -> bool:
            if not q_lower:
                return True
            if q_lower in str(uid or "").lower():
                return True
            uid_int = _parse_guild_id(str(uid)) if uid is not None else None
            prof = profiles.get(uid_int) if uid_int is not None else None
            return bool(prof and q_lower in str(prof.get("username", "")).lower())

        def _rows(items: List[Dict[str, Any]], fmt_right, empty_msg: str) -> str:
            if not items:
                return f'<p class="muted">{empty_msg}</p>'
            out = []
            for idx, item in enumerate(items, start=1):
                uid = item.get("user_id") or item.get("inviter_id")
                if not _matches_user(uid):
                    continue
                medal = {1: "🥇", 2: "🥈", 3: "🥉"}.get(idx, f"#{idx}")
                user_chip = self._render_user_chip(medal, uid, profiles)
                out.append(f'<div class="toggle-row">{user_chip}<strong>{fmt_right(item)}</strong></div>')
            return "".join(out) or f'<p class="muted">No matching members for "{_esc(search_q)}".</p>'

        xp_html = _rows(top_xp, lambda r: f"Lv {r['level']} ({r['xp']:,} XP)", "No XP earned yet.")
        eco_html = _rows(top_eco, lambda r: f"🪙 {r['balance']:,}", "No economy balances yet.")
        cnt_html = _rows(top_cnt, lambda r: f"✅ {r['correct_counts']:,} counts", "No counting stats yet.")
        inv_html = _rows(top_inv, lambda r: f"📨 {r['total']} invites", "No invites tracked yet.")
        streak_badge = (
            f'<span class="pill pill-green">🔢 Streak: {int(counting_cfg["current_count"])} (Best: {int(counting_cfg["high_score"])})</span>'
            if counting_cfg
            else '<span class="pill pill-muted">Counting Not Configured</span>'
        )

        body = f"""
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin-bottom:20px;">
          <div>
            <a class="muted" href="/">← Back Home</a>
            <h2 style="margin:6px 0 0;">🏆 {safe_guild_name} — Public Leaderboards</h2>
          </div>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
            {streak_badge}
            <a class="btn btn-primary" href="/dashboard/{gid:d}">⚙️ Manage Server</a>
          </div>
        </div>
        <form method="get" action="/leaderboard/{gid:d}" style="display:flex;gap:8px;margin-bottom:18px;align-items:flex-start;">
          <input type="search" name="q" value="{_esc(search_q)}" placeholder="🔍 Search member name or Discord ID..." style="margin-bottom:0;" />
          <button type="submit" class="btn btn-secondary">Search</button>
        </form>
        <div class="grid">
          <div class="card"><h3>📈 Top 10 Leveling XP</h3>{xp_html}</div>
          <div class="card"><h3>🪙 Top 10 Richest Members</h3>{eco_html}</div>
          <div class="card"><h3>🔢 Top 10 Counting Champions</h3>{cnt_html}</div>
          <div class="card"><h3>📨 Top 10 Server Inviters</h3>{inv_html}</div>
        </div>
        """
        return _html_response(f"{raw_name} Leaderboards", body, session=session, client_id=cfg["client_id"])

    async def login(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        if await self._get_session(request, cfg):
            raise web.HTTPFound("/dashboard")
        if not cfg["client_secret"]:
            body = """
            <div class="alert alert-warn">
              <strong>OAuth2 Not Configured Yet:</strong> Set <code>DISCORD_CLIENT_SECRET</code> and
              <code>WEB_BASE_URL</code> in your <code>.env</code> file to enable browser Login with Discord.
            </div>
            <p><a class="btn btn-secondary" href="/">Back Home</a></p>
            """
            return _html_response("Setup Required", body, client_id=cfg["client_id"], status=503)

        state = secrets.token_urlsafe(24)
        params = urlencode(
            {
                "client_id": cfg["client_id"],
                "redirect_uri": cfg["redirect_uri"],
                "response_type": "code",
                "scope": "identify guilds",
                "state": state,
            }
        )
        resp = web.HTTPFound(f"https://discord.com/oauth2/authorize?{params}")
        resp.set_cookie(
            OAUTH_STATE_COOKIE,
            sign_payload({"state": state}, cfg["session_secret"]),
            httponly=True,
            samesite="Lax",
            secure=cfg["base_url"].startswith("https://"),
            max_age=600,
        )
        raise resp

    async def callback(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        code = request.query.get("code")
        state = request.query.get("state")
        state_cookie = verify_payload(request.cookies.get(OAUTH_STATE_COOKIE), cfg["session_secret"], max_age=600)

        if not code or not state or not state_cookie or not hmac.compare_digest(state, state_cookie.get("state", "")):
            return web.Response(text="Invalid OAuth2 state or code.", status=400)

        token_payload = {
            "client_id": cfg["client_id"],
            "client_secret": cfg["client_secret"],
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": cfg["redirect_uri"],
        }
        async with self.http.post(
            f"{DISCORD_API_BASE}/oauth2/token",
            data=token_payload,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        ) as token_resp:
            if token_resp.status != 200:
                return web.Response(text="Failed to exchange Discord OAuth2 code.", status=401)
            token_data = await token_resp.json()

        access_token = token_data.get("access_token", "")
        auth_headers = {"Authorization": f"Bearer {access_token}"}
        async with self.http.get(f"{DISCORD_API_BASE}/users/@me", headers=auth_headers) as u_resp:
            if u_resp.status != 200:
                return web.Response(text="Failed to load Discord user profile.", status=401)
            user_data = await u_resp.json()

        async with self.http.get(f"{DISCORD_API_BASE}/users/@me/guilds", headers=auth_headers) as g_resp:
            if g_resp.status != 200:
                return web.Response(text="Failed to load Discord guilds.", status=401)
            raw_guilds = await g_resp.json()

        manageable_guilds = [
            {
                "id": str(g["id"]),
                "name": g.get("name", "Unnamed Server"),
                "icon": g.get("icon"),
            }
            for g in raw_guilds
            if _has_manage_perms(g.get("permissions"))
        ][:60]

        session_data = {
            "user": {"id": str(user_data["id"]), "username": user_data.get("username", "User")},
            "guilds": manageable_guilds,
            "csrf": secrets.token_urlsafe(16),
        }
        sid = await database.create_web_session(session_data, ttl_seconds=SESSION_TTL_SECONDS)

        resp = web.HTTPFound("/dashboard")
        resp.del_cookie(OAUTH_STATE_COOKIE)
        resp.set_cookie(
            SESSION_COOKIE_NAME,
            sign_payload({"sid": sid}, cfg["session_secret"]),
            httponly=True,
            samesite="Lax",
            secure=cfg["base_url"].startswith("https://"),
            max_age=SESSION_TTL_SECONDS,
        )
        raise resp

    async def logout(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        payload = verify_payload(request.cookies.get(SESSION_COOKIE_NAME), cfg["session_secret"])
        if payload and isinstance(payload.get("sid"), str):
            await database.delete_web_session(payload["sid"])
        resp = web.HTTPFound("/")
        resp.del_cookie(SESSION_COOKIE_NAME)
        raise resp

    def _is_web_owner(self, session: Optional[Dict[str, Any]], cfg: Dict[str, str]) -> bool:
        owner_id = cfg.get("owner_id", "")
        if not owner_id or not session:
            return False
        return str(session.get("user", {}).get("id", "")) == owner_id

    async def dashboard_home(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        session = await self._get_session(request, cfg)
        if not session:
            raise web.HTTPFound("/login")

        guilds: List[Dict[str, Any]] = session.get("guilds", [])
        db_guilds = await database.get_bot_guilds()
        installed_map = {int(r["guild_id"]): r for r in db_guilds}
        is_owner = self._is_web_owner(session, cfg)

        active_cards = []
        inactive_cards = []
        for g in guilds:
            gid_num = _parse_guild_id(str(g.get("id", "")))
            if gid_num is None:
                continue
            gname = _esc(g.get("name", "Server"))
            icon_hash = g.get("icon")
            if icon_hash:
                icon_html = f'<div class="guild-icon"><img src="https://cdn.discordapp.com/icons/{gid_num:d}/{_esc(icon_hash)}.png?size=128" alt="" /></div>'
            else:
                initials = _esc("".join(w[0].upper() for w in str(g.get("name", "")).split()[:2]) or "RB")
                icon_html = f'<div class="guild-icon">{initials}</div>'

            db_row = installed_map.get(gid_num)
            is_installed = bool(db_row)
            if not installed_map:
                is_installed = bool(await self._discord_bot_get(f"/guilds/{gid_num:d}", cfg))

            if is_installed:
                action = f'<a class="btn btn-primary" href="/dashboard/{gid_num:d}">⚙️ Manage Server</a>'
                badge = '<span class="pill pill-green">✅ Bot Installed</span>'
                member_info = f' &bull; 👥 {int(db_row["member_count"]):,} members' if db_row and db_row.get("member_count") else ""
            else:
                inv = _esc(_invite_url(cfg["client_id"], guild_id=str(gid_num)))
                action = f'<a class="btn btn-secondary" href="{inv}" target="_blank" rel="noopener">➕ Add RookieBot</a>'
                badge = '<span class="pill pill-muted">Not Installed</span>'
                member_info = ""

            card_html = f"""
                <div class="card">
                  <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:10px;">
                    <div class="guild-head">{icon_html}<h3>{gname}</h3></div>
                    {badge}
                  </div>
                  <p class="muted" style="margin-bottom:14px;">ID: <code>{gid_num:d}</code>{member_info}</p>
                  {action}
                </div>
                """
            if is_installed:
                active_cards.append(card_html)
            else:
                inactive_cards.append(card_html)

        all_cards = active_cards + inactive_cards
        grid_html = "\n".join(all_cards) if all_cards else '<div class="card"><p>No servers found where you have Manage Server permission.</p></div>'
        owner_btn = f'<a class="btn btn-gold" href="/admin/servers">🖥️ All Installed Servers ({len(db_guilds)})</a>' if is_owner else ""
        body = f"""
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin-bottom:18px;">
          <div>
            <h2 style="margin:0;">Select a Server to Configure</h2>
            <p class="muted" style="margin:4px 0 0;">
              <span class="pill pill-green">Installed: {len(active_cards)}</span>
              <span class="pill pill-muted">Not Installed: {len(inactive_cards)}</span>
            </p>
          </div>
          {owner_btn}
        </div>
        <div class="grid">{grid_html}</div>
        """
        return _html_response("Dashboard", body, session=session, client_id=cfg["client_id"])

    async def admin_servers(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        session = await self._get_session(request, cfg)
        if not session:
            raise web.HTTPFound("/login")
        if not self._is_web_owner(session, cfg):
            return web.Response(text="Forbidden: Bot Owner access required.", status=403)

        raw_q = request.query.get("q", "").strip()[:100]
        safe_q = html.escape(raw_q, quote=True)
        servers = await database.get_bot_guilds(search=raw_q or None)

        check_banner = ""
        check_gid = _parse_guild_id(raw_q)
        if check_gid is not None:
            exact = await database.get_bot_guild(check_gid)
            if exact:
                check_banner = f'<div class="alert">✅ <strong>Installed:</strong> RookieBot is active in <strong>{html.escape(str(exact["name"]), quote=True)}</strong> (ID <code>{check_gid:d}</code>, {int(exact.get("member_count") or 0):,} members).</div>'
            else:
                check_banner = f'<div class="alert alert-warn">❌ <strong>Not Installed:</strong> RookieBot is not in server ID <code>{check_gid:d}</code>.</div>'

        rows = []
        total_members = 0
        for s in servers:
            gid = int(s["guild_id"])
            sname = html.escape(str(s.get("name") or f"Server #{gid:d}"), quote=True)
            mcount = int(s.get("member_count") or 0)
            total_members += mcount
            prem = '<span class="pill pill-gold">⭐ Premium</span>' if s.get("is_premium") else '<span class="pill pill-muted">Free</span>'
            icon_hash = s.get("icon_hash")
            if icon_hash:
                icon_html = f'<div class="guild-icon"><img src="https://cdn.discordapp.com/icons/{gid:d}/{_esc(icon_hash)}.png?size=128" alt="" /></div>'
            else:
                initials = html.escape("".join(w[0].upper() for w in str(s.get("name") or "").split()[:2]) or "RB", quote=True)
                icon_html = f'<div class="guild-icon">{initials}</div>'
            rows.append(
                f"""
                <div class="card">
                  <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:10px;">
                    <div class="guild-head">{icon_html}<h3>{sname}</h3></div>
                    {prem}
                  </div>
                  <p class="muted" style="margin-bottom:12px;">
                    ID: <code>{gid:d}</code> &bull; 👥 <strong>{mcount:,}</strong> members &bull; Owner: <code>{int(s.get("owner_id") or 0)}</code>
                  </p>
                  <div style="display:flex;gap:8px;flex-wrap:wrap;">
                    <a class="btn btn-secondary" href="/leaderboard/{gid:d}">🏆 Leaderboard</a>
                    <a class="btn btn-primary" href="/dashboard/{gid:d}">⚙️ Dashboard</a>
                  </div>
                </div>
                """
            )

        grid_html = "\n".join(rows) if rows else '<div class="card"><p class="muted">No matching installed servers found.</p></div>'
        body = f"""
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin-bottom:18px;">
          <div>
            <a class="muted" href="/dashboard">← Back to My Servers</a>
            <h2 style="margin:6px 0 0;">🖥️ Bot Installed Servers Inspector</h2>
          </div>
          <div>
            <span class="pill pill-green">{len(servers)} Matching Server(s)</span>
            <span class="pill pill-muted">{total_members:,} Members</span>
          </div>
        </div>
        {check_banner}
        <form method="get" action="/admin/servers" style="display:flex;gap:10px;margin-bottom:20px;align-items:flex-start;">
          <input type="text" name="q" value="{safe_q}" placeholder="Check Server ID (e.g. 123456789) or search server name..." maxlength="100" style="margin-bottom:0;" />
          <button type="submit" class="btn btn-primary">🔍 Check / Search</button>
          <a class="btn btn-secondary" href="/admin/servers">Reset</a>
        </form>
        <div class="grid">{grid_html}</div>
        """
        return _html_response("Installed Servers", body, session=session, client_id=cfg["client_id"])

    def _find_authorized_guild(self, session: Dict[str, Any], guild_id_str: str) -> Optional[Dict[str, Any]]:
        for g in session.get("guilds", []):
            if str(g.get("id")) == guild_id_str:
                return g
        return None

    async def dashboard_guild_get(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        session = await self._get_session(request, cfg)
        if not session:
            raise web.HTTPFound("/login")

        gid = _parse_guild_id(request.match_info["guild_id"])
        if gid is None:
            return web.Response(text="Invalid server ID.", status=400)
        guild_meta = self._find_authorized_guild(session, str(gid))
        if not guild_meta:
            return web.Response(text="Forbidden: you do not manage this server.", status=403)

        (
            gs,
            counting,
            starboard,
            autoresponders,
            bad_words,
            schedules,
            reaction_roles,
            autoroles,
            level_roles,
            ignored_channels,
            recent_cases,
            top_xp,
            top_eco,
            channels_raw,
            roles_raw,
        ) = await asyncio.gather(
            database.get_guild_settings(gid),
            database.get_counting_settings(gid),
            database.get_starboard_settings(gid),
            database.get_autoresponders(gid),
            database.get_bad_words(gid),
            database.get_guild_scheduled_messages(gid),
            database.get_reaction_roles_by_guild(gid),
            database.get_autoroles(gid),
            database.get_level_roles(gid),
            database.get_ignored_channels(gid),
            database.get_guild_infractions(gid, limit=10),
            database.get_top_leaderboard(gid, limit=5),
            database.get_top_balances(gid, limit=5),
            self._discord_bot_get(f"/guilds/{gid:d}/channels", cfg),
            self._discord_bot_get(f"/guilds/{gid:d}/roles", cfg),
        )
        channels_raw = channels_raw or []
        roles_raw = roles_raw or []
        profiles = await self._resolve_user_profiles(
            [r.get("user_id") for r in top_xp]
            + [r.get("user_id") for r in top_eco]
            + [c.get("user_id") for c in recent_cases]
            + [c.get("moderator_id") for c in recent_cases],
            cfg,
        )

        text_channels = sorted(
            [c for c in channels_raw if c.get("type") in (0, 5)],
            key=lambda c: c.get("position", 0),
        )
        category_channels = sorted(
            [c for c in channels_raw if c.get("type") == 4],
            key=lambda c: c.get("position", 0),
        )
        channel_name_map = {str(c["id"]): str(c.get("name", c["id"])) for c in text_channels if c.get("id")}
        assignable_roles = sorted(
            [r for r in roles_raw if str(r.get("id")) != str(gid) and not r.get("managed")],
            key=lambda r: int(r.get("position", 0)),
            reverse=True,
        )
        role_name_map = {str(r["id"]): str(r.get("name", r["id"])) for r in roles_raw if r.get("id")}

        def _channel_options(selected_id: Optional[int], auto_slug: Optional[str] = None) -> str:
            opts = ['<option value="">-- Not Set --</option>']
            if auto_slug and auto_slug in _AUTO_CHANNEL_PRESETS:
                opts.append(f'<option value="__create__:{_esc(auto_slug)}">✨ Auto-Create #{_esc(auto_slug)}</option>')
            found = False
            for ch in text_channels:
                cid = str(ch["id"])
                sel = " selected" if selected_id and str(selected_id) == cid else ""
                if sel:
                    found = True
                opts.append(f'<option value="{_esc(cid)}"{sel}>#{_esc(ch.get("name", cid))}</option>')
            if selected_id and not found:
                opts.append(f'<option value="{int(selected_id)}" selected>Channel #{int(selected_id)}</option>')
            return "\n".join(opts)

        tz_options = "".join(
            f'<option value="{_esc(tz_id)}">{_esc(tz_label)}</option>'
            for tz_id, tz_label, _ in TIMEZONE_PRESETS
        )

        def _role_options(selected_id: Optional[int]) -> str:
            opts = ['<option value="">-- Not Set --</option>']
            found = False
            for role in assignable_roles:
                rid = str(role["id"])
                sel = " selected" if selected_id and str(selected_id) == rid else ""
                if sel:
                    found = True
                opts.append(f'<option value="{_esc(rid)}"{sel}>@{_esc(role.get("name", rid))}</option>')
            if selected_id and not found:
                opts.append(f'<option value="{int(selected_id)}" selected>Role #{int(selected_id)}</option>')
            return "\n".join(opts)

        def _category_options(selected_id: Optional[int]) -> str:
            opts = ['<option value="">-- Not Set --</option>']
            found = False
            for cat in category_channels:
                cid = str(cat["id"])
                sel = " selected" if selected_id and str(selected_id) == cid else ""
                if sel:
                    found = True
                opts.append(f'<option value="{_esc(cid)}"{sel}>📁 {_esc(cat.get("name", cid))}</option>')
            if selected_id and not found:
                opts.append(f'<option value="{int(selected_id)}" selected>Category #{int(selected_id)}</option>')
            return "\n".join(opts)

        saved_banner = '<div class="alert">✅ Settings saved to RookieBot SQLite database! Changes take effect immediately.</div>' if request.query.get("saved") == "1" else ""
        err_key = request.query.get("err", "")
        err_text = _DASHBOARD_ERRORS.get(err_key, "")
        err_banner = f'<div class="alert alert-warn">⚠️ {html.escape(err_text, quote=True)}</div>' if err_text else ""
        prem_pill = '<span class="pill pill-gold">⭐ Premium Active</span>' if gs.get("is_premium") else '<span class="pill pill-muted">🆓 Free Tier</span>'

        def _chk(key: str) -> str:
            return " checked" if gs.get(key, 1) else ""

        csrf = _esc(session.get("csrf", ""))
        words_html = "".join(
            f'<form method="post" action="/dashboard/{gid:d}/words" style="display:inline;">'
            f'<input type="hidden" name="csrf" value="{csrf}" />'
            f'<input type="hidden" name="action" value="remove" />'
            f'<input type="hidden" name="word" value="{_esc(w)}" />'
            f'<span class="chip">{_esc(w)} <button type="submit" title="Remove">×</button></span></form>'
            for w in bad_words
        ) or '<span class="muted">No blacklisted words added yet.</span>'

        sched_rows = "".join(
            f'<div class="toggle-row" style="gap:10px;flex-wrap:wrap;">'
            f'<div><strong>#{int(s["id"])} {_esc(s["title"][:40])}</strong> '
            f'<span class="muted">({_esc(format_schedule_cadence(s))} • {"🟢 Active" if s["is_enabled"] else "⏸️ Paused"})</span><br />'
            f'<span class="muted">{_esc(s["message"][:90])}</span></div>'
            f'<div style="display:flex;gap:8px;">'
            f'<form method="post" action="/dashboard/{gid:d}/schedules">'
            f'<input type="hidden" name="csrf" value="{csrf}" />'
            f'<input type="hidden" name="action" value="toggle" />'
            f'<input type="hidden" name="schedule_id" value="{int(s["id"])}" />'
            f'<input type="hidden" name="enabled" value="{"0" if s["is_enabled"] else "1"}" />'
            f'<button type="submit" class="btn btn-secondary">{"Pause" if s["is_enabled"] else "Resume"}</button></form>'
            f'<form method="post" action="/dashboard/{gid:d}/schedules">'
            f'<input type="hidden" name="csrf" value="{csrf}" />'
            f'<input type="hidden" name="action" value="delete" />'
            f'<input type="hidden" name="schedule_id" value="{int(s["id"])}" />'
            f'<button type="submit" class="btn btn-danger">Delete</button></form></div></div>'
            for s in schedules
        ) or '<p class="muted">No recurring announcements scheduled yet.</p>'

        xp_rows = "".join(
            f'<div class="toggle-row">{self._render_user_chip(f"#{i + 1}", r["user_id"], profiles)}<strong>Lv {int(r["level"])} ({int(r["xp"])} XP)</strong></div>'
            for i, r in enumerate(top_xp)
        ) or '<p class="muted">No XP recorded yet.</p>'

        eco_rows = "".join(
            f'<div class="toggle-row">{self._render_user_chip(f"#{i + 1}", r["user_id"], profiles)}<strong>🪙 {int(r["balance"])}</strong></div>'
            for i, r in enumerate(top_eco)
        ) or '<p class="muted">No economy balances recorded yet.</p>'

        level_role_rows = "".join(
            f'<div class="toggle-row" style="gap:10px;flex-wrap:wrap;">'
            f'<div><strong>Level {int(lr["level"])}</strong> &rarr; '
            f'<span class="pill pill-muted">@{_esc(role_name_map.get(str(lr["role_id"]), f"Role #{int(lr['role_id'])}"))}</span></div>'
            f'<form method="post" action="/dashboard/{gid:d}/levelroles">'
            f'<input type="hidden" name="csrf" value="{csrf}" />'
            f'<input type="hidden" name="action" value="remove" />'
            f'<input type="hidden" name="level" value="{int(lr["level"])}" />'
            f'<button type="submit" class="btn btn-danger">Remove</button></form></div>'
            for lr in level_roles
        ) or '<p class="muted">No level milestone role rewards configured yet.</p>'

        ignored_rows = "".join(
            f'<div class="toggle-row" style="gap:10px;flex-wrap:wrap;">'
            f'<div><code>#{_esc(channel_name_map.get(str(ic["channel_id"]), str(ic["channel_id"])))}</code> '
            f'<span class="pill pill-muted">{"🛡️ AutoMod Ignored" if ic["scope"] == "automod" else "⭐ No-XP"}</span></div>'
            f'<form method="post" action="/dashboard/{gid:d}/ignored-channels">'
            f'<input type="hidden" name="csrf" value="{csrf}" />'
            f'<input type="hidden" name="action" value="remove" />'
            f'<input type="hidden" name="channel_id" value="{int(ic["channel_id"])}" />'
            f'<input type="hidden" name="scope" value="{_esc(ic["scope"])}" />'
            f'<button type="submit" class="btn btn-danger">Restore</button></form></div>'
            for ic in ignored_channels
        ) or '<p class="muted">No ignored channels configured yet.</p>'

        mod_case_rows = "".join(
            f'<div class="toggle-row" style="gap:10px;flex-wrap:wrap;">'
            f'<div><strong>#{int(c["id"])} [{_esc(str(c.get("action_type", "warn")).upper())}]</strong> '
            f'{self._render_user_chip("", c.get("user_id"), profiles)}<br />'
            f'<span class="muted">Reason: {_esc(str(c.get("reason") or "No reason provided")[:110])}</span></div>'
            f'<span class="muted">Mod: <code>{_esc(c.get("moderator_id"))}</code></span></div>'
            for c in recent_cases
        ) or '<p class="muted">No moderation cases recorded yet.</p>'

        ar_rows = "".join(
            f'<div class="toggle-row" style="gap:10px;flex-wrap:wrap;">'
            f'<div><code>{_esc(ar["trigger_phrase"])}</code> '
            f'<span class="muted">({"Exact" if ar.get("is_exact") else "Contains"})</span><br />'
            f'<span class="muted">{_esc(ar["response_text"][:90])}</span></div>'
            f'<form method="post" action="/dashboard/{gid:d}/autoresponders">'
            f'<input type="hidden" name="csrf" value="{csrf}" />'
            f'<input type="hidden" name="action" value="delete" />'
            f'<input type="hidden" name="responder_id" value="{int(ar["id"])}" />'
            f'<button type="submit" class="btn btn-danger">Delete</button></form></div>'
            for ar in autoresponders
        ) or '<p class="muted">No auto-responders added yet.</p>'

        rr_rows = "".join(
            f'<div class="toggle-row" style="gap:10px;flex-wrap:wrap;">'
            f'<div><strong>{_esc(rr["emoji"])}</strong> &rarr; '
            f'<span class="pill pill-muted">@{_esc(role_name_map.get(str(rr["role_id"]), f"Role #{int(rr['role_id'])}"))}</span><br />'
            f'<span class="muted">Msg #{int(rr["message_id"])} in #{_esc(channel_name_map.get(str(rr["channel_id"]), str(rr["channel_id"])))}</span></div>'
            f'<form method="post" action="/dashboard/{gid:d}/reactionroles">'
            f'<input type="hidden" name="csrf" value="{csrf}" />'
            f'<input type="hidden" name="message_id" value="{int(rr["message_id"])}" />'
            f'<input type="hidden" name="emoji" value="{_esc(rr["emoji"])}" />'
            f'<button type="submit" class="btn btn-danger">Remove</button></form></div>'
            for rr in reaction_roles
        ) or '<p class="muted">No reaction role bindings configured yet. Use /reactionrole add in Discord.</p>'

        safe_gname = html.escape(str(guild_meta.get("name", "Server")), quote=True)
        body = f"""
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin-bottom:20px;">
          <div>
            <a class="muted" href="/dashboard">← All Servers</a>
            <h2 style="margin:6px 0 0;">⚙️ {safe_gname}</h2>
          </div>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
            <a class="btn btn-secondary" href="/leaderboard/{gid:d}">🏆 Public Leaderboard</a>
            <a class="btn btn-secondary" href="/dashboard/{gid:d}/export.json">⬇️ Export Config JSON</a>
            {prem_pill}
          </div>
        </div>
        {saved_banner}{err_banner}

        <div class="grid">
          <div class="card"><h3>🔢 Counting Streak</h3><p>{int(counting['current_count']) if counting else 'Disabled'} (High: {int(counting['high_score']) if counting else 0})</p></div>
          <div class="card"><h3>🤬 Blacklisted Words</h3><p>{len(bad_words)} custom filter words</p></div>
          <div class="card"><h3>🎭 Reaction Roles</h3><p>{len(reaction_roles)} emoji role bindings</p></div>
          <div class="card"><h3>🗓️ Schedules</h3><p>{len(schedules)} recurring announcements</p></div>
        </div>

        <form method="post" action="/dashboard/{gid:d}" class="card" style="margin-bottom:20px;">
          <input type="hidden" name="csrf" value="{csrf}" />
          <h3>🛡️ AutoMod Protection Shields</h3>
          <div class="toggle-row"><span>🔗 Anti-Invite Links</span><input type="checkbox" name="anti_invite" value="1"{_chk('anti_invite')} /></div>
          <div class="toggle-row"><span>⚡ Anti-Spam / Flood</span><input type="checkbox" name="anti_spam" value="1"{_chk('anti_spam')} /></div>
          <div class="toggle-row"><span>📢 Anti-Mass Mention</span><input type="checkbox" name="anti_mass_mention" value="1"{_chk('anti_mass_mention')} /></div>
          <div class="toggle-row"><span>🤬 Word Blacklist Filter</span><input type="checkbox" name="anti_word_filter" value="1"{_chk('anti_word_filter')} /></div>
          <div class="toggle-row"><span>🚨 Auto Anti-Raid Guard</span><input type="checkbox" name="anti_raid" value="1"{_chk('anti_raid')} /></div>

          <h3 style="margin-top:24px;">📺 Channel Routing & Greetings</h3>
          <input id="channelSearch" type="text" placeholder="🔍 Filter channels across all dropdowns (e.g. mod, welcome, general)..." oninput="filterChannelSelects(this.value)" />

          <label for="mod_log_channel_id">Audit & Mod Logs Channel</label>
          <select id="mod_log_channel_id" name="mod_log_channel_id" data-channel-select="1">{_channel_options(gs.get('mod_log_channel_id'), auto_slug='mod-logs')}</select>

          <label for="welcome_channel_id">Welcome Messages Channel</label>
          <select id="welcome_channel_id" name="welcome_channel_id" data-channel-select="1">{_channel_options(gs.get('welcome_channel_id'), auto_slug='welcome')}</select>

          <label for="leave_channel_id">Leave Notices Channel</label>
          <select id="leave_channel_id" name="leave_channel_id" data-channel-select="1">{_channel_options(gs.get('leave_channel_id'), auto_slug='goodbye')}</select>

          <label for="suggestion_channel_id">Suggestions Channel</label>
          <select id="suggestion_channel_id" name="suggestion_channel_id" data-channel-select="1">{_channel_options(gs.get('suggestion_channel_id'), auto_slug='suggestions')}</select>

          <label for="ticket_transcript_channel_id">Ticket Transcripts Archive Channel</label>
          <select id="ticket_transcript_channel_id" name="ticket_transcript_channel_id" data-channel-select="1">{_channel_options(gs.get('ticket_transcript_channel_id'), auto_slug='ticket-transcripts')}</select>

          <label for="ticket_category_id">Support Tickets Category</label>
          <select id="ticket_category_id" name="ticket_category_id">{_category_options(gs.get('ticket_category_id'))}</select>

          <label for="ticket_support_role_id">Ticket Support Staff Role</label>
          <select id="ticket_support_role_id" name="ticket_support_role_id">{_role_options(gs.get('ticket_support_role_id'))}</select>

          <label for="welcome_message">Custom Welcome Message (Variables: {{user}}, {{username}}, {{server}}, {{count}})</label>
          <input id="welcome_message" type="text" name="welcome_message" value="{_esc(gs.get('welcome_message') or '')}" placeholder="Welcome {{user}} to {{server}}!" maxlength="500" />

          <label for="leave_message">Custom Leave Message</label>
          <input id="leave_message" type="text" name="leave_message" value="{_esc(gs.get('leave_message') or '')}" placeholder="{{username}} has left {{server}}." maxlength="500" />

          <button type="submit" class="btn btn-primary">💾 Save Server Settings</button>
        </form>

        <div class="grid">
          <div class="card">
            <h3>🤬 Custom Word Blacklist</h3>
            <form method="post" action="/dashboard/{gid:d}/words" style="display:flex;gap:8px;align-items:flex-start;">
              <input type="hidden" name="csrf" value="{csrf}" />
              <input type="hidden" name="action" value="add" />
              <input type="text" name="word" placeholder="Add blocked word or phrase..." maxlength="60" required style="margin-bottom:0;" />
              <button type="submit" class="btn btn-primary">Add</button>
            </form>
            <div style="margin-top:12px;">{words_html}</div>
          </div>

          <div class="card">
            <h3>🔢 Counting Minigame Setup</h3>
            <form method="post" action="/dashboard/{gid:d}/counting">
              <input type="hidden" name="csrf" value="{csrf}" />
              <input type="hidden" name="action" value="set" />
              <label for="counting_channel_id">Counting Channel</label>
              <select id="counting_channel_id" name="channel_id" data-channel-select="1">{_channel_options(counting.get('channel_id') if counting else None, auto_slug='counting')}</select>
              <div class="toggle-row"><span>🧮 Allow Safe Math (e.g. 40+2)</span><input type="checkbox" name="allow_math" value="1"{' checked' if (not counting or counting.get('allow_math', 1)) else ''} /></div>
              <div style="display:flex;gap:8px;flex-wrap:wrap;">
                <button type="submit" class="btn btn-primary">Save Counting</button>
              </div>
            </form>
            {f'<form method="post" action="/dashboard/{gid:d}/counting" style="margin-top:10px;"><input type="hidden" name="csrf" value="{csrf}" /><input type="hidden" name="action" value="disable" /><button type="submit" class="btn btn-danger">Disable Counting</button></form>' if counting else ''}
          </div>
        </div>

        <div class="card" style="margin-bottom:20px;">
          <h3>🗓️ Recurring Scheduled Announcements</h3>
          {sched_rows}
          <form method="post" action="/dashboard/{gid:d}/schedules" style="margin-top:16px;padding-top:16px;border-top:1px solid var(--border);">
            <input type="hidden" name="csrf" value="{csrf}" />
            <input type="hidden" name="action" value="add" />
            <label for="sched_channel_id">Target Channel</label>
            <select id="sched_channel_id" name="channel_id" data-channel-select="1" required>{_channel_options(None, auto_slug='announcements')}</select>
            <label for="sched_interval">Repeat Interval (1m to 30d — e.g. 30m, 6h, 1d)</label>
            <input id="sched_interval" type="text" name="interval" placeholder="1d (leave blank if setting exact Daily Time below)" maxlength="12" />
            <div class="grid" style="margin-bottom:0;">
              <div>
                <label for="sched_daily_time">OR Exact Daily Time (HH:MM)</label>
                <input id="sched_daily_time" type="text" name="daily_time" placeholder="09:00 or 21:30" maxlength="12" />
              </div>
              <div>
                <label for="sched_timezone">Timezone (for Daily Time)</label>
                <select id="sched_timezone" name="timezone">{tz_options}</select>
              </div>
            </div>
            <label for="sched_title">Embed Title</label>
            <input id="sched_title" type="text" name="title" placeholder="📢 Scheduled Announcement" maxlength="180" />
            <label for="sched_message">Announcement Message</label>
            <textarea id="sched_message" name="message" rows="3" placeholder="Reminder: read #rules and invite your friends!" required maxlength="1800"></textarea>
            <button type="submit" class="btn btn-primary">➕ Add Schedule</button>
          </form>
        </div>

        <div class="grid">
          <div class="card">
            <h3>⭐ Starboard Showcase</h3>
            <form method="post" action="/dashboard/{gid:d}/starboard">
              <input type="hidden" name="csrf" value="{csrf}" />
              <input type="hidden" name="action" value="set" />
              <label for="starboard_channel_id">Starboard Channel</label>
              <select id="starboard_channel_id" name="channel_id" data-channel-select="1">{_channel_options(starboard.get('channel_id') if starboard else None, auto_slug='starboard')}</select>
              <label for="starboard_threshold">Required ⭐ Stars (1–25)</label>
              <input id="starboard_threshold" type="number" name="threshold" min="1" max="25" value="{int(starboard.get('threshold', 3)) if starboard else 3}" required />
              <button type="submit" class="btn btn-primary">Save Starboard</button>
            </form>
            {f'<form method="post" action="/dashboard/{gid:d}/starboard" style="margin-top:10px;"><input type="hidden" name="csrf" value="{csrf}" /><input type="hidden" name="action" value="disable" /><button type="submit" class="btn btn-danger">Disable Starboard</button></form>' if (starboard and starboard.get('is_enabled', 1)) else ''}
          </div>

          <div class="card">
            <h3>🤖 Keyword Auto-Responders</h3>
            {ar_rows}
            <form method="post" action="/dashboard/{gid:d}/autoresponders" style="margin-top:12px;padding-top:12px;border-top:1px solid var(--border);">
              <input type="hidden" name="csrf" value="{csrf}" />
              <input type="hidden" name="action" value="add" />
              <label for="ar_trigger">Trigger Phrase</label>
              <input id="ar_trigger" type="text" name="trigger" placeholder="e.g. ip or discord link" maxlength="80" required />
              <label for="ar_response">Auto-Reply Text</label>
              <input id="ar_response" type="text" name="response" placeholder="Reply sent when triggered..." maxlength="500" required />
              <div class="toggle-row"><span>🎯 Exact Message Match Only</span><input type="checkbox" name="is_exact" value="1" /></div>
              <button type="submit" class="btn btn-primary">➕ Add Auto-Responder</button>
            </form>
          </div>
        </div>

        <div class="grid">
          <div class="card">
            <h3>🎭 Join Auto-Roles</h3>
            <form method="post" action="/dashboard/{gid:d}/autoroles">
              <input type="hidden" name="csrf" value="{csrf}" />
              <input type="hidden" name="action" value="set" />
              <label for="autorole_member_id">Member Join Role</label>
              <select id="autorole_member_id" name="member_role_id">{_role_options(autoroles.get('member_role_id') if autoroles else None)}</select>
              <label for="autorole_bot_id">Bot Join Role (Optional)</label>
              <select id="autorole_bot_id" name="bot_role_id">{_role_options(autoroles.get('bot_role_id') if autoroles else None)}</select>
              <button type="submit" class="btn btn-primary">Save Auto-Roles</button>
            </form>
            {f'<form method="post" action="/dashboard/{gid:d}/autoroles" style="margin-top:10px;"><input type="hidden" name="csrf" value="{csrf}" /><input type="hidden" name="action" value="disable" /><button type="submit" class="btn btn-danger">Clear Auto-Roles</button></form>' if (autoroles and (autoroles.get('member_role_id') or autoroles.get('bot_role_id'))) else ''}
          </div>

          <div class="card">
            <h3>🏅 Level Role Rewards</h3>
            {level_role_rows}
            <form method="post" action="/dashboard/{gid:d}/levelroles" style="margin-top:12px;padding-top:12px;border-top:1px solid var(--border);">
              <input type="hidden" name="csrf" value="{csrf}" />
              <input type="hidden" name="action" value="add" />
              <label for="lr_level">Target Level (1–200)</label>
              <input id="lr_level" type="number" name="level" min="1" max="200" placeholder="10" required />
              <label for="lr_role_id">Reward Role</label>
              <select id="lr_role_id" name="role_id" required>{_role_options(None)}</select>
              <button type="submit" class="btn btn-primary">➕ Save Level Reward</button>
            </form>
          </div>
        </div>

        <div class="grid">
          <div class="card">
            <h3>➕ Quick Create Discord Channel</h3>
            <p class="muted" style="margin-top:0;">Need a channel that doesn't exist yet? Create it directly from here (or choose <strong>✨ Auto-Create</strong> in any dropdown above).</p>
            <form method="post" action="/dashboard/{gid:d}/channels">
              <input type="hidden" name="csrf" value="{csrf}" />
              <label for="new_channel_name">Channel Name</label>
              <input id="new_channel_name" type="text" name="channel_name" placeholder="e.g. announcements or mod-logs" maxlength="90" required />
              <div class="toggle-row"><span>🔒 Private Staff-Only Channel</span><input type="checkbox" name="staff_only" value="1" /></div>
              <button type="submit" class="btn btn-primary">✨ Create Channel</button>
            </form>
          </div>

          <div class="card">
            <h3>⏱️ Timed Channel Lock & Slowmode</h3>
            <form method="post" action="/dashboard/{gid:d}/channel-timer">
              <input type="hidden" name="csrf" value="{csrf}" />
              <label for="timer_channel_id">Target Channel</label>
              <select id="timer_channel_id" name="channel_id" data-channel-select="1" required>{_channel_options(None)}</select>
              <label for="timer_action">Action</label>
              <select id="timer_action" name="action">
                <option value="lock">🔒 Lock Channel (optional auto-unlock timer)</option>
                <option value="unlock">🔓 Unlock Channel Now</option>
                <option value="slowmode">⏱️ Set Slowmode (optional auto-reset timer)</option>
              </select>
              <label for="timer_duration">Auto-Expire Duration (optional, e.g. 15m, 2h, 1d)</label>
              <input id="timer_duration" type="text" name="duration" placeholder="15m (leave blank for permanent)" maxlength="12" />
              <label for="timer_slowmode_sec">Slowmode Seconds (0–21600, if Slowmode)</label>
              <input id="timer_slowmode_sec" type="number" name="slowmode_seconds" min="0" max="21600" value="10" />
              <button type="submit" class="btn btn-primary">⚡ Apply Channel Control</button>
            </form>
          </div>
        </div>

        <div class="grid">
          <div class="card">
            <h3>🚫 AutoMod &amp; No-XP Ignored Channels</h3>
            {ignored_rows}
            <form method="post" action="/dashboard/{gid:d}/ignored-channels" style="margin-top:12px;padding-top:12px;border-top:1px solid var(--border);">
              <input type="hidden" name="csrf" value="{csrf}" />
              <input type="hidden" name="action" value="add" />
              <label for="ign_channel_id">Channel</label>
              <select id="ign_channel_id" name="channel_id" data-channel-select="1" required>{_channel_options(None)}</select>
              <label for="ign_scope">Exception Type</label>
              <select id="ign_scope" name="scope">
                <option value="automod">🛡️ Ignore AutoMod Checks</option>
                <option value="xp">⭐ Disable Chat XP (No-XP)</option>
              </select>
              <button type="submit" class="btn btn-primary">➕ Add Exception</button>
            </form>
          </div>

          <div class="card">
            <h3>📣 Send Announcement Embed</h3>
            <form method="post" action="/dashboard/{gid:d}/announce">
              <input type="hidden" name="csrf" value="{csrf}" />
              <label for="ann_channel_id">Target Channel</label>
              <select id="ann_channel_id" name="channel_id" data-channel-select="1" required>{_channel_options(None, auto_slug='announcements')}</select>
              <label for="ann_title">Embed Title</label>
              <input id="ann_title" type="text" name="title" placeholder="📢 Server Announcement" maxlength="200" required />
              <label for="ann_message">Announcement Body</label>
              <textarea id="ann_message" name="message" rows="3" placeholder="Share an update, event, or rule reminder..." maxlength="2000" required></textarea>
              <label for="ann_color">Accent Color (Hex)</label>
              <input id="ann_color" type="text" name="color" value="#5865F2" maxlength="10" />
              <button type="submit" class="btn btn-primary">🚀 Publish Embed</button>
            </form>
          </div>
        </div>

        <div class="card" style="margin-bottom:20px;">
          <h3>⚖️ Recent Moderation Cases (Last 10)</h3>
          {mod_case_rows}
        </div>

        <div class="grid">
          <div class="card">
            <h3>🎭 Emoji Reaction Roles</h3>
            {rr_rows}
          </div>

          <div class="card">
            <h3>📦 Restore Config Backup (JSON)</h3>
            <p class="muted" style="margin-top:0;">Paste JSON exported via <strong>Export Config JSON</strong> to restore shields, channels, words, auto-roles, level roles, and auto-responders.</p>
            <form method="post" action="/dashboard/{gid:d}/import-json">
              <input type="hidden" name="csrf" value="{csrf}" />
              <label for="import_json_text">Configuration JSON</label>
              <textarea id="import_json_text" name="config_json" rows="4" placeholder='{{"settings": ...}}' required></textarea>
              <button type="submit" class="btn btn-primary">♻️ Restore Backup</button>
            </form>
          </div>
        </div>

        <div class="grid">
          <div class="card"><h3>📈 Top 5 Server XP</h3>{xp_rows}</div>
          <div class="card"><h3>🪙 Top 5 Richest Wallets</h3>{eco_rows}</div>
        </div>
        <script>
        function filterChannelSelects(q) {{
          q = (q || '').toLowerCase().trim();
          document.querySelectorAll('select[data-channel-select="1"]').forEach(function(sel) {{
            Array.from(sel.options).forEach(function(opt) {{
              if (!opt.value || opt.value.indexOf('__create__:') === 0 || opt.selected) {{
                opt.hidden = false;
                return;
              }}
              opt.hidden = Boolean(q && opt.text.toLowerCase().indexOf(q) === -1);
            }});
          }});
        }}
        </script>
        """
        return _html_response(guild_meta.get("name", "Server"), body, session=session, client_id=cfg["client_id"])

    async def _authorize_guild_post(self, request: web.Request, cfg: Dict[str, str]):
        session = await self._get_session(request, cfg)
        if not session:
            raise web.HTTPFound("/login")

        gid = _parse_guild_id(request.match_info["guild_id"])
        if gid is None:
            raise web.HTTPBadRequest(text="Invalid server ID.")
        if not self._find_authorized_guild(session, str(gid)):
            raise web.HTTPForbidden(text="Forbidden: you do not manage this server.")

        form = await request.post()
        if not hmac.compare_digest(str(form.get("csrf", "")), str(session.get("csrf", ""))):
            raise web.HTTPForbidden(text="Invalid CSRF token.")
        return session, gid, form

    async def dashboard_guild_post(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        _, gid, form = await self._authorize_guild_post(request, cfg)

        for shield in ("anti_invite", "anti_spam", "anti_mass_mention", "anti_word_filter", "anti_raid"):
            await database.update_guild_setting(gid, shield, 1 if form.get(shield) == "1" else 0)

        for ch_key, auto_preset in (
            ("mod_log_channel_id", "mod-logs"),
            ("welcome_channel_id", "welcome"),
            ("leave_channel_id", "goodbye"),
            ("suggestion_channel_id", "suggestions"),
            ("ticket_transcript_channel_id", "ticket-transcripts"),
        ):
            raw_val = str(form.get(ch_key, "")).strip()
            resolved = await self._resolve_or_create_channel(raw_val, gid, cfg) if raw_val else None
            await database.update_guild_setting(gid, ch_key, resolved)

        for msg_key in ("welcome_message", "leave_message"):
            raw_msg = str(form.get(msg_key, "")).strip()[:500]
            await database.update_guild_setting(gid, msg_key, raw_msg or None)

        for extra_id_key in ("ticket_category_id", "ticket_support_role_id"):
            if extra_id_key in form:
                raw_extra = str(form.get(extra_id_key, "")).strip()
                await database.update_guild_setting(gid, extra_id_key, _parse_guild_id(raw_extra) if raw_extra else None)

        raise web.HTTPFound(f"/dashboard/{gid}?saved=1")

    async def dashboard_words_post(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        _, gid, form = await self._authorize_guild_post(request, cfg)
        action = str(form.get("action", "")).strip()
        word = str(form.get("word", "")).strip().lower()[:60]
        if action == "add" and word:
            existing = await database.get_bad_words(gid)
            if len(existing) >= 100:
                raise web.HTTPFound(f"/dashboard/{gid:d}?err=blacklist_limit")
            await database.add_bad_word(gid, word, 0)
        elif action == "remove" and word:
            await database.remove_bad_word(gid, word)
        raise web.HTTPFound(f"/dashboard/{gid}?saved=1")

    async def dashboard_counting_post(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        _, gid, form = await self._authorize_guild_post(request, cfg)
        action = str(form.get("action", "")).strip()
        if action == "disable":
            await database.disable_counting_channel(gid)
        else:
            ch_id = await self._resolve_or_create_channel(str(form.get("channel_id", "")).strip(), gid, cfg)
            if ch_id is None:
                raise web.HTTPFound(f"/dashboard/{gid:d}?err=invalid_counting_channel")
            await database.set_counting_channel(gid, ch_id, allow_math=form.get("allow_math") == "1")
        raise web.HTTPFound(f"/dashboard/{gid}?saved=1")

    async def dashboard_starboard_post(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        _, gid, form = await self._authorize_guild_post(request, cfg)
        action = str(form.get("action", "")).strip()
        if action == "disable":
            await database.disable_starboard(gid)
        else:
            ch_id = await self._resolve_or_create_channel(str(form.get("channel_id", "")).strip(), gid, cfg)
            if ch_id is None:
                raise web.HTTPFound(f"/dashboard/{gid:d}?err=invalid_starboard_channel")
            try:
                threshold = max(1, min(25, int(str(form.get("threshold", "3")).strip())))
            except ValueError:
                threshold = 3
            await database.set_starboard_settings(gid, ch_id, threshold=threshold, is_enabled=1)
        raise web.HTTPFound(f"/dashboard/{gid}?saved=1")

    async def dashboard_autoresponders_post(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        _, gid, form = await self._authorize_guild_post(request, cfg)
        action = str(form.get("action", "")).strip()
        if action == "add":
            trigger = str(form.get("trigger", "")).strip()[:80]
            response_text = str(form.get("response", "")).strip()[:500]
            is_exact = 1 if form.get("is_exact") == "1" else 0
            if not trigger or not response_text:
                raise web.HTTPFound(f"/dashboard/{gid:d}?err=empty_autoresponder")
            existing = await database.get_autoresponders(gid)
            if len(existing) >= 50:
                raise web.HTTPFound(f"/dashboard/{gid:d}?err=autoresponder_limit")
            await database.add_autoresponder(gid, trigger, response_text, is_exact=is_exact)
        elif action == "delete":
            rid = _parse_guild_id(str(form.get("responder_id", "")).strip())
            if rid is not None:
                await database.delete_autoresponder(gid, rid)
        raise web.HTTPFound(f"/dashboard/{gid}?saved=1")

    async def dashboard_schedules_post(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        session, gid, form = await self._authorize_guild_post(request, cfg)
        action = str(form.get("action", "")).strip()
        if action == "add":
            ch_id = await self._resolve_or_create_channel(str(form.get("channel_id", "")).strip(), gid, cfg)
            raw_interval = str(form.get("interval", "")).strip()
            raw_daily_time = str(form.get("daily_time", "")).strip()
            raw_tz = str(form.get("timezone", "UTC")).strip() or "UTC"
            msg = str(form.get("message", "")).strip()[:1800]
            title = (str(form.get("title", "")).strip() or "📢 Scheduled Announcement")[:180]
            if ch_id is None:
                raise web.HTTPFound(f"/dashboard/{gid:d}?err=missing_schedule_channel")
            if not msg:
                raise web.HTTPFound(f"/dashboard/{gid:d}?err=invalid_schedule")

            daily_time_norm: Optional[str] = None
            tz_canonical = "UTC"
            if raw_daily_time:
                try:
                    _, _, daily_time_norm = parse_clock_time(raw_daily_time)
                    tz_canonical, _, _ = parse_timezone(raw_tz)
                    next_run_at = compute_next_daily_timestamp(daily_time_norm, tz_canonical)
                    interval_sec = 86400
                except ValueError:
                    raise web.HTTPFound(f"/dashboard/{gid:d}?err=invalid_schedule")
            else:
                interval_sec = parse_time_string(raw_interval)
                if interval_sec < 60 or interval_sec > 86400 * 30:
                    raise web.HTTPFound(f"/dashboard/{gid:d}?err=invalid_schedule")
                next_run_at = time.time() + interval_sec

            uid = _parse_guild_id(str(session.get("user", {}).get("id", ""))) or 0
            await database.add_scheduled_message(
                guild_id=gid,
                channel_id=ch_id,
                author_id=uid,
                title=title,
                message=msg,
                interval_seconds=interval_sec,
                next_run_at=next_run_at,
                daily_time=daily_time_norm,
                timezone=tz_canonical,
            )
        elif action == "toggle":
            sid = _parse_guild_id(str(form.get("schedule_id", "")).strip())
            if sid is not None:
                await database.toggle_scheduled_message(gid, sid, form.get("enabled") == "1")
        elif action == "delete":
            sid = _parse_guild_id(str(form.get("schedule_id", "")).strip())
            if sid is not None:
                await database.delete_scheduled_message(gid, sid)
        raise web.HTTPFound(f"/dashboard/{gid:d}?saved=1")

    async def dashboard_autoroles_post(self, request: web.Request) -> web.Response:
        """Save or clear join auto-roles from the web dashboard."""
        cfg = _get_config()
        _, gid, form = await self._authorize_guild_post(request, cfg)
        action = str(form.get("action", "")).strip()
        if action == "disable":
            await database.remove_autoroles(gid)
            raise web.HTTPFound(f"/dashboard/{gid:d}?saved=1")
        member_role_id = _parse_guild_id(str(form.get("member_role_id", "")).strip())
        bot_role_id = _parse_guild_id(str(form.get("bot_role_id", "")).strip())
        if member_role_id is None and bot_role_id is None:
            raise web.HTTPFound(f"/dashboard/{gid:d}?err=invalid_autorole")
        await database.set_autoroles(gid, member_role_id=member_role_id, bot_role_id=bot_role_id)
        raise web.HTTPFound(f"/dashboard/{gid:d}?saved=1")

    async def dashboard_levelroles_post(self, request: web.Request) -> web.Response:
        """Add or remove level milestone role rewards from the web dashboard."""
        cfg = _get_config()
        _, gid, form = await self._authorize_guild_post(request, cfg)
        action = str(form.get("action", "")).strip()
        try:
            level = int(str(form.get("level", "")).strip())
        except ValueError:
            level = -1
        if action == "remove":
            if 1 <= level <= 200:
                await database.remove_level_role(gid, level)
            raise web.HTTPFound(f"/dashboard/{gid:d}?saved=1")
        role_id = _parse_guild_id(str(form.get("role_id", "")).strip())
        if not (1 <= level <= 200) or role_id is None:
            raise web.HTTPFound(f"/dashboard/{gid:d}?err=invalid_level_role")
        await database.add_level_role(gid, level, role_id)
        raise web.HTTPFound(f"/dashboard/{gid:d}?saved=1")

    async def dashboard_channels_post(self, request: web.Request) -> web.Response:
        """Create a new Discord text channel from the web dashboard."""
        cfg = _get_config()
        _, gid, form = await self._authorize_guild_post(request, cfg)
        ch_name = str(form.get("channel_name", "")).strip()
        staff_only = form.get("staff_only") == "1"
        created_id = await self._create_guild_text_channel(gid, ch_name, staff_only, cfg)
        if created_id is None:
            raise web.HTTPFound(f"/dashboard/{gid:d}?err=channel_create_failed")
        raise web.HTTPFound(f"/dashboard/{gid:d}?saved=1")

    async def dashboard_channel_timer_post(self, request: web.Request) -> web.Response:
        """Apply timed channel lock, unlock, or slowmode from the web dashboard."""
        cfg = _get_config()
        session, gid, form = await self._authorize_guild_post(request, cfg)
        ch_id = _parse_guild_id(str(form.get("channel_id", "")).strip())
        action = str(form.get("action", "")).strip()
        raw_dur = str(form.get("duration", "")).strip()
        uid = _parse_guild_id(str(session.get("user", {}).get("id", ""))) or 0
        if ch_id is None or action not in ("lock", "unlock", "slowmode"):
            raise web.HTTPFound(f"/dashboard/{gid:d}?err=channel_timer_failed")

        dur_sec = 0
        if raw_dur:
            dur_sec = parse_time_string(raw_dur)
            if dur_sec < 30 or dur_sec > 86400 * 30:
                raise web.HTTPFound(f"/dashboard/{gid:d}?err=channel_timer_failed")

        if action in ("lock", "unlock"):
            channels = await self._discord_bot_get(f"/guilds/{gid:d}/channels", cfg) or []
            target = next((c for c in channels if str(c.get("id")) == str(ch_id)), None)
            overwrites = target.get("permission_overwrites", []) if isinstance(target, dict) else []
            everyone_ow = next((ow for ow in overwrites if str(ow.get("id")) == str(gid)), {})
            allow_bits = int(everyone_ow.get("allow") or 0)
            deny_bits = int(everyone_ow.get("deny") or 0)
            if action == "lock":
                deny_bits |= 2048
                allow_bits &= ~2048
            else:
                deny_bits &= ~2048
            res = await self._discord_bot_write(
                "PUT",
                f"/channels/{ch_id:d}/permissions/{gid:d}",
                cfg,
                payload={"type": 0, "allow": str(allow_bits), "deny": str(deny_bits)},
            )
            if res is None:
                raise web.HTTPFound(f"/dashboard/{gid:d}?err=channel_timer_failed")
            if action == "lock" and dur_sec > 0:
                await database.add_timed_action(
                    guild_id=gid,
                    user_id=ch_id,
                    action_type="unlock",
                    expires_at=time.time() + dur_sec,
                    moderator_id=uid,
                    reason="Web Dashboard timed lock",
                )
        else:
            try:
                seconds = max(0, min(21600, int(str(form.get("slowmode_seconds", "0")).strip())))
            except ValueError:
                raise web.HTTPFound(f"/dashboard/{gid:d}?err=channel_timer_failed")
            res = await self._discord_bot_write(
                "PATCH",
                f"/channels/{ch_id:d}",
                cfg,
                payload={"rate_limit_per_user": seconds},
            )
            if res is None:
                raise web.HTTPFound(f"/dashboard/{gid:d}?err=channel_timer_failed")
            if seconds > 0 and dur_sec > 0:
                await database.add_timed_action(
                    guild_id=gid,
                    user_id=ch_id,
                    action_type="slowmode_reset",
                    expires_at=time.time() + dur_sec,
                    moderator_id=uid,
                    reason=f"Web Dashboard {seconds}s slowmode",
                )

        raise web.HTTPFound(f"/dashboard/{gid:d}?saved=1")

    async def dashboard_ignored_channels_post(self, request: web.Request) -> web.Response:
        """Add or remove AutoMod / XP channel exceptions from the web dashboard."""
        cfg = _get_config()
        _, gid, form = await self._authorize_guild_post(request, cfg)
        ch_id = _parse_guild_id(str(form.get("channel_id", "")).strip())
        scope = str(form.get("scope", "")).strip().lower()
        action = str(form.get("action", "")).strip()
        if ch_id is None or scope not in ("automod", "xp"):
            raise web.HTTPFound(f"/dashboard/{gid:d}?err=invalid_ignored_channel")
        await database.set_ignored_channel(gid, ch_id, scope, ignored=(action != "remove"))
        raise web.HTTPFound(f"/dashboard/{gid:d}?saved=1")

    async def dashboard_announce_post(self, request: web.Request) -> web.Response:
        """Publish a custom colored Discord announcement embed directly from the web dashboard."""
        cfg = _get_config()
        session, gid, form = await self._authorize_guild_post(request, cfg)
        ch_id = await self._resolve_or_create_channel(str(form.get("channel_id", "")).strip(), gid, cfg)
        title = str(form.get("title", "")).strip()[:200]
        msg = str(form.get("message", "")).strip()[:2000]
        raw_color = str(form.get("color", "#5865F2")).strip().lstrip("#")
        if ch_id is None or not title or not msg:
            raise web.HTTPFound(f"/dashboard/{gid:d}?err=announce_failed")
        try:
            color_int = int(raw_color, 16) if len(raw_color) == 6 else 0x5865F2
        except ValueError:
            color_int = 0x5865F2
        author_name = str(session.get("user", {}).get("username") or "Admin")[:64]
        res = await self._discord_bot_write(
            "POST",
            f"/channels/{ch_id:d}/messages",
            cfg,
            payload={
                "embeds": [
                    {
                        "title": title,
                        "description": msg,
                        "color": color_int,
                        "footer": {"text": f"Published via RookieBot Web Dashboard by {author_name}"},
                    }
                ]
            },
        )
        if res is None:
            raise web.HTTPFound(f"/dashboard/{gid:d}?err=announce_failed")
        raise web.HTTPFound(f"/dashboard/{gid:d}?saved=1")

    async def dashboard_export_json(self, request: web.Request) -> web.Response:
        """Export full RookieBot guild configuration as a downloadable JSON backup."""
        cfg = _get_config()
        session = await self._get_session(request, cfg)
        if not session:
            raise web.HTTPFound("/login")
        gid = _parse_guild_id(request.match_info["guild_id"])
        if gid is None:
            return web.Response(text="Invalid server ID.", status=400)
        if not self._find_authorized_guild(session, str(gid)):
            return web.Response(text="Forbidden: you do not manage this server.", status=403)
        payload = await database.export_guild_config(gid)
        return web.json_response(
            payload,
            headers={
                "Content-Disposition": f'attachment; filename="rookiebot-{gid:d}.json"',
                **_SECURITY_HEADERS,
            },
        )

    async def dashboard_import_json(self, request: web.Request) -> web.Response:
        """Restore non-billing server settings and module configs from exported JSON."""
        cfg = _get_config()
        _, gid, form = await self._authorize_guild_post(request, cfg)
        raw_json = str(form.get("config_json", "")).strip()
        if not raw_json or len(raw_json) > 250_000:
            raise web.HTTPFound(f"/dashboard/{gid:d}?err=invalid_import_json")
        try:
            parsed = json.loads(raw_json)
            await database.import_guild_config(gid, parsed)
        except (ValueError, TypeError, json.JSONDecodeError):
            raise web.HTTPFound(f"/dashboard/{gid:d}?err=invalid_import_json")
        raise web.HTTPFound(f"/dashboard/{gid:d}?saved=1")

    async def dashboard_reactionroles_post(self, request: web.Request) -> web.Response:
        """Remove an existing emoji reaction-role binding from the web dashboard."""
        cfg = _get_config()
        _, gid, form = await self._authorize_guild_post(request, cfg)
        msg_id = _parse_guild_id(str(form.get("message_id", "")).strip())
        emoji = str(form.get("emoji", "")).strip()[:100]
        if msg_id is not None and emoji:
            await database.remove_reaction_role(gid, msg_id, emoji)
        raise web.HTTPFound(f"/dashboard/{gid:d}?saved=1")


def create_app() -> web.Application:
    return RookieWebDashboard().app


def main():
    cfg = _get_config()
    port = int(cfg["port"])
    web.run_app(create_app(), host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()

"""Aiohttp web dashboard for RookieBot backed by Discord OAuth2, Jinja2 templates, and SQLite."""

import asyncio
import hmac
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
from jinja2 import Environment, FileSystemLoader, select_autoescape

import database
from cogs.reminders import parse_time_string
from cogs.scheduler import format_schedule_cadence
from observability import configure_logging
from time_utils import TIMEZONE_PRESETS, compute_next_daily_timestamp, parse_clock_time, parse_timezone
from web.discord_client import DiscordBotClient
from web.security import (
    _AUTO_CHANNEL_PRESETS,
    _DASHBOARD_ERRORS,
    _SECURITY_HEADERS,
    DEFAULT_SUPPORT_URL,
    DISCORD_API_BASE,
    INVITE_PERMISSIONS,
    OAUTH_STATE_COOKIE,
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    _esc,
    _get_config,
    _has_manage_perms,
    _invite_url,
    _parse_guild_id,
    sign_payload,
    verify_payload,
)

load_dotenv()

_TEMPLATES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
_JINJA_ENV = Environment(
    loader=FileSystemLoader(_TEMPLATES_DIR),
    autoescape=select_autoescape(["html", "xml"]),
    trim_blocks=True,
    lstrip_blocks=True,
)


def _render_template(
    template_name: str,
    title: str,
    session: Optional[Dict[str, Any]] = None,
    client_id: str = "1573972129605492856",
    status: int = 200,
    **context: Any,
) -> web.Response:
    """Render an auto-escaped Jinja2 template with strict security headers."""
    html_out = _JINJA_ENV.get_template(template_name).render(
        title=title,
        session=session,
        invite_url=_invite_url(client_id),
        **context,
    )
    return web.Response(
        text=html_out,
        content_type="text/html",
        status=status,
        headers=_SECURITY_HEADERS,
    )


def _guild_initials(name: Any) -> str:
    return "".join(w[0].upper() for w in str(name or "").split()[:2]) or "RB"


class RookieWebDashboard:
    """Lightweight aiohttp web dashboard backed by Discord OAuth2 and shared SQLite."""

    def __init__(self):
        self._http_requests_total = 0
        self._rate_buckets: Dict[str, deque] = {}
        self.app = web.Application(middlewares=[self._request_middleware])
        self.http: Optional[aiohttp.ClientSession] = None
        self.discord = DiscordBotClient(lambda: self.http)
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

    @property
    def _api_cache(self) -> Dict[str, tuple[float, Any]]:
        return self.discord._api_cache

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
        return await self.discord.bot_get(path, cfg, ttl=ttl)

    async def _discord_bot_write(
        self,
        method: str,
        path: str,
        cfg: Dict[str, str],
        payload: Optional[Dict[str, Any]] = None,
    ) -> Optional[Any]:
        return await self.discord.bot_write(method, path, cfg, payload=payload)

    async def _create_guild_text_channel(
        self, gid: int, name: str, staff_only: bool, cfg: Dict[str, str]
    ) -> Optional[int]:
        return await self.discord.create_guild_text_channel(
            gid, name, staff_only, cfg, getter=self._discord_bot_get, writer=self._discord_bot_write
        )

    async def _resolve_or_create_channel(
        self, raw_val: str, gid: int, cfg: Dict[str, str]
    ) -> Optional[int]:
        return await self.discord.resolve_or_create_channel(
            raw_val, gid, cfg, getter=self._discord_bot_get, writer=self._discord_bot_write
        )

    async def _resolve_user_profiles(
        self, user_ids: List[Any], cfg: Dict[str, str]
    ) -> Dict[int, Dict[str, Any]]:
        return await self.discord.resolve_user_profiles(user_ids, cfg, getter=self._discord_bot_get)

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
            "# HELP rookiebot_db_size_bytes Size of SQLite database file on disk",
            "# TYPE rookiebot_db_size_bytes gauge",
            f"rookiebot_db_size_bytes {database.get_db_file_size()}",
            "# HELP rookiebot_schema_version Current SQLite PRAGMA user_version schema version",
            "# TYPE rookiebot_schema_version gauge",
            f"rookiebot_schema_version {int(database.SCHEMA_VERSION)}",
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
                {"status": "ok", "online": False, "guilds": 0, "users": 0, "commands": 91, "uptime_seconds": 0}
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

        blocks: List[Dict[str, str]] = []
        for raw_line in lines:
            line = raw_line.strip()
            if not line or line == "---":
                continue
            if line.startswith("# "):
                blocks.append({"tag": "h1", "text": line[2:]})
            elif line.startswith("## "):
                blocks.append({"tag": "h3", "text": line[3:]})
            elif line.startswith("### "):
                blocks.append({"tag": "h4", "text": line[4:]})
            elif line.startswith("- "):
                blocks.append({"tag": "li", "text": line[2:]})
            else:
                blocks.append({"tag": "p", "text": line})

        return _render_template("legal.html", title, session=session, client_id=client_id, blocks=blocks)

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
        return _render_template(
            "commands.html",
            "Commands",
            session=session,
            client_id=cfg["client_id"],
            sections=sections,
        )

    async def home(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        session = await self._get_session(request, cfg)
        telemetry = await database.get_bot_telemetry()
        guild_str = f"{telemetry['guild_count']:,}" if telemetry and telemetry.get("guild_count") else "Live"
        user_str = f"{telemetry['user_count']:,}" if telemetry and telemetry.get("user_count") else "Active"
        cmd_str = f"{telemetry['command_count']}" if telemetry and telemetry.get("command_count") else "91"
        is_recent = bool(telemetry and (time.time() - float(telemetry.get("updated_at", 0)) < 900))
        return _render_template(
            "home.html",
            "All-in-One Discord Suite",
            session=session,
            client_id=cfg["client_id"],
            store_url=cfg["store_url"],
            price_label=cfg["price_label"],
            guild_str=guild_str,
            user_str=user_str,
            cmd_str=cmd_str,
            is_recent=is_recent,
        )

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
        all_uids = [
            item.get("user_id") or item.get("inviter_id")
            for group in (top_xp, top_eco, top_cnt, top_inv)
            for item in group
        ]
        profiles_raw = await self._resolve_user_profiles(all_uids, cfg)
        profiles = {str(k): v for k, v in profiles_raw.items()}
        search_q = str(request.query.get("q", "")).strip()[:64]
        q_lower = search_q.lower()

        def _matches_user(uid: Any) -> bool:
            if not q_lower:
                return True
            if q_lower in str(uid or "").lower():
                return True
            prof = profiles.get(str(uid)) if uid is not None else None
            return bool(prof and q_lower in str(prof.get("username", "")).lower())

        def _filter_rows(items: List[Dict[str, Any]], uid_key: str) -> List[Dict[str, Any]]:
            out = []
            for idx, item in enumerate(items, start=1):
                uid = item.get(uid_key)
                if not _matches_user(uid):
                    continue
                medal = {1: "🥇", 2: "🥈", 3: "🥉"}.get(idx, f"#{idx}")
                out.append({**item, "uid": uid, "medal": medal})
            return out

        return _render_template(
            "leaderboard.html",
            f"{raw_name} Leaderboards",
            session=session,
            client_id=cfg["client_id"],
            gid=gid,
            guild_name=str(raw_name),
            search_q=search_q,
            counting_cfg=counting_cfg,
            profiles=profiles,
            xp_total=len(top_xp),
            eco_total=len(top_eco),
            cnt_total=len(top_cnt),
            inv_total=len(top_inv),
            top_xp_rows=_filter_rows(top_xp, "user_id"),
            top_eco_rows=_filter_rows(top_eco, "user_id"),
            top_cnt_rows=_filter_rows(top_cnt, "user_id"),
            top_inv_rows=_filter_rows(top_inv, "inviter_id"),
        )

    async def login(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        if await self._get_session(request, cfg):
            raise web.HTTPFound("/dashboard")
        if not cfg["client_secret"]:
            return _render_template(
                "login_unconfigured.html",
                "Setup Required",
                client_id=cfg["client_id"],
                status=503,
            )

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

        active_cards: List[Dict[str, Any]] = []
        inactive_cards: List[Dict[str, Any]] = []
        for g in guilds:
            gid_num = _parse_guild_id(str(g.get("id", "")))
            if gid_num is None:
                continue
            gname = str(g.get("name") or "Server")
            db_row = installed_map.get(gid_num)
            is_installed = bool(db_row)
            if not installed_map:
                is_installed = bool(await self._discord_bot_get(f"/guilds/{gid_num:d}", cfg))
            card = {
                "id": gid_num,
                "name": gname,
                "icon": g.get("icon"),
                "initials": _guild_initials(gname),
                "is_installed": is_installed,
                "member_count": int(db_row["member_count"]) if db_row and db_row.get("member_count") else 0,
                "invite_url": _invite_url(cfg["client_id"], guild_id=str(gid_num)),
            }
            if is_installed:
                active_cards.append(card)
            else:
                inactive_cards.append(card)

        return _render_template(
            "dashboard_home.html",
            "Dashboard",
            session=session,
            client_id=cfg["client_id"],
            is_owner=is_owner,
            total_installed_count=len(db_guilds),
            active_count=len(active_cards),
            inactive_count=len(inactive_cards),
            guild_cards=active_cards + inactive_cards,
        )

    async def admin_servers(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        session = await self._get_session(request, cfg)
        if not session:
            raise web.HTTPFound("/login")
        if not self._is_web_owner(session, cfg):
            return web.Response(text="Forbidden: Bot Owner access required.", status=403)

        raw_q = request.query.get("q", "").strip()[:100]
        servers_raw = await database.get_bot_guilds(search=raw_q or None)

        exact_match = None
        not_found_gid = None
        check_gid = _parse_guild_id(raw_q)
        if check_gid is not None:
            exact = await database.get_bot_guild(check_gid)
            if exact:
                exact_match = exact
            else:
                not_found_gid = check_gid

        servers: List[Dict[str, Any]] = []
        total_members = 0
        for s in servers_raw:
            gid = int(s["guild_id"])
            display_name = str(s.get("name") or f"Server #{gid:d}")
            mcount = int(s.get("member_count") or 0)
            total_members += mcount
            servers.append(
                {
                    **s,
                    "guild_id": gid,
                    "display_name": display_name,
                    "initials": _guild_initials(display_name),
                    "member_count": mcount,
                }
            )

        return _render_template(
            "admin_servers.html",
            "Installed Servers",
            session=session,
            client_id=cfg["client_id"],
            search_q=raw_q,
            servers=servers,
            total_members=total_members,
            exact_match=exact_match,
            not_found_gid=not_found_gid,
        )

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
            schedules_raw,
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
        profiles_raw = await self._resolve_user_profiles(
            [r.get("user_id") for r in top_xp]
            + [r.get("user_id") for r in top_eco]
            + [c.get("user_id") for c in recent_cases]
            + [c.get("moderator_id") for c in recent_cases],
            cfg,
        )
        profiles = {str(k): v for k, v in profiles_raw.items()}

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
        schedules = [{**s, "cadence_label": format_schedule_cadence(s)} for s in schedules_raw]
        err_text = _DASHBOARD_ERRORS.get(request.query.get("err", ""), "")

        return _render_template(
            "dashboard_guild.html",
            str(guild_meta.get("name", "Server")),
            session=session,
            client_id=cfg["client_id"],
            gid=gid,
            guild_name=str(guild_meta.get("name", "Server")),
            csrf=str(session.get("csrf", "")),
            saved=(request.query.get("saved") == "1"),
            err_text=err_text,
            gs=gs,
            counting=counting,
            starboard=starboard,
            autoresponders=autoresponders,
            bad_words=bad_words,
            schedules=schedules,
            reaction_roles=reaction_roles,
            autoroles=autoroles,
            level_roles=level_roles,
            ignored_channels=ignored_channels,
            recent_cases=recent_cases,
            top_xp=top_xp,
            top_eco=top_eco,
            profiles=profiles,
            text_channels=text_channels,
            category_channels=category_channels,
            assignable_roles=assignable_roles,
            channel_name_map=channel_name_map,
            role_name_map=role_name_map,
            auto_presets=_AUTO_CHANNEL_PRESETS,
            timezone_presets=TIMEZONE_PRESETS,
        )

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

        for ch_key in (
            "mod_log_channel_id",
            "welcome_channel_id",
            "leave_channel_id",
            "suggestion_channel_id",
            "ticket_transcript_channel_id",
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

        if request.headers.get("X-Requested-With") == "fetch":
            return web.json_response({"ok": True, "message": "✅ Settings saved to RookieBot SQLite database!"})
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
    configure_logging("rookie-web")
    cfg = _get_config()
    port = int(cfg["port"])
    web.run_app(create_app(), host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()

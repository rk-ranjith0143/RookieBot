import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

import aiohttp
from aiohttp import web
from dotenv import load_dotenv

import database

load_dotenv()

DISCORD_API_BASE = "https://discord.com/api/v10"
INVITE_PERMISSIONS = "1391856053494"
SESSION_COOKIE_NAME = "rookie_session"
OAUTH_STATE_COOKIE = "rookie_oauth_state"
SESSION_TTL_SECONDS = 86400 * 7

_EPHEMERAL_SECRET = secrets.token_hex(32)


def _get_config() -> Dict[str, str]:
    base_url = os.getenv("WEB_BASE_URL", "http://localhost:8080").rstrip("/")
    return {
        "token": os.getenv("DISCORD_TOKEN", ""),
        "client_id": os.getenv("DISCORD_CLIENT_ID", "1573972129605492856"),
        "client_secret": os.getenv("DISCORD_CLIENT_SECRET", ""),
        "base_url": base_url,
        "redirect_uri": f"{base_url}/callback",
        "session_secret": os.getenv("WEB_SESSION_SECRET") or _EPHEMERAL_SECRET,
        "store_url": os.getenv("PREMIUM_STORE_URL", "https://discord.com/application-directory"),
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
    return html.escape(str(val or ""), quote=True)


def _has_manage_perms(perm_str: Any) -> bool:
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
    <a class="brand" href="/">🚀 RookieBot <span class="brand-badge">31 Cogs • 79 Commands</span></a>
    <div class="nav-links">
      <a class="btn btn-ghost" href="https://github.com/rk-ranjith0143/RookieBot/wiki" target="_blank" rel="noopener">Wiki</a>
      {nav_right}
    </div>
  </nav>
  <main class="container">
    {body}
  </main>
  <footer class="footer">
    RookieBot — Enterprise Discord Community Suite &bull;
    <a href="https://github.com/rk-ranjith0143/RookieBot/blob/main/TERMS.md" target="_blank" rel="noopener">Terms</a>
    <a href="https://github.com/rk-ranjith0143/RookieBot/blob/main/PRIVACY.md" target="_blank" rel="noopener">Privacy</a>
    <a href="https://github.com/rk-ranjith0143/RookieBot" target="_blank" rel="noopener">GitHub</a>
  </footer>
</body>
</html>"""


class RookieWebDashboard:
    """Lightweight aiohttp web dashboard backed by Discord OAuth2 and shared SQLite."""

    def __init__(self):
        self.app = web.Application()
        self.http: Optional[aiohttp.ClientSession] = None
        self.app.on_startup.append(self._on_startup)
        self.app.on_cleanup.append(self._on_cleanup)
        self.app.add_routes(
            [
                web.get("/", self.home),
                web.get("/health", self.health),
                web.get("/login", self.login),
                web.get("/callback", self.callback),
                web.get("/logout", self.logout),
                web.get("/dashboard", self.dashboard_home),
                web.get("/dashboard/{guild_id}", self.dashboard_guild_get),
                web.post("/dashboard/{guild_id}", self.dashboard_guild_post),
            ]
        )

    async def _on_startup(self, app: web.Application):
        await database.init_db()
        self.http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12))

    async def _on_cleanup(self, app: web.Application):
        if self.http and not self.http.closed:
            await self.http.close()

    def _get_session(self, request: web.Request, cfg: Dict[str, str]) -> Optional[Dict[str, Any]]:
        cookie_val = request.cookies.get(SESSION_COOKIE_NAME)
        return verify_payload(cookie_val, cfg["session_secret"])

    async def _discord_bot_get(self, path: str, cfg: Dict[str, str]) -> Optional[Any]:
        if not cfg["token"] or not self.http:
            return None
        headers = {"Authorization": f"Bot {cfg['token']}"}
        async with self.http.get(f"{DISCORD_API_BASE}{path}", headers=headers) as resp:
            if resp.status == 200:
                return await resp.json()
            return None

    async def health(self, request: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "service": "rookie-web"})

    async def home(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        session = self._get_session(request, cfg)
        invite_href = _esc(_invite_url(cfg["client_id"]))
        store_href = _esc(cfg["store_url"])
        price = _esc(cfg["price_label"])

        body = f"""
        <section class="hero">
          <h1>All-in-One Discord Moderation, Roles, Leveling & Automation</h1>
          <p>
            Configure AutoMod shields, Mod Logs, Welcome Cards, Support Tickets, Reaction/Dropdown Roles,
            Chat & Voice XP, Economy, Counting & Scheduled Announcements from Discord or your browser.
          </p>
          <div class="hero-actions">
            <a class="btn btn-primary" href="/login">⚙️ Open Web Dashboard</a>
            <a class="btn btn-secondary" href="{invite_href}" target="_blank" rel="noopener">➕ Invite RookieBot</a>
            <a class="btn btn-gold" href="{store_href}" target="_blank" rel="noopener">⭐ Premium ({price})</a>
          </div>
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
        return web.Response(
            text=_page_shell("All-in-One Discord Suite", body, session=session, client_id=cfg["client_id"]),
            content_type="text/html",
        )

    async def login(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        if not cfg["client_secret"]:
            body = """
            <div class="alert alert-warn">
              <strong>OAuth2 Not Configured Yet:</strong> Set <code>DISCORD_CLIENT_SECRET</code> and
              <code>WEB_BASE_URL</code> in your <code>.env</code> file to enable browser Login with Discord.
            </div>
            <p><a class="btn btn-secondary" href="/">Back Home</a></p>
            """
            return web.Response(text=_page_shell("Setup Required", body, client_id=cfg["client_id"]), content_type="text/html", status=503)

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

        resp = web.HTTPFound("/dashboard")
        resp.del_cookie(OAUTH_STATE_COOKIE)
        resp.set_cookie(
            SESSION_COOKIE_NAME,
            sign_payload(session_data, cfg["session_secret"]),
            httponly=True,
            samesite="Lax",
            secure=cfg["base_url"].startswith("https://"),
            max_age=SESSION_TTL_SECONDS,
        )
        raise resp

    async def logout(self, request: web.Request) -> web.Response:
        resp = web.HTTPFound("/")
        resp.del_cookie(SESSION_COOKIE_NAME)
        raise resp

    async def dashboard_home(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        session = self._get_session(request, cfg)
        if not session:
            raise web.HTTPFound("/login")

        guilds: List[Dict[str, Any]] = session.get("guilds", [])
        cards = []
        for g in guilds:
            gid = g["id"]
            gname = _esc(g["name"])
            bot_guild = await self._discord_bot_get(f"/guilds/{gid}", cfg)
            if bot_guild:
                action = f'<a class="btn btn-primary" href="/dashboard/{gid}">⚙️ Manage Server</a>'
                badge = '<span class="pill pill-green">Bot Active</span>'
            else:
                inv = _esc(_invite_url(cfg["client_id"], guild_id=gid))
                action = f'<a class="btn btn-secondary" href="{inv}" target="_blank" rel="noopener">➕ Add RookieBot</a>'
                badge = '<span class="pill pill-muted">Not Installed</span>'

            cards.append(
                f"""
                <div class="card">
                  <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:10px;">
                    <h3>{gname}</h3>
                    {badge}
                  </div>
                  <p class="muted" style="margin-bottom:14px;">ID: <code>{_esc(gid)}</code></p>
                  {action}
                </div>
                """
            )

        grid_html = "\n".join(cards) if cards else '<div class="card"><p>No servers found where you have Manage Server permission.</p></div>'
        body = f"""
        <h2 style="margin-top:0;">Select a Server to Configure</h2>
        <p class="muted" style="margin-bottom:22px;">Showing servers where you hold <strong>Manage Server</strong> or <strong>Administrator</strong> permission.</p>
        <div class="grid">{grid_html}</div>
        """
        return web.Response(
            text=_page_shell("Dashboard", body, session=session, client_id=cfg["client_id"]),
            content_type="text/html",
        )

    def _find_authorized_guild(self, session: Dict[str, Any], guild_id_str: str) -> Optional[Dict[str, Any]]:
        for g in session.get("guilds", []):
            if str(g.get("id")) == guild_id_str:
                return g
        return None

    async def dashboard_guild_get(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        session = self._get_session(request, cfg)
        if not session:
            raise web.HTTPFound("/login")

        gid_str = request.match_info["guild_id"]
        if not gid_str.isdigit():
            return web.Response(text="Invalid server ID.", status=400)
        guild_meta = self._find_authorized_guild(session, gid_str)
        if not guild_meta:
            return web.Response(text="Forbidden: you do not manage this server.", status=403)

        gid = int(gid_str)
        gs = await database.get_guild_settings(gid)
        counting = await database.get_counting_settings(gid)
        bad_words = await database.get_bad_words(gid)
        schedules = await database.get_guild_scheduled_messages(gid)
        reaction_roles = await database.get_reaction_roles_by_guild(gid)

        channels_raw = await self._discord_bot_get(f"/guilds/{gid}/channels", cfg) or []
        text_channels = sorted(
            [c for c in channels_raw if c.get("type") in (0, 5)],
            key=lambda c: c.get("position", 0),
        )

        def _channel_options(selected_id: Optional[int]) -> str:
            opts = ['<option value="">-- Not Set --</option>']
            found = False
            for ch in text_channels:
                cid = str(ch["id"])
                sel = " selected" if selected_id and str(selected_id) == cid else ""
                if sel:
                    found = True
                opts.append(f'<option value="{_esc(cid)}"{sel}>#{_esc(ch.get("name", cid))}</option>')
            if selected_id and not found:
                opts.append(f'<option value="{selected_id}" selected>Channel #{selected_id}</option>')
            return "\n".join(opts)

        saved_banner = '<div class="alert">✅ Settings saved to RookieBot SQLite database! Changes take effect immediately.</div>' if request.query.get("saved") == "1" else ""
        prem_pill = '<span class="pill pill-gold">⭐ Premium Active</span>' if gs.get("is_premium") else '<span class="pill pill-muted">🆓 Free Tier</span>'

        def _chk(key: str) -> str:
            return " checked" if gs.get(key, 1) else ""

        csrf = _esc(session.get("csrf", ""))
        body = f"""
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin-bottom:20px;">
          <div>
            <a class="muted" href="/dashboard">← All Servers</a>
            <h2 style="margin:6px 0 0;">⚙️ {_esc(guild_meta['name'])}</h2>
          </div>
          <div>{prem_pill}</div>
        </div>
        {saved_banner}

        <div class="grid">
          <div class="card"><h3>🔢 Counting Streak</h3><p>{counting['current_count'] if counting else 'Disabled'} (High: {counting['high_score'] if counting else 0})</p></div>
          <div class="card"><h3>🤬 Blacklisted Words</h3><p>{len(bad_words)} custom filter words</p></div>
          <div class="card"><h3>🎭 Reaction Roles</h3><p>{len(reaction_roles)} emoji role bindings</p></div>
          <div class="card"><h3>🗓️ Schedules</h3><p>{len(schedules)} recurring announcements</p></div>
        </div>

        <form method="post" action="/dashboard/{_esc(gid_str)}" class="card">
          <input type="hidden" name="csrf" value="{csrf}" />
          <h3>🛡️ AutoMod Protection Shields</h3>
          <div class="toggle-row"><span>🔗 Anti-Invite Links</span><input type="checkbox" name="anti_invite" value="1"{_chk('anti_invite')} /></div>
          <div class="toggle-row"><span>⚡ Anti-Spam / Flood</span><input type="checkbox" name="anti_spam" value="1"{_chk('anti_spam')} /></div>
          <div class="toggle-row"><span>📢 Anti-Mass Mention</span><input type="checkbox" name="anti_mass_mention" value="1"{_chk('anti_mass_mention')} /></div>
          <div class="toggle-row"><span>🤬 Word Blacklist Filter</span><input type="checkbox" name="anti_word_filter" value="1"{_chk('anti_word_filter')} /></div>
          <div class="toggle-row"><span>🚨 Auto Anti-Raid Guard</span><input type="checkbox" name="anti_raid" value="1"{_chk('anti_raid')} /></div>

          <h3 style="margin-top:24px;">📺 Channel Routing & Greetings</h3>
          <label for="mod_log_channel_id">Audit & Mod Logs Channel</label>
          <select id="mod_log_channel_id" name="mod_log_channel_id">{_channel_options(gs.get('mod_log_channel_id'))}</select>

          <label for="welcome_channel_id">Welcome Messages Channel</label>
          <select id="welcome_channel_id" name="welcome_channel_id">{_channel_options(gs.get('welcome_channel_id'))}</select>

          <label for="leave_channel_id">Leave Notices Channel</label>
          <select id="leave_channel_id" name="leave_channel_id">{_channel_options(gs.get('leave_channel_id'))}</select>

          <label for="suggestion_channel_id">Suggestions Channel</label>
          <select id="suggestion_channel_id" name="suggestion_channel_id">{_channel_options(gs.get('suggestion_channel_id'))}</select>

          <label for="welcome_message">Custom Welcome Message (Variables: {{user}}, {{username}}, {{server}}, {{count}})</label>
          <input id="welcome_message" type="text" name="welcome_message" value="{_esc(gs.get('welcome_message') or '')}" placeholder="Welcome {{user}} to {{server}}!" maxlength="500" />

          <label for="leave_message">Custom Leave Message</label>
          <input id="leave_message" type="text" name="leave_message" value="{_esc(gs.get('leave_message') or '')}" placeholder="{{username}} has left {{server}}." maxlength="500" />

          <button type="submit" class="btn btn-primary">💾 Save Server Settings</button>
        </form>
        """
        return web.Response(
            text=_page_shell(guild_meta["name"], body, session=session, client_id=cfg["client_id"]),
            content_type="text/html",
        )

    async def dashboard_guild_post(self, request: web.Request) -> web.Response:
        cfg = _get_config()
        session = self._get_session(request, cfg)
        if not session:
            raise web.HTTPFound("/login")

        gid_str = request.match_info["guild_id"]
        if not gid_str.isdigit():
            return web.Response(text="Invalid server ID.", status=400)
        if not self._find_authorized_guild(session, gid_str):
            return web.Response(text="Forbidden: you do not manage this server.", status=403)

        form = await request.post()
        if not hmac.compare_digest(str(form.get("csrf", "")), str(session.get("csrf", ""))):
            return web.Response(text="Invalid CSRF token.", status=403)

        gid = int(gid_str)
        for shield in ("anti_invite", "anti_spam", "anti_mass_mention", "anti_word_filter", "anti_raid"):
            await database.update_guild_setting(gid, shield, 1 if form.get(shield) == "1" else 0)

        for ch_key in ("mod_log_channel_id", "welcome_channel_id", "leave_channel_id", "suggestion_channel_id"):
            raw_val = str(form.get(ch_key, "")).strip()
            await database.update_guild_setting(gid, ch_key, int(raw_val) if raw_val.isdigit() else None)

        for msg_key in ("welcome_message", "leave_message"):
            raw_msg = str(form.get(msg_key, "")).strip()[:500]
            await database.update_guild_setting(gid, msg_key, raw_msg or None)

        raise web.HTTPFound(f"/dashboard/{gid_str}?saved=1")


def create_app() -> web.Application:
    return RookieWebDashboard().app


def main():
    cfg = _get_config()
    port = int(cfg["port"])
    web.run_app(create_app(), host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()

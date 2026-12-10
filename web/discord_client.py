"""Async Discord Bot REST client with bounded TTL caching and SQLite user-profile resolution."""

import time
from typing import Any, Awaitable, Callable, Dict, List, Optional

import aiohttp

import database
from web.security import _AUTO_CHANNEL_PRESETS, DISCORD_API_BASE, _parse_guild_id


class DiscordBotClient:
    """Wraps Bot REST API calls with a bounded response cache and profile caching."""

    def __init__(self, http_getter: Callable[[], Optional[aiohttp.ClientSession]]):
        self._http_getter = http_getter
        self._api_cache: Dict[str, tuple[float, Any]] = {}

    async def bot_get(self, path: str, cfg: Dict[str, str], ttl: float = 30.0) -> Optional[Any]:
        """Execute a cached GET against Discord Bot REST API v10."""
        now = time.monotonic()
        cached = self._api_cache.get(path)
        if cached and (now - cached[0]) < ttl:
            return cached[1]
        http = self._http_getter()
        if not cfg.get("token") or not http:
            return None
        headers = {"Authorization": f"Bot {cfg['token']}"}
        async with http.get(f"{DISCORD_API_BASE}{path}", headers=headers) as resp:
            if resp.status == 200:
                data = await resp.json()
                if len(self._api_cache) >= 256:
                    self._api_cache.clear()
                self._api_cache[path] = (now, data)
                return data
            return None

    async def bot_write(
        self,
        method: str,
        path: str,
        cfg: Dict[str, str],
        payload: Optional[Dict[str, Any]] = None,
    ) -> Optional[Any]:
        """Execute a mutating Discord Bot REST request (POST/PATCH/PUT) and invalidate API cache."""
        http = self._http_getter()
        if not cfg.get("token") or not http:
            return None
        headers = {"Authorization": f"Bot {cfg['token']}"}
        async with http.request(method, f"{DISCORD_API_BASE}{path}", headers=headers, json=payload) as resp:
            if resp.status in (200, 201, 204):
                self._api_cache.clear()
                if resp.status == 204:
                    return {}
                try:
                    return await resp.json()
                except Exception:
                    return {}
            return None

    async def create_guild_text_channel(
        self,
        gid: int,
        name: str,
        staff_only: bool,
        cfg: Dict[str, str],
        getter: Optional[Callable[[str, Dict[str, str]], Awaitable[Optional[Any]]]] = None,
        writer: Optional[Callable[..., Awaitable[Optional[Any]]]] = None,
    ) -> Optional[int]:
        """Create a text channel (or return matching existing one) via Discord Bot REST API."""
        slug = "".join(ch if (ch.isalnum() or ch == "-") else "-" for ch in name.lower().replace(" ", "-"))
        slug = "-".join(part for part in slug.split("-") if part)[:90]
        if not slug:
            return None

        get_fn = getter or self.bot_get
        write_fn = writer or self.bot_write

        existing_channels = await get_fn(f"/guilds/{gid:d}/channels", cfg) or []
        for ch in existing_channels:
            if ch.get("type") in (0, 5) and str(ch.get("name", "")).lower() == slug:
                return _parse_guild_id(str(ch.get("id", "")))

        payload: Dict[str, Any] = {"name": slug, "type": 0}
        if staff_only:
            payload["permission_overwrites"] = [
                {"id": str(gid), "type": 0, "deny": "1024", "allow": "0"},
            ]
        created = await write_fn("POST", f"/guilds/{gid:d}/channels", cfg, payload=payload)
        if isinstance(created, dict) and created.get("id"):
            return _parse_guild_id(str(created["id"]))
        return None

    async def resolve_or_create_channel(
        self,
        raw_val: str,
        gid: int,
        cfg: Dict[str, str],
        getter: Optional[Callable[[str, Dict[str, str]], Awaitable[Optional[Any]]]] = None,
        writer: Optional[Callable[..., Awaitable[Optional[Any]]]] = None,
    ) -> Optional[int]:
        """Resolve an existing channel ID or auto-create a preset channel from '__create__:<slug>'."""
        val = (raw_val or "").strip()
        if val.startswith("__create__:"):
            preset_key = val.split(":", 1)[1]
            preset = _AUTO_CHANNEL_PRESETS.get(preset_key)
            if not preset:
                return None
            ch_name, staff_only = preset
            return await self.create_guild_text_channel(gid, ch_name, staff_only, cfg, getter=getter, writer=writer)
        return _parse_guild_id(val)

    async def resolve_user_profiles(
        self,
        user_ids: List[Any],
        cfg: Dict[str, str],
        getter: Optional[Callable[..., Awaitable[Optional[Any]]]] = None,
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

        get_fn = getter or self.bot_get
        profiles = await database.get_user_profiles_map(unique_ids)
        missing = [uid for uid in unique_ids if uid not in profiles][:15]
        if missing and cfg.get("token") and self._http_getter():
            fetched: List[Dict[str, Any]] = []
            for uid in missing:
                user_data = await get_fn(f"/users/{uid:d}", cfg, ttl=300)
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

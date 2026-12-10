import asyncio
import json
import secrets
import time
from typing import Any, Dict, Optional

from db.core import _get_connection


def _get_kv_sync(key: str) -> Optional[str]:
    with _get_connection() as conn:
        row = conn.execute("SELECT value FROM bot_kv WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None


async def get_kv(key: str) -> Optional[str]:
    return await asyncio.to_thread(_get_kv_sync, key)


def _set_kv_sync(key: str, value: str):
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO bot_kv (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (key, value, time.time()),
        )
        conn.commit()


async def set_kv(key: str, value: str):
    await asyncio.to_thread(_set_kv_sync, key, value)


def _create_web_session_sync(payload: Dict[str, Any], ttl_seconds: int = 86400 * 7) -> str:
    sid = secrets.token_urlsafe(32)
    now = time.time()
    expires_at = now + ttl_seconds
    p_json = json.dumps(payload, separators=(",", ":"))
    with _get_connection() as conn:
        conn.execute("DELETE FROM web_sessions WHERE expires_at <= ?", (now,))
        conn.execute(
            "INSERT INTO web_sessions (sid, payload_json, expires_at) VALUES (?, ?, ?)",
            (sid, p_json, expires_at),
        )
        conn.commit()
    return sid


async def create_web_session(payload: Dict[str, Any], ttl_seconds: int = 86400 * 7) -> str:
    return await asyncio.to_thread(_create_web_session_sync, payload, ttl_seconds)


def _get_web_session_sync(sid: str) -> Optional[Dict[str, Any]]:
    if not sid:
        return None
    now = time.time()
    with _get_connection() as conn:
        row = conn.execute(
            "SELECT payload_json, expires_at FROM web_sessions WHERE sid = ?",
            (sid,),
        ).fetchone()
        if not row:
            return None
        if float(row["expires_at"]) <= now:
            conn.execute("DELETE FROM web_sessions WHERE sid = ?", (sid,))
            conn.commit()
            return None
        try:
            data = json.loads(row["payload_json"])
            return data if isinstance(data, dict) else None
        except Exception:
            return None


async def get_web_session(sid: str) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_web_session_sync, sid)


def _delete_web_session_sync(sid: str):
    if not sid:
        return
    with _get_connection() as conn:
        conn.execute("DELETE FROM web_sessions WHERE sid = ?", (sid,))
        conn.commit()


async def delete_web_session(sid: str):
    await asyncio.to_thread(_delete_web_session_sync, sid)

import contextlib
import os
import sqlite3
import sys
import threading
import time
from typing import Any, Dict, Tuple

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB_DIR = os.path.join(ROOT_DIR, "data")
DEFAULT_DB_PATH = os.path.join(DEFAULT_DB_DIR, "bot.db")


class _ConfigTTLCache:
    """Thread-safe bounded TTL cache for hot per-guild SQLite configuration reads."""

    def __init__(self, ttl_seconds: float = 10.0, maxsize: int = 4096):
        self._ttl = ttl_seconds
        self._maxsize = maxsize
        self._lock = threading.Lock()
        self._store: Dict[Tuple[Any, ...], Tuple[float, Any]] = {}
        self.hits = 0
        self.misses = 0

    def get(self, key: Tuple[Any, ...]) -> Tuple[bool, Any]:
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is not None:
                expires_at, val = entry
                if now < expires_at:
                    self.hits += 1
                    return True, val
                self._store.pop(key, None)
            self.misses += 1
            return False, None

    def set(self, key: Tuple[Any, ...], value: Any):
        now = time.monotonic()
        with self._lock:
            if len(self._store) >= self._maxsize:
                expired = [k for k, (exp, _) in self._store.items() if now >= exp]
                for k in expired:
                    self._store.pop(k, None)
                if len(self._store) >= self._maxsize:
                    self._store.clear()
            self._store[key] = (now + self._ttl, value)

    def invalidate_guild(self, guild_id: int):
        with self._lock:
            stale = [k for k in self._store if len(k) >= 2 and k[1] == guild_id]
            for k in stale:
                self._store.pop(k, None)

    def clear(self):
        with self._lock:
            self._store.clear()


_CONFIG_CACHE = _ConfigTTLCache(ttl_seconds=10.0, maxsize=4096)


def resolve_db_paths() -> Tuple[str, str]:
    """Resolve active SQLite paths, honoring dynamic overrides on the database module (e.g. unit tests)."""
    db_mod = sys.modules.get("database")
    if db_mod is not None:
        return getattr(db_mod, "DB_DIR", DEFAULT_DB_DIR), getattr(db_mod, "DB_PATH", DEFAULT_DB_PATH)
    return DEFAULT_DB_DIR, DEFAULT_DB_PATH


@contextlib.contextmanager
def _get_connection():
    """Open an isolated SQLite connection with busy timeout and guaranteed cleanup."""
    db_dir, db_path = resolve_db_paths()
    os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=20.0)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000;")
        yield conn
        conn.commit()
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def clear_caches():
    """Clear all in-memory database read-through caches."""
    _CONFIG_CACHE.clear()


def get_cache_stats() -> Dict[str, int]:
    """Return read-through cache hit/miss/size metrics for observability."""
    with _CONFIG_CACHE._lock:
        return {
            "hits": _CONFIG_CACHE.hits,
            "misses": _CONFIG_CACHE.misses,
            "entries": len(_CONFIG_CACHE._store),
        }


def get_db_file_size() -> int:
    """Return the active SQLite database file size in bytes (0 if not created yet)."""
    _, db_path = resolve_db_paths()
    try:
        return int(os.path.getsize(db_path))
    except OSError:
        return 0

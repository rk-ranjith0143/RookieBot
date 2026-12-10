import os
import json
import time
import sqlite3
import asyncio
import secrets
import threading
import contextlib
from typing import Dict, Any, Optional, Tuple, List

DB_DIR = os.path.join(os.path.dirname(__file__), "data")
DB_PATH = os.path.join(DB_DIR, "bot.db")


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
                # Evict expired entries first; clear only if still full.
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


def clear_caches():
    """Clear all in-memory database read-through caches (e.g., on DB reset or tests)."""
    _CONFIG_CACHE.clear()


def get_cache_stats() -> Dict[str, int]:
    """Return read-through cache hit/miss/size metrics for observability."""
    with _CONFIG_CACHE._lock:
        return {
            "hits": _CONFIG_CACHE.hits,
            "misses": _CONFIG_CACHE.misses,
            "entries": len(_CONFIG_CACHE._store),
        }


@contextlib.contextmanager
def _get_connection():
    """Open an isolated SQLite connection with busy timeout and guaranteed cleanup."""
    os.makedirs(DB_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=20.0)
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


def init_db_sync():
    """Create necessary database tables and perform migrations."""
    with _get_connection() as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS guild_settings (
                guild_id INTEGER PRIMARY KEY,
                is_premium INTEGER DEFAULT 0,
                premium_expires_at TEXT DEFAULT NULL,
                anti_invite INTEGER DEFAULT 1,
                anti_spam INTEGER DEFAULT 1,
                anti_mass_mention INTEGER DEFAULT 1,
                anti_word_filter INTEGER DEFAULT 1,
                anti_raid INTEGER DEFAULT 1,
                welcome_channel_id INTEGER DEFAULT NULL,
                leave_channel_id INTEGER DEFAULT NULL,
                welcome_message TEXT DEFAULT NULL,
                leave_message TEXT DEFAULT NULL,
                mod_log_channel_id INTEGER DEFAULT NULL,
                ticket_category_id INTEGER DEFAULT NULL,
                ticket_support_role_id INTEGER DEFAULT NULL,
                ticket_transcript_channel_id INTEGER DEFAULT NULL,
                suggestion_channel_id INTEGER DEFAULT NULL
            )
            """
        )

        # Safe schema column migrations for existing databases
        migration_queries = (
            "ALTER TABLE guild_settings ADD COLUMN mod_log_channel_id INTEGER DEFAULT NULL",
            "ALTER TABLE guild_settings ADD COLUMN ticket_category_id INTEGER DEFAULT NULL",
            "ALTER TABLE guild_settings ADD COLUMN ticket_support_role_id INTEGER DEFAULT NULL",
            "ALTER TABLE guild_settings ADD COLUMN ticket_transcript_channel_id INTEGER DEFAULT NULL",
            "ALTER TABLE guild_settings ADD COLUMN leave_channel_id INTEGER DEFAULT NULL",
            "ALTER TABLE guild_settings ADD COLUMN welcome_message INTEGER DEFAULT NULL",
            "ALTER TABLE guild_settings ADD COLUMN leave_message INTEGER DEFAULT NULL",
            "ALTER TABLE guild_settings ADD COLUMN suggestion_channel_id INTEGER DEFAULT NULL",
            "ALTER TABLE guild_settings ADD COLUMN anti_word_filter INTEGER DEFAULT 1",
            "ALTER TABLE guild_settings ADD COLUMN anti_raid INTEGER DEFAULT 1",
        )
        for stmt in migration_queries:
            try:
                conn.execute(stmt)
            except sqlite3.OperationalError:
                pass

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_levels (
                guild_id INTEGER,
                user_id INTEGER,
                xp INTEGER DEFAULT 0,
                level INTEGER DEFAULT 1,
                last_xp_time REAL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_afk (
                guild_id INTEGER,
                user_id INTEGER,
                reason TEXT,
                afk_since REAL,
                PRIMARY KEY (guild_id, user_id)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                channel_id INTEGER,
                message TEXT,
                remind_at REAL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_economy (
                guild_id INTEGER,
                user_id INTEGER,
                balance INTEGER DEFAULT 100,
                last_daily REAL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sticky_messages (
                channel_id INTEGER PRIMARY KEY,
                message_content TEXT,
                last_message_id INTEGER DEFAULT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS starboard_settings (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER,
                threshold INTEGER DEFAULT 3,
                is_enabled INTEGER DEFAULT 1
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS starboard_messages (
                original_message_id INTEGER PRIMARY KEY,
                starboard_message_id INTEGER,
                channel_id INTEGER,
                guild_id INTEGER,
                star_count INTEGER DEFAULT 0
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS suggestions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                channel_id INTEGER,
                message_id INTEGER,
                author_id INTEGER,
                content TEXT,
                status TEXT DEFAULT 'pending',
                response TEXT DEFAULT NULL,
                upvotes INTEGER DEFAULT 0,
                downvotes INTEGER DEFAULT 0,
                created_at REAL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS suggestion_votes (
                suggestion_id INTEGER,
                user_id INTEGER,
                vote_type INTEGER,
                PRIMARY KEY (suggestion_id, user_id)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS guild_tags (
                guild_id INTEGER,
                tag_name TEXT,
                content TEXT,
                author_id INTEGER,
                uses INTEGER DEFAULT 0,
                created_at REAL,
                PRIMARY KEY (guild_id, tag_name)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS server_stats_channels (
                guild_id INTEGER,
                stat_type TEXT,
                channel_id INTEGER,
                format_string TEXT,
                PRIMARY KEY (guild_id, stat_type)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS premium_keys (
                key_code TEXT PRIMARY KEY,
                duration_days INTEGER,
                created_at REAL,
                is_redeemed INTEGER DEFAULT 0,
                redeemed_by_guild_id INTEGER DEFAULT NULL,
                redeemed_by_user_id INTEGER DEFAULT NULL,
                redeemed_at REAL DEFAULT NULL,
                note TEXT DEFAULT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS autoroles (
                guild_id INTEGER PRIMARY KEY,
                member_role_id INTEGER DEFAULT NULL,
                bot_role_id INTEGER DEFAULT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS autoresponders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                trigger_phrase TEXT,
                response_text TEXT,
                is_exact INTEGER DEFAULT 0
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS level_roles (
                guild_id INTEGER,
                level INTEGER,
                role_id INTEGER,
                PRIMARY KEY (guild_id, level)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS infractions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                user_id INTEGER,
                moderator_id INTEGER,
                action_type TEXT DEFAULT 'warn',
                reason TEXT,
                created_at REAL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS verification_settings (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER,
                role_id INTEGER,
                message_id INTEGER DEFAULT NULL,
                is_enabled INTEGER DEFAULT 1
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS temp_vc_settings (
                guild_id INTEGER PRIMARY KEY,
                master_channel_id INTEGER,
                category_id INTEGER DEFAULT NULL,
                is_enabled INTEGER DEFAULT 1
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS temp_vc_channels (
                channel_id INTEGER PRIMARY KEY,
                guild_id INTEGER,
                owner_id INTEGER,
                created_at REAL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS economy_shop (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                item_name TEXT,
                description TEXT,
                price INTEGER,
                role_id INTEGER DEFAULT NULL,
                created_at REAL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_inventory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                user_id INTEGER,
                item_id INTEGER,
                item_name TEXT,
                role_id INTEGER DEFAULT NULL,
                purchased_at REAL
            )
            """
        )

        try:
            conn.execute("ALTER TABLE user_economy ADD COLUMN last_work REAL DEFAULT 0")
        except sqlite3.OperationalError:
            pass

        try:
            conn.execute("ALTER TABLE user_economy ADD COLUMN last_rob REAL DEFAULT 0")
        except sqlite3.OperationalError:
            pass

        try:
            conn.execute("ALTER TABLE user_economy ADD COLUMN daily_streak INTEGER DEFAULT 0")
        except sqlite3.OperationalError:
            pass

        try:
            conn.execute("ALTER TABLE sticky_messages ADD COLUMN guild_id INTEGER DEFAULT NULL")
        except sqlite3.OperationalError:
            pass

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaways (
                message_id INTEGER PRIMARY KEY,
                guild_id INTEGER,
                channel_id INTEGER,
                host_id INTEGER,
                prize TEXT,
                winners_count INTEGER DEFAULT 1,
                ends_at REAL,
                is_ended INTEGER DEFAULT 0,
                created_at REAL,
                required_role_id INTEGER DEFAULT NULL
            )
            """
        )

        try:
            conn.execute("ALTER TABLE giveaways ADD COLUMN required_role_id INTEGER DEFAULT NULL")
        except sqlite3.OperationalError:
            pass

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ignored_channels (
                guild_id INTEGER,
                channel_id INTEGER,
                scope TEXT,
                PRIMARY KEY (guild_id, channel_id, scope)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS automod_badwords (
                guild_id INTEGER,
                word TEXT,
                added_by INTEGER,
                created_at REAL,
                PRIMARY KEY (guild_id, word)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS birthday_settings (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER,
                role_id INTEGER DEFAULT NULL,
                is_enabled INTEGER DEFAULT 1
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_birthdays (
                guild_id INTEGER,
                user_id INTEGER,
                month INTEGER,
                day INTEGER,
                last_celebrated_year INTEGER DEFAULT 0,
                PRIMARY KEY (guild_id, user_id)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS invite_stats (
                guild_id INTEGER,
                inviter_id INTEGER,
                regular_count INTEGER DEFAULT 0,
                leaves_count INTEGER DEFAULT 0,
                bonus_count INTEGER DEFAULT 0,
                PRIMARY KEY (guild_id, inviter_id)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS invited_members (
                guild_id INTEGER,
                member_id INTEGER,
                inviter_id INTEGER,
                invite_code TEXT,
                joined_at REAL,
                PRIMARY KEY (guild_id, member_id)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS application_configs (
                guild_id INTEGER PRIMARY KEY,
                panel_channel_id INTEGER,
                review_channel_id INTEGER,
                accept_role_id INTEGER DEFAULT NULL,
                title TEXT,
                questions_json TEXT,
                is_enabled INTEGER DEFAULT 1
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                applicant_id INTEGER,
                review_message_id INTEGER DEFAULT NULL,
                answers_json TEXT,
                status TEXT DEFAULT 'pending',
                reviewed_by INTEGER DEFAULT NULL,
                created_at REAL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS timed_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                user_id INTEGER,
                action_type TEXT,
                role_id INTEGER DEFAULT NULL,
                moderator_id INTEGER,
                reason TEXT,
                expires_at REAL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS reaction_roles (
                guild_id INTEGER,
                channel_id INTEGER,
                message_id INTEGER,
                emoji TEXT,
                role_id INTEGER,
                PRIMARY KEY (message_id, emoji)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS scheduled_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                channel_id INTEGER,
                author_id INTEGER,
                title TEXT,
                message TEXT,
                interval_seconds INTEGER,
                next_run_at REAL,
                is_enabled INTEGER DEFAULT 1,
                daily_time TEXT DEFAULT NULL,
                timezone TEXT DEFAULT 'UTC'
            )
            """
        )

        for _sched_col in (
            "ALTER TABLE scheduled_messages ADD COLUMN daily_time TEXT DEFAULT NULL",
            "ALTER TABLE scheduled_messages ADD COLUMN timezone TEXT DEFAULT 'UTC'",
        ):
            try:
                conn.execute(_sched_col)
            except sqlite3.OperationalError:
                pass

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS counting_settings (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER,
                current_count INTEGER DEFAULT 0,
                last_user_id INTEGER DEFAULT NULL,
                high_score INTEGER DEFAULT 0,
                allow_math INTEGER DEFAULT 1
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS counting_user_stats (
                guild_id INTEGER,
                user_id INTEGER,
                correct_counts INTEGER DEFAULT 0,
                ruined_counts INTEGER DEFAULT 0,
                PRIMARY KEY (guild_id, user_id)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bot_telemetry (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                guild_count INTEGER DEFAULT 0,
                user_count INTEGER DEFAULT 0,
                command_count INTEGER DEFAULT 0,
                started_at REAL DEFAULT 0,
                updated_at REAL DEFAULT 0
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bot_guilds (
                guild_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                member_count INTEGER DEFAULT 0,
                owner_id INTEGER DEFAULT 0,
                icon_hash TEXT DEFAULT NULL,
                joined_at REAL DEFAULT 0,
                updated_at REAL DEFAULT 0
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_votes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                source TEXT DEFAULT 'topgg',
                is_weekend INTEGER DEFAULT 0,
                voted_at REAL NOT NULL,
                claimed INTEGER DEFAULT 0,
                claimed_guild_id INTEGER DEFAULT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_profiles (
                user_id INTEGER PRIMARY KEY,
                username TEXT NOT NULL,
                avatar_url TEXT DEFAULT NULL,
                updated_at REAL DEFAULT 0
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bot_kv (
                key TEXT PRIMARY KEY,
                value TEXT,
                updated_at REAL DEFAULT 0
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS web_sessions (
                sid TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                expires_at REAL NOT NULL
            )
            """
        )

        for _idx_sql in (
            "CREATE INDEX IF NOT EXISTS idx_levels_rank ON user_levels(guild_id, level DESC, xp DESC)",
            "CREATE INDEX IF NOT EXISTS idx_timed_due ON timed_actions(action_type, expires_at)",
            "CREATE INDEX IF NOT EXISTS idx_sched_due ON scheduled_messages(is_enabled, next_run_at)",
            "CREATE INDEX IF NOT EXISTS idx_inf_guild_user ON infractions(guild_id, user_id, id DESC)",
            "CREATE INDEX IF NOT EXISTS idx_ignored_lookup ON ignored_channels(guild_id, scope, channel_id)",
        ):
            conn.execute(_idx_sql)

        conn.commit()
    clear_caches()


async def init_db():
    """Async wrapper for initializing the database."""
    await asyncio.to_thread(init_db_sync)


def _get_guild_settings_sync(guild_id: int) -> Dict[str, Any]:
    cache_key = ("guild_settings", int(guild_id))
    hit, cached = _CONFIG_CACHE.get(cache_key)
    if hit:
        return dict(cached)

    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM guild_settings WHERE guild_id = ?", (guild_id,))
        row = cursor.fetchone()
        if not row:
            cursor.execute(
                """
                INSERT INTO guild_settings (guild_id, is_premium, anti_invite, anti_spam, anti_mass_mention)
                VALUES (?, 0, 1, 1, 1)
                """,
                (guild_id,),
            )
            conn.commit()
            cursor.execute("SELECT * FROM guild_settings WHERE guild_id = ?", (guild_id,))
            row = cursor.fetchone()
        data = dict(row)
        _CONFIG_CACHE.set(cache_key, data)
        return dict(data)


async def get_guild_settings(guild_id: int) -> Dict[str, Any]:
    """Retrieve settings for a specific guild, inserting default row if missing."""
    return await asyncio.to_thread(_get_guild_settings_sync, guild_id)


_GUILD_SETTING_UPDATE_QUERIES = {
    "is_premium": "UPDATE guild_settings SET is_premium = ? WHERE guild_id = ?",
    "premium_expires_at": "UPDATE guild_settings SET premium_expires_at = ? WHERE guild_id = ?",
    "anti_invite": "UPDATE guild_settings SET anti_invite = ? WHERE guild_id = ?",
    "anti_spam": "UPDATE guild_settings SET anti_spam = ? WHERE guild_id = ?",
    "anti_mass_mention": "UPDATE guild_settings SET anti_mass_mention = ? WHERE guild_id = ?",
    "anti_word_filter": "UPDATE guild_settings SET anti_word_filter = ? WHERE guild_id = ?",
    "anti_raid": "UPDATE guild_settings SET anti_raid = ? WHERE guild_id = ?",
    "welcome_channel_id": "UPDATE guild_settings SET welcome_channel_id = ? WHERE guild_id = ?",
    "leave_channel_id": "UPDATE guild_settings SET leave_channel_id = ? WHERE guild_id = ?",
    "welcome_message": "UPDATE guild_settings SET welcome_message = ? WHERE guild_id = ?",
    "leave_message": "UPDATE guild_settings SET leave_message = ? WHERE guild_id = ?",
    "mod_log_channel_id": "UPDATE guild_settings SET mod_log_channel_id = ? WHERE guild_id = ?",
    "ticket_category_id": "UPDATE guild_settings SET ticket_category_id = ? WHERE guild_id = ?",
    "ticket_support_role_id": "UPDATE guild_settings SET ticket_support_role_id = ? WHERE guild_id = ?",
    "ticket_transcript_channel_id": "UPDATE guild_settings SET ticket_transcript_channel_id = ? WHERE guild_id = ?",
    "suggestion_channel_id": "UPDATE guild_settings SET suggestion_channel_id = ? WHERE guild_id = ?",
}


def _update_guild_setting_sync(guild_id: int, key: str, value: Any):
    query = _GUILD_SETTING_UPDATE_QUERIES.get(key)
    if not query:
        raise ValueError(f"Invalid setting key: {key}")

    with _get_connection() as conn:
        _get_guild_settings_sync(guild_id)
        conn.execute(query, (value, guild_id))
        conn.commit()
    _CONFIG_CACHE.invalidate_guild(int(guild_id))


async def update_guild_setting(guild_id: int, key: str, value: Any):
    """Update a specific setting for a guild."""
    await asyncio.to_thread(_update_guild_setting_sync, guild_id, key, value)


def _is_guild_premium_sync(guild_id: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT is_premium, premium_expires_at FROM guild_settings WHERE guild_id = ?", (guild_id,))
        row = cursor.fetchone()
        if not row or not row["is_premium"]:
            return False

        expires_at = row["premium_expires_at"]
        if expires_at is not None:
            try:
                exp_ts = float(expires_at)
                if time.time() > exp_ts:
                    conn.execute("UPDATE guild_settings SET is_premium = 0 WHERE guild_id = ?", (guild_id,))
                    conn.commit()
                    return False
            except ValueError:
                pass
        return True


async def is_guild_premium(guild_id: int) -> bool:
    """Check if a guild currently has active premium tier."""
    return await asyncio.to_thread(_is_guild_premium_sync, guild_id)


# ---------------------------------------------------------------------------
# Leveling / XP System Database Operations
# ---------------------------------------------------------------------------

def _add_user_xp_sync(
    guild_id: int,
    user_id: int,
    amount: int,
    cooldown_seconds: float = 60.0,
) -> Tuple[bool, int, int]:
    now = time.time()
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT xp, level, last_xp_time FROM user_levels WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        row = cursor.fetchone()

        if not row:
            xp = amount
            level = 1
            leveled_up = False
            while xp >= level * 100:
                xp -= level * 100
                level += 1
                leveled_up = True
            cursor.execute(
                "INSERT INTO user_levels (guild_id, user_id, xp, level, last_xp_time) VALUES (?, ?, ?, ?, ?)",
                (guild_id, user_id, xp, level, now),
            )
            conn.commit()
            return leveled_up, level, xp

        xp, level, last_time = row["xp"], row["level"], row["last_xp_time"]

        if now - last_time < cooldown_seconds:
            return False, level, xp

        xp += amount
        leveled_up = False
        while xp >= level * 100:
            xp -= level * 100
            level += 1
            leveled_up = True

        cursor.execute(
            "UPDATE user_levels SET xp = ?, level = ?, last_xp_time = ? WHERE guild_id = ? AND user_id = ?",
            (xp, level, now, guild_id, user_id),
        )
        conn.commit()
        return leveled_up, level, xp


async def add_user_xp(
    guild_id: int,
    user_id: int,
    amount: int,
    cooldown_seconds: float = 60.0,
) -> Tuple[bool, int, int]:
    return await asyncio.to_thread(_add_user_xp_sync, guild_id, user_id, amount, cooldown_seconds)


def _normalize_xp_to_level(total_xp: int) -> Tuple[int, int]:
    """Convert non-negative cumulative XP into (level, remaining_xp_in_level)."""
    remaining = max(0, int(total_xp))
    level = 1
    while remaining >= level * 100:
        remaining -= level * 100
        level += 1
    return level, remaining


def _cumulative_xp(level: int, xp: int) -> int:
    """Convert (level, current_xp) to cumulative XP using sum(1..level-1)*100 + xp."""
    lvl = max(1, int(level))
    rem = max(0, int(xp))
    prior = sum(i * 100 for i in range(1, lvl))
    return prior + rem


def _upsert_user_xp_conn(conn: sqlite3.Connection, guild_id: int, user_id: int, total_xp: int) -> Tuple[int, int]:
    level, xp = _normalize_xp_to_level(total_xp)
    now = time.time()
    # Omitting last_xp_time on conflict preserves the member's existing chat XP cooldown.
    conn.execute(
        """
        INSERT INTO user_levels (guild_id, user_id, xp, level, last_xp_time)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(guild_id, user_id) DO UPDATE SET
            xp = excluded.xp,
            level = excluded.level
        """,
        (guild_id, user_id, xp, level, now),
    )
    return level, xp


def _set_user_xp_sync(guild_id: int, user_id: int, total_xp: int) -> Tuple[int, int]:
    with _get_connection() as conn:
        level, xp = _upsert_user_xp_conn(conn, guild_id, user_id, total_xp)
        conn.commit()
    return level, xp


async def set_user_xp(guild_id: int, user_id: int, total_xp: int) -> Tuple[int, int]:
    return await asyncio.to_thread(_set_user_xp_sync, guild_id, user_id, total_xp)


def _adjust_user_xp_sync(guild_id: int, user_id: int, delta: int) -> Tuple[int, int]:
    with _get_connection() as conn:
        # Upgrade to a write lock upfront so concurrent chat/voice XP ticks serialize cleanly.
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute(
            "SELECT xp, level FROM user_levels WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        row = cursor.fetchone()
        current_total = _cumulative_xp(row["level"], row["xp"]) if row else 0
        level, xp = _upsert_user_xp_conn(conn, guild_id, user_id, max(0, current_total + int(delta)))
        conn.commit()
        return level, xp


async def adjust_user_xp(guild_id: int, user_id: int, delta: int) -> Tuple[int, int]:
    return await asyncio.to_thread(_adjust_user_xp_sync, guild_id, user_id, delta)


def _reset_user_xp_sync(guild_id: int, user_id: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM user_levels WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        conn.commit()
        return cursor.rowcount > 0


async def reset_user_xp(guild_id: int, user_id: int) -> bool:
    return await asyncio.to_thread(_reset_user_xp_sync, guild_id, user_id)


def _get_user_level_data_sync(guild_id: int, user_id: int) -> Tuple[int, int, int, int]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT xp, level FROM user_levels WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        row = cursor.fetchone()
        if not row:
            return 1, 1, 0, 100

        user_xp = row["xp"]
        user_level = row["level"]

        cursor.execute(
            """
            SELECT COUNT(*) + 1 AS rank FROM user_levels
            WHERE guild_id = ? AND (level > ? OR (level = ? AND xp > ?))
            """,
            (guild_id, user_level, user_level, user_xp),
        )
        rank = cursor.fetchone()["rank"]
        xp_needed = user_level * 100
        return rank, user_level, user_xp, xp_needed


async def get_user_level_data(guild_id: int, user_id: int) -> Tuple[int, int, int, int]:
    return await asyncio.to_thread(_get_user_level_data_sync, guild_id, user_id)


def _get_top_leaderboard_sync(guild_id: int, limit: int = 10) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT user_id, level, xp FROM user_levels
            WHERE guild_id = ?
            ORDER BY level DESC, xp DESC
            LIMIT ?
            """,
            (guild_id, limit),
        )
        return [dict(r) for r in cursor.fetchall()]


async def get_top_leaderboard(guild_id: int, limit: int = 10) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_top_leaderboard_sync, guild_id, limit)


# ---------------------------------------------------------------------------
# AFK System Database Operations
# ---------------------------------------------------------------------------

def _set_user_afk_sync(guild_id: int, user_id: int, reason: str = "AFK"):
    now = time.time()
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO user_afk (guild_id, user_id, reason, afk_since)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET reason = excluded.reason, afk_since = excluded.afk_since
            """,
            (guild_id, user_id, reason, now),
        )
        conn.commit()


async def set_user_afk(guild_id: int, user_id: int, reason: str = "AFK"):
    await asyncio.to_thread(_set_user_afk_sync, guild_id, user_id, reason)


def _get_user_afk_sync(guild_id: int, user_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT reason, afk_since FROM user_afk WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_user_afk(guild_id: int, user_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_user_afk_sync, guild_id, user_id)


def _remove_user_afk_sync(guild_id: int, user_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT reason, afk_since FROM user_afk WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        row = cursor.fetchone()
        if row:
            conn.execute(
                "DELETE FROM user_afk WHERE guild_id = ? AND user_id = ?",
                (guild_id, user_id),
            )
            conn.commit()
            return dict(row)
        return None


async def remove_user_afk(guild_id: int, user_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_remove_user_afk_sync, guild_id, user_id)


# ---------------------------------------------------------------------------
# Reminders Database Operations
# ---------------------------------------------------------------------------

def _add_reminder_sync(user_id: int, channel_id: int, message: str, remind_at: float) -> int:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO reminders (user_id, channel_id, message, remind_at) VALUES (?, ?, ?, ?)",
            (user_id, channel_id, message, remind_at),
        )
        conn.commit()
        return cursor.lastrowid


async def add_reminder(user_id: int, channel_id: int, message: str, remind_at: float) -> int:
    return await asyncio.to_thread(_add_reminder_sync, user_id, channel_id, message, remind_at)


def _get_due_reminders_sync(now: float) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, user_id, channel_id, message, remind_at FROM reminders WHERE remind_at <= ?",
            (now,),
        )
        return [dict(r) for r in cursor.fetchall()]


async def get_due_reminders(now: float) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_due_reminders_sync, now)


def _delete_reminder_sync(reminder_id: int):
    with _get_connection() as conn:
        conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
        conn.commit()


async def delete_reminder(reminder_id: int):
    await asyncio.to_thread(_delete_reminder_sync, reminder_id)


def _get_user_reminders_sync(user_id: int) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        rows = conn.execute(
            "SELECT id, user_id, channel_id, message, remind_at FROM reminders WHERE user_id = ? ORDER BY remind_at ASC",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]


async def get_user_reminders(user_id: int) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_user_reminders_sync, user_id)


def _delete_user_reminder_sync(user_id: int, reminder_id: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM reminders WHERE id = ? AND user_id = ?", (reminder_id, user_id))
        conn.commit()
        return cursor.rowcount > 0


async def delete_user_reminder(user_id: int, reminder_id: int) -> bool:
    return await asyncio.to_thread(_delete_user_reminder_sync, user_id, reminder_id)


# ---------------------------------------------------------------------------
# Economy Database Operations
# ---------------------------------------------------------------------------

def _get_user_balance_sync(guild_id: int, user_id: int) -> int:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT balance FROM user_economy WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        row = cursor.fetchone()
        if not row:
            conn.execute(
                "INSERT INTO user_economy (guild_id, user_id, balance, last_daily) VALUES (?, ?, 100, 0)",
                (guild_id, user_id),
            )
            conn.commit()
            return 100
        return row["balance"]


async def get_user_balance(guild_id: int, user_id: int) -> int:
    return await asyncio.to_thread(_get_user_balance_sync, guild_id, user_id)


def _update_user_balance_sync(guild_id: int, user_id: int, delta: int) -> int:
    with _get_connection() as conn:
        current = _get_user_balance_sync(guild_id, user_id)
        new_balance = max(0, current + delta)
        conn.execute(
            "UPDATE user_economy SET balance = ? WHERE guild_id = ? AND user_id = ?",
            (new_balance, guild_id, user_id),
        )
        conn.commit()
        return new_balance


async def update_user_balance(guild_id: int, user_id: int, delta: int) -> int:
    return await asyncio.to_thread(_update_user_balance_sync, guild_id, user_id, delta)


def _claim_daily_with_streak_sync(
    guild_id: int,
    user_id: int,
    reward: int = 200,
    streak_step: int = 25,
    max_bonus: int = 150,
    cooldown_seconds: float = 86400.0,
) -> Tuple[bool, int, float, int, int]:
    """Claim daily reward with streak bonus: +25 coins per consecutive day (up to +150), resets after 48h."""
    now = time.time()
    with _get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute(
            "SELECT balance, last_daily, COALESCE(daily_streak, 0) AS daily_streak FROM user_economy WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        row = cursor.fetchone()
        if not row:
            conn.execute(
                "INSERT INTO user_economy (guild_id, user_id, balance, last_daily, daily_streak) VALUES (?, ?, ?, ?, 1)",
                (guild_id, user_id, 100 + reward, now),
            )
            conn.commit()
            return True, 100 + reward, 0.0, 1, 0

        balance = row["balance"]
        last_daily = row["last_daily"] or 0.0
        prev_streak = int(row["daily_streak"] or 0)
        time_passed = now - last_daily
        if time_passed < cooldown_seconds:
            remaining = cooldown_seconds - time_passed
            return False, balance, remaining, prev_streak, 0

        # Increment streak when claimed within 48h window (2 * cooldown), else reset to Day 1
        if last_daily > 0 and time_passed <= (cooldown_seconds * 2.0):
            new_streak = prev_streak + 1
        else:
            new_streak = 1

        bonus = min(max_bonus, max(0, (new_streak - 1) * streak_step))
        new_balance = balance + reward + bonus
        conn.execute(
            "UPDATE user_economy SET balance = ?, last_daily = ?, daily_streak = ? WHERE guild_id = ? AND user_id = ?",
            (new_balance, now, new_streak, guild_id, user_id),
        )
        conn.commit()
        return True, new_balance, 0.0, new_streak, bonus


async def claim_daily_with_streak(
    guild_id: int,
    user_id: int,
    reward: int = 200,
    streak_step: int = 25,
    max_bonus: int = 150,
    cooldown_seconds: float = 86400.0,
) -> Tuple[bool, int, float, int, int]:
    return await asyncio.to_thread(
        _claim_daily_with_streak_sync, guild_id, user_id, reward, streak_step, max_bonus, cooldown_seconds
    )


def _claim_daily_sync(
    guild_id: int,
    user_id: int,
    reward: int = 200,
    cooldown_seconds: float = 86400.0,
) -> Tuple[bool, int, float]:
    claimed, new_balance, remaining, _, _ = _claim_daily_with_streak_sync(
        guild_id, user_id, reward=reward, streak_step=0, max_bonus=0, cooldown_seconds=cooldown_seconds
    )
    return claimed, new_balance, remaining


async def claim_daily(
    guild_id: int,
    user_id: int,
    reward: int = 200,
    cooldown_seconds: float = 86400.0,
) -> Tuple[bool, int, float]:
    return await asyncio.to_thread(_claim_daily_sync, guild_id, user_id, reward, cooldown_seconds)


# ---------------------------------------------------------------------------
# Sticky Messages Database Operations
# ---------------------------------------------------------------------------

def _set_sticky_message_sync(channel_id: int, content: str, guild_id: Optional[int] = None):
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO sticky_messages (channel_id, guild_id, message_content, last_message_id)
            VALUES (?, ?, ?, NULL)
            ON CONFLICT(channel_id) DO UPDATE SET
                message_content = excluded.message_content,
                guild_id = COALESCE(excluded.guild_id, sticky_messages.guild_id)
            """,
            (channel_id, guild_id, content),
        )
        conn.commit()


async def set_sticky_message(channel_id: int, content: str, guild_id: Optional[int] = None):
    await asyncio.to_thread(_set_sticky_message_sync, channel_id, content, guild_id)


def _get_sticky_message_sync(channel_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT channel_id, message_content, last_message_id FROM sticky_messages WHERE channel_id = ?",
            (channel_id,),
        )
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_sticky_message(channel_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_sticky_message_sync, channel_id)


def _update_sticky_last_id_sync(channel_id: int, last_id: Optional[int]):
    with _get_connection() as conn:
        conn.execute(
            "UPDATE sticky_messages SET last_message_id = ? WHERE channel_id = ?",
            (last_id, channel_id),
        )
        conn.commit()


async def update_sticky_last_id(channel_id: int, last_id: Optional[int]):
    await asyncio.to_thread(_update_sticky_last_id_sync, channel_id, last_id)


def _delete_sticky_message_sync(channel_id: int):
    with _get_connection() as conn:
        conn.execute("DELETE FROM sticky_messages WHERE channel_id = ?", (channel_id,))
        conn.commit()


async def delete_sticky_message(channel_id: int):
    await asyncio.to_thread(_delete_sticky_message_sync, channel_id)


# ---------------------------------------------------------------------------
# Starboard Database Operations
# ---------------------------------------------------------------------------

def _set_starboard_settings_sync(guild_id: int, channel_id: int, threshold: int = 3, is_enabled: int = 1):
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO starboard_settings (guild_id, channel_id, threshold, is_enabled)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                threshold = excluded.threshold,
                is_enabled = excluded.is_enabled
            """,
            (guild_id, channel_id, threshold, is_enabled),
        )
        conn.commit()


async def set_starboard_settings(guild_id: int, channel_id: int, threshold: int = 3, is_enabled: int = 1):
    await asyncio.to_thread(_set_starboard_settings_sync, guild_id, channel_id, threshold, is_enabled)


def _get_starboard_settings_sync(guild_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM starboard_settings WHERE guild_id = ?", (guild_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_starboard_settings(guild_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_starboard_settings_sync, guild_id)


def _disable_starboard_sync(guild_id: int):
    with _get_connection() as conn:
        conn.execute("UPDATE starboard_settings SET is_enabled = 0 WHERE guild_id = ?", (guild_id,))
        conn.commit()


async def disable_starboard(guild_id: int):
    await asyncio.to_thread(_disable_starboard_sync, guild_id)


def _get_starboard_message_sync(original_message_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM starboard_messages WHERE original_message_id = ?", (original_message_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_starboard_message(original_message_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_starboard_message_sync, original_message_id)


def _save_starboard_message_sync(
    original_message_id: int,
    starboard_message_id: int,
    channel_id: int,
    guild_id: int,
    star_count: int,
):
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO starboard_messages (original_message_id, starboard_message_id, channel_id, guild_id, star_count)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(original_message_id) DO UPDATE SET
                starboard_message_id = excluded.starboard_message_id,
                star_count = excluded.star_count
            """,
            (original_message_id, starboard_message_id, channel_id, guild_id, star_count),
        )
        conn.commit()


async def save_starboard_message(
    original_message_id: int,
    starboard_message_id: int,
    channel_id: int,
    guild_id: int,
    star_count: int,
):
    await asyncio.to_thread(
        _save_starboard_message_sync,
        original_message_id,
        starboard_message_id,
        channel_id,
        guild_id,
        star_count,
    )


def _update_starboard_count_sync(original_message_id: int, star_count: int):
    with _get_connection() as conn:
        conn.execute(
            "UPDATE starboard_messages SET star_count = ? WHERE original_message_id = ?",
            (star_count, original_message_id),
        )
        conn.commit()


async def update_starboard_count(original_message_id: int, star_count: int):
    await asyncio.to_thread(_update_starboard_count_sync, original_message_id, star_count)


def _delete_starboard_message_sync(original_message_id: int):
    with _get_connection() as conn:
        conn.execute("DELETE FROM starboard_messages WHERE original_message_id = ?", (original_message_id,))
        conn.commit()


async def delete_starboard_message(original_message_id: int):
    await asyncio.to_thread(_delete_starboard_message_sync, original_message_id)


# ---------------------------------------------------------------------------
# Suggestions Database Operations
# ---------------------------------------------------------------------------

def _create_suggestion_sync(guild_id: int, channel_id: int, message_id: int, author_id: int, content: str) -> int:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO suggestions (guild_id, channel_id, message_id, author_id, content, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'pending', ?)
            """,
            (guild_id, channel_id, message_id, author_id, content, time.time()),
        )
        conn.commit()
        return cursor.lastrowid


async def create_suggestion(guild_id: int, channel_id: int, message_id: int, author_id: int, content: str) -> int:
    return await asyncio.to_thread(_create_suggestion_sync, guild_id, channel_id, message_id, author_id, content)


def _get_suggestion_sync(suggestion_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM suggestions WHERE id = ?", (suggestion_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_suggestion(suggestion_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_suggestion_sync, suggestion_id)


def _get_suggestion_by_message_sync(message_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM suggestions WHERE message_id = ?", (message_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_suggestion_by_message(message_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_suggestion_by_message_sync, message_id)


def _update_suggestion_status_sync(suggestion_id: int, status: str, response: Optional[str] = None):
    with _get_connection() as conn:
        conn.execute(
            "UPDATE suggestions SET status = ?, response = ? WHERE id = ?",
            (status, response, suggestion_id),
        )
        conn.commit()


async def update_suggestion_status(suggestion_id: int, status: str, response: Optional[str] = None):
    await asyncio.to_thread(_update_suggestion_status_sync, suggestion_id, status, response)


def _vote_suggestion_sync(suggestion_id: int, user_id: int, vote_type: int) -> Tuple[bool, int, int]:
    """Record or toggle an upvote (+1) or downvote (-1). Returns (has_voted, upvotes, downvotes)."""
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT vote_type FROM suggestion_votes WHERE suggestion_id = ? AND user_id = ?",
            (suggestion_id, user_id),
        )
        existing = cursor.fetchone()
        if existing and existing["vote_type"] == vote_type:
            # User clicked the same vote again: remove it (toggle off)
            conn.execute(
                "DELETE FROM suggestion_votes WHERE suggestion_id = ? AND user_id = ?",
                (suggestion_id, user_id),
            )
        else:
            # Insert or replace user vote
            conn.execute(
                """
                INSERT INTO suggestion_votes (suggestion_id, user_id, vote_type)
                VALUES (?, ?, ?)
                ON CONFLICT(suggestion_id, user_id) DO UPDATE SET vote_type = excluded.vote_type
                """,
                (suggestion_id, user_id, vote_type),
            )

        # Recalculate upvotes and downvotes
        cursor.execute("SELECT COUNT(*) FROM suggestion_votes WHERE suggestion_id = ? AND vote_type = 1", (suggestion_id,))
        upvotes = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM suggestion_votes WHERE suggestion_id = ? AND vote_type = -1", (suggestion_id,))
        downvotes = cursor.fetchone()[0]

        conn.execute(
            "UPDATE suggestions SET upvotes = ?, downvotes = ? WHERE id = ?",
            (upvotes, downvotes, suggestion_id),
        )
        conn.commit()
        return True, upvotes, downvotes


async def vote_suggestion(suggestion_id: int, user_id: int, vote_type: int) -> Tuple[bool, int, int]:
    return await asyncio.to_thread(_vote_suggestion_sync, suggestion_id, user_id, vote_type)


# ---------------------------------------------------------------------------
# Custom Tags / Auto-FAQ Database Operations
# ---------------------------------------------------------------------------

def _create_tag_sync(guild_id: int, tag_name: str, content: str, author_id: int) -> bool:
    tag_name = tag_name.lower().strip()
    with _get_connection() as conn:
        try:
            conn.execute(
                """
                INSERT INTO guild_tags (guild_id, tag_name, content, author_id, uses, created_at)
                VALUES (?, ?, ?, ?, 0, ?)
                """,
                (guild_id, tag_name, content, author_id, time.time()),
            )
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False


async def create_tag(guild_id: int, tag_name: str, content: str, author_id: int) -> bool:
    return await asyncio.to_thread(_create_tag_sync, guild_id, tag_name, content, author_id)


def _get_tag_sync(guild_id: int, tag_name: str, increment_uses: bool = True) -> Optional[Dict[str, Any]]:
    tag_name = tag_name.lower().strip()
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM guild_tags WHERE guild_id = ? AND tag_name = ?",
            (guild_id, tag_name),
        )
        row = cursor.fetchone()
        if not row:
            return None
        res = dict(row)
        if increment_uses:
            conn.execute(
                "UPDATE guild_tags SET uses = uses + 1 WHERE guild_id = ? AND tag_name = ?",
                (guild_id, tag_name),
            )
            conn.commit()
            res["uses"] += 1
        return res


async def get_tag(guild_id: int, tag_name: str, increment_uses: bool = True) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_tag_sync, guild_id, tag_name, increment_uses)


def _delete_tag_sync(guild_id: int, tag_name: str) -> bool:
    tag_name = tag_name.lower().strip()
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM guild_tags WHERE guild_id = ? AND tag_name = ?",
            (guild_id, tag_name),
        )
        conn.commit()
        return cursor.rowcount > 0


async def delete_tag(guild_id: int, tag_name: str) -> bool:
    return await asyncio.to_thread(_delete_tag_sync, guild_id, tag_name)


def _list_tags_sync(guild_id: int) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT tag_name, author_id, uses, created_at FROM guild_tags WHERE guild_id = ? ORDER BY tag_name ASC",
            (guild_id,),
        )
        return [dict(row) for row in cursor.fetchall()]


async def list_tags(guild_id: int) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_list_tags_sync, guild_id)


def _search_tags_sync(guild_id: int, query: str, limit: int = 25) -> List[str]:
    query = f"%{query.lower().strip()}%"
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT tag_name FROM guild_tags WHERE guild_id = ? AND tag_name LIKE ? ORDER BY uses DESC LIMIT ?",
            (guild_id, query, limit),
        )
        return [row["tag_name"] for row in cursor.fetchall()]


async def search_tags(guild_id: int, query: str, limit: int = 25) -> List[str]:
    return await asyncio.to_thread(_search_tags_sync, guild_id, query, limit)


# ---------------------------------------------------------------------------
# Server Stats Channels Database Operations
# ---------------------------------------------------------------------------

def _set_server_stat_channel_sync(guild_id: int, stat_type: str, channel_id: int, format_string: str):
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO server_stats_channels (guild_id, stat_type, channel_id, format_string)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id, stat_type) DO UPDATE SET
                channel_id = excluded.channel_id,
                format_string = excluded.format_string
            """,
            (guild_id, stat_type, channel_id, format_string),
        )
        conn.commit()


async def set_server_stat_channel(guild_id: int, stat_type: str, channel_id: int, format_string: str):
    await asyncio.to_thread(_set_server_stat_channel_sync, guild_id, stat_type, channel_id, format_string)


def _get_server_stat_channels_sync(guild_id: int) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM server_stats_channels WHERE guild_id = ?", (guild_id,))
        return [dict(row) for row in cursor.fetchall()]


async def get_server_stat_channels(guild_id: int) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_server_stat_channels_sync, guild_id)


def _remove_server_stat_channels_sync(guild_id: int):
    with _get_connection() as conn:
        conn.execute("DELETE FROM server_stats_channels WHERE guild_id = ?", (guild_id,))
        conn.commit()


async def remove_server_stat_channels(guild_id: int):
    await asyncio.to_thread(_remove_server_stat_channels_sync, guild_id)


# ---------------------------------------------------------------------------
# Premium Licensing & Monetization Database Operations
# ---------------------------------------------------------------------------

def _generate_key_string() -> str:
    parts = [secrets.token_hex(2).upper() for _ in range(3)]
    return f"PREM-{parts[0]}-{parts[1]}-{parts[2]}"


def _create_premium_key_sync(duration_days: int = 30, note: Optional[str] = None) -> str:
    key_code = _generate_key_string()
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO premium_keys (key_code, duration_days, created_at, is_redeemed, note)
            VALUES (?, ?, ?, 0, ?)
            """,
            (key_code, duration_days, time.time(), note),
        )
        conn.commit()
    return key_code


async def create_premium_key(duration_days: int = 30, note: Optional[str] = None) -> str:
    return await asyncio.to_thread(_create_premium_key_sync, duration_days, note)


def _redeem_premium_key_sync(key_code: str, guild_id: int, user_id: int) -> Tuple[bool, str, Optional[float]]:
    key_code = key_code.strip().upper()
    now = time.time()
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM premium_keys WHERE key_code = ?", (key_code,))
        row = cursor.fetchone()
        if not row:
            return False, "❌ Invalid license key. Please check the key and try again.", None
        if row["is_redeemed"]:
            return False, "❌ This license key has already been redeemed.", None

        duration_days = row["duration_days"]

        # Check existing guild subscription
        cursor.execute("SELECT is_premium, premium_expires_at FROM guild_settings WHERE guild_id = ?", (guild_id,))
        guild_row = cursor.fetchone()

        base_time = now
        if guild_row and guild_row["is_premium"] and guild_row["premium_expires_at"]:
            try:
                current_exp = float(guild_row["premium_expires_at"])
                if current_exp > now:
                    base_time = current_exp  # Extend existing active subscription
            except ValueError:
                pass

        if duration_days == -1:
            new_expiry = None
            expiry_str = None
        else:
            new_expiry = base_time + (duration_days * 86400)
            expiry_str = str(new_expiry)

        # Mark key redeemed
        conn.execute(
            """
            UPDATE premium_keys
            SET is_redeemed = 1, redeemed_by_guild_id = ?, redeemed_by_user_id = ?, redeemed_at = ?
            WHERE key_code = ?
            """,
            (guild_id, user_id, now, key_code),
        )

        # Ensure guild settings exist and update
        cursor.execute("SELECT guild_id FROM guild_settings WHERE guild_id = ?", (guild_id,))
        if not cursor.fetchone():
            conn.execute(
                """
                INSERT INTO guild_settings (guild_id, is_premium, premium_expires_at, anti_invite, anti_spam, anti_mass_mention)
                VALUES (?, 1, ?, 1, 1, 1)
                """,
                (guild_id, expiry_str),
            )
        else:
            conn.execute(
                "UPDATE guild_settings SET is_premium = 1, premium_expires_at = ? WHERE guild_id = ?",
                (expiry_str, guild_id),
            )
        conn.commit()
        _CONFIG_CACHE.invalidate_guild(int(guild_id))
        return True, "✅ License redeemed successfully! Premium perks unlocked.", new_expiry


async def redeem_premium_key(key_code: str, guild_id: int, user_id: int) -> Tuple[bool, str, Optional[float]]:
    return await asyncio.to_thread(_redeem_premium_key_sync, key_code, guild_id, user_id)


def _revoke_guild_premium_sync(guild_id: int):
    with _get_connection() as conn:
        conn.execute(
            "UPDATE guild_settings SET is_premium = 0, premium_expires_at = NULL WHERE guild_id = ?",
            (guild_id,),
        )
        conn.commit()
    _CONFIG_CACHE.invalidate_guild(int(guild_id))


async def revoke_guild_premium(guild_id: int):
    await asyncio.to_thread(_revoke_guild_premium_sync, guild_id)


def _activate_guild_premium_sync(guild_id: int, expires_at: Optional[float] = None):
    expiry_str = str(expires_at) if expires_at is not None else None
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO guild_settings (guild_id, is_premium, premium_expires_at)
            VALUES (?, 1, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                is_premium = 1,
                premium_expires_at = excluded.premium_expires_at
            """,
            (int(guild_id), expiry_str),
        )
        conn.commit()
    _CONFIG_CACHE.invalidate_guild(int(guild_id))


async def activate_guild_premium(guild_id: int, expires_at: Optional[float] = None):
    await asyncio.to_thread(_activate_guild_premium_sync, guild_id, expires_at)


def _get_guild_premium_details_sync(guild_id: int) -> Dict[str, Any]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT is_premium, premium_expires_at FROM guild_settings WHERE guild_id = ?", (guild_id,))
        row = cursor.fetchone()
        if not row or not row["is_premium"]:
            return {"is_premium": False, "expires_at": None, "days_remaining": 0, "is_lifetime": False}

        expires_at = row["premium_expires_at"]
        if expires_at is None:
            return {"is_premium": True, "expires_at": None, "days_remaining": None, "is_lifetime": True}

        try:
            exp_ts = float(expires_at)
            now = time.time()
            if now > exp_ts:
                conn.execute("UPDATE guild_settings SET is_premium = 0 WHERE guild_id = ?", (guild_id,))
                conn.commit()
                return {"is_premium": False, "expires_at": None, "days_remaining": 0, "is_lifetime": False}
            days_left = max(0, int((exp_ts - now) // 86400))
            return {"is_premium": True, "expires_at": exp_ts, "days_remaining": days_left, "is_lifetime": False}
        except ValueError:
            return {"is_premium": True, "expires_at": None, "days_remaining": None, "is_lifetime": True}


async def get_guild_premium_details(guild_id: int) -> Dict[str, Any]:
    return await asyncio.to_thread(_get_guild_premium_details_sync, guild_id)


def _list_premium_keys_sync(limit: int = 50) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT key_code, duration_days, created_at, is_redeemed, redeemed_by_guild_id, note
            FROM premium_keys
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        )
        return [dict(row) for row in cursor.fetchall()]


async def list_premium_keys(limit: int = 50) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_list_premium_keys_sync, limit)


def _check_and_expire_premium_guilds_sync() -> List[int]:
    now = time.time()
    expired_guild_ids = []
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT guild_id, premium_expires_at FROM guild_settings WHERE is_premium = 1 AND premium_expires_at IS NOT NULL")
        for row in cursor.fetchall():
            try:
                exp_ts = float(row["premium_expires_at"])
                if now > exp_ts:
                    expired_guild_ids.append(row["guild_id"])
            except ValueError:
                pass

        if expired_guild_ids:
            placeholders = ",".join("?" for _ in expired_guild_ids)
            conn.execute(
                f"UPDATE guild_settings SET is_premium = 0 WHERE guild_id IN ({placeholders})",
                expired_guild_ids,
            )
            conn.commit()
            for gid in expired_guild_ids:
                _CONFIG_CACHE.invalidate_guild(int(gid))
    return expired_guild_ids


async def check_and_expire_premium_guilds() -> List[int]:
    return await asyncio.to_thread(_check_and_expire_premium_guilds_sync)


def _get_guild_tag_count_sync(guild_id: int) -> int:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM guild_tags WHERE guild_id = ?", (guild_id,))
        return cursor.fetchone()[0]


async def get_guild_tag_count(guild_id: int) -> int:
    return await asyncio.to_thread(_get_guild_tag_count_sync, guild_id)


def _get_guild_sticky_count_sync(guild_id: int) -> int:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM sticky_messages WHERE guild_id = ?", (guild_id,))
        return cursor.fetchone()[0]


async def get_guild_sticky_count(guild_id: int) -> int:
    return await asyncio.to_thread(_get_guild_sticky_count_sync, guild_id)


# ---------------------------------------------------------------------------
# Auto-Role Database Operations
# ---------------------------------------------------------------------------

def _set_autoroles_sync(guild_id: int, member_role_id: Optional[int], bot_role_id: Optional[int]):
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO autoroles (guild_id, member_role_id, bot_role_id)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                member_role_id = COALESCE(excluded.member_role_id, autoroles.member_role_id),
                bot_role_id = COALESCE(excluded.bot_role_id, autoroles.bot_role_id)
            """,
            (guild_id, member_role_id, bot_role_id),
        )
        conn.commit()


async def set_autoroles(guild_id: int, member_role_id: Optional[int] = None, bot_role_id: Optional[int] = None):
    await asyncio.to_thread(_set_autoroles_sync, guild_id, member_role_id, bot_role_id)


def _get_autoroles_sync(guild_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM autoroles WHERE guild_id = ?", (guild_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_autoroles(guild_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_autoroles_sync, guild_id)


def _remove_autoroles_sync(guild_id: int):
    with _get_connection() as conn:
        conn.execute("DELETE FROM autoroles WHERE guild_id = ?", (guild_id,))
        conn.commit()


async def remove_autoroles(guild_id: int):
    await asyncio.to_thread(_remove_autoroles_sync, guild_id)


# ---------------------------------------------------------------------------
# Auto-Responder Database Operations
# ---------------------------------------------------------------------------

def _add_autoresponder_sync(guild_id: int, trigger: str, response: str, is_exact: int = 0) -> int:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO autoresponders (guild_id, trigger_phrase, response_text, is_exact)
            VALUES (?, ?, ?, ?)
            """,
            (guild_id, trigger.strip().lower(), response.strip(), is_exact),
        )
        conn.commit()
        _CONFIG_CACHE.invalidate_guild(int(guild_id))
        return cursor.lastrowid


async def add_autoresponder(guild_id: int, trigger: str, response: str, is_exact: int = 0) -> int:
    return await asyncio.to_thread(_add_autoresponder_sync, guild_id, trigger, response, is_exact)


def _get_autoresponders_sync(guild_id: int) -> List[Dict[str, Any]]:
    cache_key = ("autoresponders", int(guild_id))
    hit, cached = _CONFIG_CACHE.get(cache_key)
    if hit:
        return [dict(r) for r in cached]
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM autoresponders WHERE guild_id = ? ORDER BY id ASC",
            (guild_id,),
        )
        rows = [dict(row) for row in cursor.fetchall()]
        _CONFIG_CACHE.set(cache_key, rows)
        return [dict(r) for r in rows]


async def get_autoresponders(guild_id: int) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_autoresponders_sync, guild_id)


def _delete_autoresponder_sync(guild_id: int, responder_id: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM autoresponders WHERE guild_id = ? AND id = ?",
            (guild_id, responder_id),
        )
        conn.commit()
        _CONFIG_CACHE.invalidate_guild(int(guild_id))
        return cursor.rowcount > 0


async def delete_autoresponder(guild_id: int, responder_id: int) -> bool:
    return await asyncio.to_thread(_delete_autoresponder_sync, guild_id, responder_id)


# ---------------------------------------------------------------------------
# Level-Up Role Rewards Database Operations
# ---------------------------------------------------------------------------

def _add_level_role_sync(guild_id: int, level: int, role_id: int):
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO level_roles (guild_id, level, role_id)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id, level) DO UPDATE SET role_id = excluded.role_id
            """,
            (guild_id, level, role_id),
        )
        conn.commit()


async def add_level_role(guild_id: int, level: int, role_id: int):
    await asyncio.to_thread(_add_level_role_sync, guild_id, level, role_id)


def _get_level_roles_sync(guild_id: int) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT level, role_id FROM level_roles WHERE guild_id = ? ORDER BY level ASC",
            (guild_id,),
        )
        return [dict(row) for row in cursor.fetchall()]


async def get_level_roles(guild_id: int) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_level_roles_sync, guild_id)


def _remove_level_role_sync(guild_id: int, level: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM level_roles WHERE guild_id = ? AND level = ?",
            (guild_id, level),
        )
        conn.commit()
        return cursor.rowcount > 0


async def remove_level_role(guild_id: int, level: int) -> bool:
    return await asyncio.to_thread(_remove_level_role_sync, guild_id, level)


# ---------------------------------------------------------------------------
# Infractions & Warnings Database Operations
# ---------------------------------------------------------------------------

def _add_infraction_sync(
    guild_id: int,
    user_id: int,
    moderator_id: int,
    action_type: str = "warn",
    reason: str = "No reason provided",
) -> int:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO infractions (guild_id, user_id, moderator_id, action_type, reason, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (guild_id, user_id, moderator_id, action_type, reason, time.time()),
        )
        conn.commit()
        return cursor.lastrowid


async def add_infraction(
    guild_id: int,
    user_id: int,
    moderator_id: int,
    action_type: str = "warn",
    reason: str = "No reason provided",
) -> int:
    return await asyncio.to_thread(
        _add_infraction_sync, guild_id, user_id, moderator_id, action_type, reason
    )


def _get_user_infractions_sync(guild_id: int, user_id: int) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, guild_id, user_id, moderator_id, action_type, reason, created_at
            FROM infractions
            WHERE guild_id = ? AND user_id = ?
            ORDER BY id ASC
            """,
            (guild_id, user_id),
        )
        return [dict(row) for row in cursor.fetchall()]


async def get_user_infractions(guild_id: int, user_id: int) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_user_infractions_sync, guild_id, user_id)


def _get_guild_infractions_sync(
    guild_id: int, user_id: Optional[int] = None, limit: int = 15
) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        if user_id is not None:
            cursor.execute(
                """
                SELECT id, guild_id, user_id, moderator_id, action_type, reason, created_at
                FROM infractions
                WHERE guild_id = ? AND user_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (int(guild_id), int(user_id), int(limit)),
            )
        else:
            cursor.execute(
                """
                SELECT id, guild_id, user_id, moderator_id, action_type, reason, created_at
                FROM infractions
                WHERE guild_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (int(guild_id), int(limit)),
            )
        return [dict(row) for row in cursor.fetchall()]


async def get_guild_infractions(
    guild_id: int, user_id: Optional[int] = None, limit: int = 15
) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_guild_infractions_sync, guild_id, user_id, limit)


def _get_infraction_by_id_sync(guild_id: int, infraction_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        row = conn.execute(
            """
            SELECT id, guild_id, user_id, moderator_id, action_type, reason, created_at
            FROM infractions
            WHERE guild_id = ? AND id = ?
            """,
            (int(guild_id), int(infraction_id)),
        ).fetchone()
        return dict(row) if row else None


async def get_infraction_by_id(guild_id: int, infraction_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_infraction_by_id_sync, guild_id, infraction_id)


def _get_user_warning_count_sync(guild_id: int, user_id: int) -> int:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT COUNT(*) FROM infractions WHERE guild_id = ? AND user_id = ? AND action_type = 'warn'",
            (guild_id, user_id),
        )
        row = cursor.fetchone()
        return row[0] if row else 0


async def get_user_warning_count(guild_id: int, user_id: int) -> int:
    return await asyncio.to_thread(_get_user_warning_count_sync, guild_id, user_id)


def _delete_infraction_sync(guild_id: int, infraction_id: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM infractions WHERE guild_id = ? AND id = ?",
            (guild_id, infraction_id),
        )
        conn.commit()
        return cursor.rowcount > 0


async def delete_infraction(guild_id: int, infraction_id: int) -> bool:
    return await asyncio.to_thread(_delete_infraction_sync, guild_id, infraction_id)


def _clear_user_infractions_sync(guild_id: int, user_id: int) -> int:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM infractions WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        conn.commit()
        return cursor.rowcount


async def clear_user_infractions(guild_id: int, user_id: int) -> int:
    return await asyncio.to_thread(_clear_user_infractions_sync, guild_id, user_id)


# ---------------------------------------------------------------------------
# Verification Gate Database Operations
# ---------------------------------------------------------------------------

def _set_verification_settings_sync(
    guild_id: int, channel_id: int, role_id: int, message_id: Optional[int] = None
):
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO verification_settings (guild_id, channel_id, role_id, message_id, is_enabled)
            VALUES (?, ?, ?, ?, 1)
            ON CONFLICT(guild_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                role_id = excluded.role_id,
                message_id = excluded.message_id,
                is_enabled = 1
            """,
            (guild_id, channel_id, role_id, message_id),
        )
        conn.commit()


async def set_verification_settings(
    guild_id: int, channel_id: int, role_id: int, message_id: Optional[int] = None
):
    await asyncio.to_thread(
        _set_verification_settings_sync, guild_id, channel_id, role_id, message_id
    )


def _get_verification_settings_sync(guild_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT guild_id, channel_id, role_id, message_id, is_enabled FROM verification_settings WHERE guild_id = ?",
            (guild_id,),
        )
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_verification_settings(guild_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_verification_settings_sync, guild_id)


def _disable_verification_sync(guild_id: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE verification_settings SET is_enabled = 0 WHERE guild_id = ?",
            (guild_id,),
        )
        conn.commit()
        return cursor.rowcount > 0


async def disable_verification(guild_id: int) -> bool:
    return await asyncio.to_thread(_disable_verification_sync, guild_id)


# ---------------------------------------------------------------------------
# Join-to-Create Temporary Voice Channels Database Operations
# ---------------------------------------------------------------------------

def _set_temp_vc_settings_sync(
    guild_id: int, master_channel_id: int, category_id: Optional[int] = None
):
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO temp_vc_settings (guild_id, master_channel_id, category_id, is_enabled)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(guild_id) DO UPDATE SET
                master_channel_id = excluded.master_channel_id,
                category_id = excluded.category_id,
                is_enabled = 1
            """,
            (guild_id, master_channel_id, category_id),
        )
        conn.commit()


async def set_temp_vc_settings(
    guild_id: int, master_channel_id: int, category_id: Optional[int] = None
):
    await asyncio.to_thread(
        _set_temp_vc_settings_sync, guild_id, master_channel_id, category_id
    )


def _get_temp_vc_settings_sync(guild_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT guild_id, master_channel_id, category_id, is_enabled FROM temp_vc_settings WHERE guild_id = ?",
            (guild_id,),
        )
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_temp_vc_settings(guild_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_temp_vc_settings_sync, guild_id)


def _disable_temp_vc_sync(guild_id: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE temp_vc_settings SET is_enabled = 0 WHERE guild_id = ?",
            (guild_id,),
        )
        conn.commit()
        return cursor.rowcount > 0


async def disable_temp_vc(guild_id: int) -> bool:
    return await asyncio.to_thread(_disable_temp_vc_sync, guild_id)


def _add_temp_channel_sync(channel_id: int, guild_id: int, owner_id: int):
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO temp_vc_channels (channel_id, guild_id, owner_id, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (channel_id, guild_id, owner_id, time.time()),
        )
        conn.commit()


async def add_temp_channel(channel_id: int, guild_id: int, owner_id: int):
    await asyncio.to_thread(_add_temp_channel_sync, channel_id, guild_id, owner_id)


def _get_temp_channel_sync(channel_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT channel_id, guild_id, owner_id, created_at FROM temp_vc_channels WHERE channel_id = ?",
            (channel_id,),
        )
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_temp_channel(channel_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_temp_channel_sync, channel_id)


def _delete_temp_channel_sync(channel_id: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM temp_vc_channels WHERE channel_id = ?", (channel_id,))
        conn.commit()
        return cursor.rowcount > 0


async def delete_temp_channel(channel_id: int) -> bool:
    return await asyncio.to_thread(_delete_temp_channel_sync, channel_id)


# ---------------------------------------------------------------------------
# Economy Shop, Inventory & Work Database Operations
# ---------------------------------------------------------------------------

def _add_shop_item_sync(
    guild_id: int, item_name: str, price: int, description: str = "", role_id: Optional[int] = None
) -> int:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO economy_shop (guild_id, item_name, description, price, role_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (guild_id, item_name, description, price, role_id, time.time()),
        )
        conn.commit()
        return cursor.lastrowid


async def add_shop_item(
    guild_id: int, item_name: str, price: int, description: str = "", role_id: Optional[int] = None
) -> int:
    return await asyncio.to_thread(
        _add_shop_item_sync, guild_id, item_name, price, description, role_id
    )


def _get_shop_items_sync(guild_id: int) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, guild_id, item_name, description, price, role_id, created_at FROM economy_shop WHERE guild_id = ? ORDER BY price ASC",
            (guild_id,),
        )
        return [dict(row) for row in cursor.fetchall()]


async def get_shop_items(guild_id: int) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_shop_items_sync, guild_id)


def _get_shop_item_sync(guild_id: int, item_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, guild_id, item_name, description, price, role_id, created_at FROM economy_shop WHERE guild_id = ? AND id = ?",
            (guild_id, item_id),
        )
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_shop_item(guild_id: int, item_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_shop_item_sync, guild_id, item_id)


def _delete_shop_item_sync(guild_id: int, item_id: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM economy_shop WHERE guild_id = ? AND id = ?",
            (guild_id, item_id),
        )
        conn.commit()
        return cursor.rowcount > 0


async def delete_shop_item(guild_id: int, item_id: int) -> bool:
    return await asyncio.to_thread(_delete_shop_item_sync, guild_id, item_id)


def _buy_shop_item_sync(
    guild_id: int, user_id: int, item_id: int
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, guild_id, item_name, description, price, role_id FROM economy_shop WHERE guild_id = ? AND id = ?",
            (guild_id, item_id),
        )
        item_row = cursor.fetchone()
        if not item_row:
            return False, "❌ Item not found in this server's shop.", None

        item = dict(item_row)
        price = item["price"]

        cursor.execute(
            "SELECT balance FROM user_economy WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        bal_row = cursor.fetchone()
        current_balance = bal_row[0] if bal_row else 100

        if current_balance < price:
            return (
                False,
                f"❌ Insufficient funds! You need **{price:,} Coins**, but only have **{current_balance:,} Coins**.",
                None,
            )

        # Deduct balance
        conn.execute(
            """
            INSERT INTO user_economy (guild_id, user_id, balance, last_daily)
            VALUES (?, ?, ?, 0)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET balance = balance - excluded.balance
            """,
            (guild_id, user_id, price),
        )

        # Insert into inventory
        cursor.execute(
            """
            INSERT INTO user_inventory (guild_id, user_id, item_id, item_name, role_id, purchased_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (guild_id, user_id, item["id"], item["item_name"], item.get("role_id"), time.time()),
        )
        conn.commit()
        return True, f"✅ Successfully purchased **{item['item_name']}** for **{price:,} Coins**!", item


async def buy_shop_item(
    guild_id: int, user_id: int, item_id: int
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    return await asyncio.to_thread(_buy_shop_item_sync, guild_id, user_id, item_id)


def _get_user_inventory_sync(guild_id: int, user_id: int) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, guild_id, user_id, item_id, item_name, role_id, purchased_at
            FROM user_inventory
            WHERE guild_id = ? AND user_id = ?
            ORDER BY id DESC
            """,
            (guild_id, user_id),
        )
        return [dict(row) for row in cursor.fetchall()]


async def get_user_inventory(guild_id: int, user_id: int) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_user_inventory_sync, guild_id, user_id)


def _claim_work_sync(
    guild_id: int,
    user_id: int,
    min_reward: int = 50,
    max_reward: int = 150,
    cooldown_seconds: float = 3600.0,
) -> Tuple[bool, int, int, float]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT balance, last_work FROM user_economy WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        row = cursor.fetchone()
        now = time.time()

        if row:
            balance = row["balance"]
            last_work = row["last_work"] if "last_work" in row.keys() and row["last_work"] is not None else 0.0
            elapsed = now - last_work
            if elapsed < cooldown_seconds:
                return False, 0, balance, cooldown_seconds - elapsed
        else:
            balance = 100

        import random
        earned = random.randint(min_reward, max_reward)
        new_balance = balance + earned

        conn.execute(
            """
            INSERT INTO user_economy (guild_id, user_id, balance, last_daily, last_work)
            VALUES (?, ?, ?, 0, ?)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET balance = balance + excluded.balance, last_work = excluded.last_work
            """,
            (guild_id, user_id, earned, now),
        )
        conn.commit()
        return True, earned, new_balance, 0.0


async def claim_work(
    guild_id: int,
    user_id: int,
    min_reward: int = 50,
    max_reward: int = 150,
    cooldown_seconds: float = 3600.0,
) -> Tuple[bool, int, int, float]:
    return await asyncio.to_thread(
        _claim_work_sync, guild_id, user_id, min_reward, max_reward, cooldown_seconds
    )


# ---------------------------------------------------------------------------
# Persistent Giveaways Database Operations
# ---------------------------------------------------------------------------

def _create_giveaway_sync(
    message_id: int,
    guild_id: int,
    channel_id: int,
    host_id: int,
    prize: str,
    winners_count: int,
    ends_at: float,
    required_role_id: Optional[int] = None,
):
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO giveaways (
                message_id, guild_id, channel_id, host_id, prize, winners_count, ends_at, is_ended, created_at, required_role_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (message_id, guild_id, channel_id, host_id, prize, winners_count, ends_at, time.time(), required_role_id),
        )
        conn.commit()


async def create_giveaway(
    message_id: int,
    guild_id: int,
    channel_id: int,
    host_id: int,
    prize: str,
    winners_count: int,
    ends_at: float,
    required_role_id: Optional[int] = None,
):
    await asyncio.to_thread(
        _create_giveaway_sync,
        message_id,
        guild_id,
        channel_id,
        host_id,
        prize,
        winners_count,
        ends_at,
        required_role_id,
    )


def _get_giveaway_sync(message_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM giveaways WHERE message_id = ?",
            (message_id,),
        )
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_giveaway(message_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_giveaway_sync, message_id)


def _get_due_giveaways_sync(now: float) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM giveaways WHERE is_ended = 0 AND ends_at <= ?",
            (now,),
        )
        return [dict(row) for row in cursor.fetchall()]


async def get_due_giveaways(now: float) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_due_giveaways_sync, now)


def _get_active_giveaways_sync(guild_id: int) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM giveaways WHERE guild_id = ? AND is_ended = 0 ORDER BY ends_at ASC",
            (guild_id,),
        )
        return [dict(row) for row in cursor.fetchall()]


async def get_active_giveaways(guild_id: int) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_active_giveaways_sync, guild_id)


def _mark_giveaway_ended_sync(message_id: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE giveaways SET is_ended = 1 WHERE message_id = ?",
            (message_id,),
        )
        conn.commit()
        return cursor.rowcount > 0


async def mark_giveaway_ended(message_id: int) -> bool:
    return await asyncio.to_thread(_mark_giveaway_ended_sync, message_id)


# ---------------------------------------------------------------------------
# AutoMod Custom Word Blacklist Database Operations
# ---------------------------------------------------------------------------

def _add_bad_word_sync(guild_id: int, word: str, added_by: int) -> bool:
    clean = word.strip().lower()
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT OR IGNORE INTO automod_badwords (guild_id, word, added_by, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (guild_id, clean, added_by, time.time()),
        )
        conn.commit()
        _CONFIG_CACHE.invalidate_guild(int(guild_id))
        return cursor.rowcount > 0


async def add_bad_word(guild_id: int, word: str, added_by: int) -> bool:
    return await asyncio.to_thread(_add_bad_word_sync, guild_id, word, added_by)


def _remove_bad_word_sync(guild_id: int, word: str) -> bool:
    clean = word.strip().lower()
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM automod_badwords WHERE guild_id = ? AND word = ?",
            (guild_id, clean),
        )
        conn.commit()
        _CONFIG_CACHE.invalidate_guild(int(guild_id))
        return cursor.rowcount > 0


async def remove_bad_word(guild_id: int, word: str) -> bool:
    return await asyncio.to_thread(_remove_bad_word_sync, guild_id, word)


def _get_bad_words_sync(guild_id: int) -> List[str]:
    cache_key = ("bad_words", int(guild_id))
    hit, cached = _CONFIG_CACHE.get(cache_key)
    if hit:
        return list(cached)
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT word FROM automod_badwords WHERE guild_id = ? ORDER BY word ASC",
            (guild_id,),
        )
        words = [row["word"] for row in cursor.fetchall()]
        _CONFIG_CACHE.set(cache_key, words)
        return list(words)


async def get_bad_words(guild_id: int) -> List[str]:
    return await asyncio.to_thread(_get_bad_words_sync, guild_id)


# ---------------------------------------------------------------------------
# Economy Leaderboard & Heist (Rob) Database Operations
# ---------------------------------------------------------------------------

def _get_top_balances_sync(guild_id: int, limit: int = 10) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT user_id, balance FROM user_economy
            WHERE guild_id = ?
            ORDER BY balance DESC
            LIMIT ?
            """,
            (guild_id, limit),
        )
        return [dict(row) for row in cursor.fetchall()]


async def get_top_balances(guild_id: int, limit: int = 10) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_top_balances_sync, guild_id, limit)


def _attempt_rob_sync(
    guild_id: int,
    robber_id: int,
    target_id: int,
    cooldown_seconds: float = 1800.0,
) -> Tuple[bool, bool, int, int, int, float, Optional[str]]:
    """Attempt a heist on another member.

    Returns (allowed, success, amount, robber_new_bal, target_new_bal, remaining_sec, reason).
    """
    import random
    now = time.time()
    with _get_connection() as conn:
        cursor = conn.cursor()

        robber_bal = _get_user_balance_sync(guild_id, robber_id)
        cursor.execute(
            "SELECT last_rob FROM user_economy WHERE guild_id = ? AND user_id = ?",
            (guild_id, robber_id),
        )
        r_row = cursor.fetchone()
        last_rob = r_row["last_rob"] if r_row and "last_rob" in r_row.keys() and r_row["last_rob"] is not None else 0.0
        elapsed = now - last_rob
        if elapsed < cooldown_seconds:
            return False, False, 0, robber_bal, 0, cooldown_seconds - elapsed, "cooldown"

        target_bal = _get_user_balance_sync(guild_id, target_id)
        if target_bal < 50:
            return False, False, 0, robber_bal, target_bal, 0.0, "poor_target"

        success = random.random() < 0.45
        if success:
            pct = random.uniform(0.15, 0.35)
            stolen = max(10, min(target_bal, int(target_bal * pct)))
            robber_new = robber_bal + stolen
            target_new = target_bal - stolen
            conn.execute(
                "UPDATE user_economy SET balance = ?, last_rob = ? WHERE guild_id = ? AND user_id = ?",
                (robber_new, now, guild_id, robber_id),
            )
            conn.execute(
                "UPDATE user_economy SET balance = ? WHERE guild_id = ? AND user_id = ?",
                (target_new, guild_id, target_id),
            )
            conn.commit()
            return True, True, stolen, robber_new, target_new, 0.0, None
        else:
            fine = min(robber_bal, 50)
            robber_new = max(0, robber_bal - fine)
            conn.execute(
                "UPDATE user_economy SET balance = ?, last_rob = ? WHERE guild_id = ? AND user_id = ?",
                (robber_new, now, guild_id, robber_id),
            )
            conn.commit()
            return True, False, fine, robber_new, target_bal, 0.0, None


async def attempt_rob(
    guild_id: int,
    robber_id: int,
    target_id: int,
    cooldown_seconds: float = 1800.0,
) -> Tuple[bool, bool, int, int, int, float, Optional[str]]:
    return await asyncio.to_thread(
        _attempt_rob_sync, guild_id, robber_id, target_id, cooldown_seconds
    )


# ---------------------------------------------------------------------------
# Birthdays & Auto-Celebration Database Operations
# ---------------------------------------------------------------------------

def _set_birthday_settings_sync(guild_id: int, channel_id: int, role_id: Optional[int] = None):
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO birthday_settings (guild_id, channel_id, role_id, is_enabled)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(guild_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                role_id = excluded.role_id,
                is_enabled = 1
            """,
            (guild_id, channel_id, role_id),
        )
        conn.commit()


async def set_birthday_settings(guild_id: int, channel_id: int, role_id: Optional[int] = None):
    await asyncio.to_thread(_set_birthday_settings_sync, guild_id, channel_id, role_id)


def _get_birthday_settings_sync(guild_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT guild_id, channel_id, role_id, is_enabled FROM birthday_settings WHERE guild_id = ?",
            (guild_id,),
        )
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_birthday_settings(guild_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_birthday_settings_sync, guild_id)


def _disable_birthday_settings_sync(guild_id: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE birthday_settings SET is_enabled = 0 WHERE guild_id = ?",
            (guild_id,),
        )
        conn.commit()
        return cursor.rowcount > 0


async def disable_birthday_settings(guild_id: int) -> bool:
    return await asyncio.to_thread(_disable_birthday_settings_sync, guild_id)


def _set_user_birthday_sync(guild_id: int, user_id: int, month: int, day: int):
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO user_birthdays (guild_id, user_id, month, day, last_celebrated_year)
            VALUES (?, ?, ?, ?, 0)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET
                month = excluded.month,
                day = excluded.day
            """,
            (guild_id, user_id, month, day),
        )
        conn.commit()


async def set_user_birthday(guild_id: int, user_id: int, month: int, day: int):
    await asyncio.to_thread(_set_user_birthday_sync, guild_id, user_id, month, day)


def _get_user_birthday_sync(guild_id: int, user_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT guild_id, user_id, month, day, last_celebrated_year FROM user_birthdays WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_user_birthday(guild_id: int, user_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_user_birthday_sync, guild_id, user_id)


def _remove_user_birthday_sync(guild_id: int, user_id: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM user_birthdays WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        conn.commit()
        return cursor.rowcount > 0


async def remove_user_birthday(guild_id: int, user_id: int) -> bool:
    return await asyncio.to_thread(_remove_user_birthday_sync, guild_id, user_id)


def _get_guild_birthdays_sync(guild_id: int) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT user_id, month, day FROM user_birthdays WHERE guild_id = ? ORDER BY month ASC, day ASC",
            (guild_id,),
        )
        return [dict(row) for row in cursor.fetchall()]


async def get_guild_birthdays(guild_id: int) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_guild_birthdays_sync, guild_id)


def _get_due_birthdays_sync(month: int, day: int, current_year: int) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT ub.guild_id, ub.user_id, ub.month, ub.day, bs.channel_id, bs.role_id
            FROM user_birthdays ub
            JOIN birthday_settings bs ON ub.guild_id = bs.guild_id
            WHERE bs.is_enabled = 1
              AND ub.month = ?
              AND ub.day = ?
              AND ub.last_celebrated_year < ?
            """,
            (month, day, current_year),
        )
        return [dict(row) for row in cursor.fetchall()]


async def get_due_birthdays(month: int, day: int, current_year: int) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_due_birthdays_sync, month, day, current_year)


def _mark_birthday_celebrated_sync(guild_id: int, user_id: int, year: int):
    with _get_connection() as conn:
        conn.execute(
            "UPDATE user_birthdays SET last_celebrated_year = ? WHERE guild_id = ? AND user_id = ?",
            (year, guild_id, user_id),
        )
        conn.commit()


async def mark_birthday_celebrated(guild_id: int, user_id: int, year: int):
    await asyncio.to_thread(_mark_birthday_celebrated_sync, guild_id, user_id, year)


# ---------------------------------------------------------------------------
# Invite & Referral Tracking Database Operations
# ---------------------------------------------------------------------------

def _record_member_invite_sync(guild_id: int, member_id: int, inviter_id: int, invite_code: str):
    now = time.time()
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO invited_members (guild_id, member_id, inviter_id, invite_code, joined_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (guild_id, member_id, inviter_id, invite_code, now),
        )
        conn.execute(
            """
            INSERT INTO invite_stats (guild_id, inviter_id, regular_count, leaves_count, bonus_count)
            VALUES (?, ?, 1, 0, 0)
            ON CONFLICT(guild_id, inviter_id) DO UPDATE SET
                regular_count = regular_count + 1
            """,
            (guild_id, inviter_id),
        )
        conn.commit()


async def record_member_invite(guild_id: int, member_id: int, inviter_id: int, invite_code: str):
    await asyncio.to_thread(_record_member_invite_sync, guild_id, member_id, inviter_id, invite_code)


def _record_invited_member_leave_sync(guild_id: int, member_id: int) -> Optional[int]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT inviter_id FROM invited_members WHERE guild_id = ? AND member_id = ?",
            (guild_id, member_id),
        )
        row = cursor.fetchone()
        if not row:
            return None

        inviter_id = row["inviter_id"]
        conn.execute(
            """
            INSERT INTO invite_stats (guild_id, inviter_id, regular_count, leaves_count, bonus_count)
            VALUES (?, ?, 0, 1, 0)
            ON CONFLICT(guild_id, inviter_id) DO UPDATE SET
                leaves_count = leaves_count + 1
            """,
            (guild_id, inviter_id),
        )
        conn.execute(
            "DELETE FROM invited_members WHERE guild_id = ? AND member_id = ?",
            (guild_id, member_id),
        )
        conn.commit()
        return inviter_id


async def record_invited_member_leave(guild_id: int, member_id: int) -> Optional[int]:
    return await asyncio.to_thread(_record_invited_member_leave_sync, guild_id, member_id)


def _adjust_bonus_invites_sync(guild_id: int, inviter_id: int, delta: int) -> int:
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO invite_stats (guild_id, inviter_id, regular_count, leaves_count, bonus_count)
            VALUES (?, ?, 0, 0, ?)
            ON CONFLICT(guild_id, inviter_id) DO UPDATE SET
                bonus_count = bonus_count + excluded.bonus_count
            """,
            (guild_id, inviter_id, delta),
        )
        conn.commit()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT regular_count, leaves_count, bonus_count FROM invite_stats WHERE guild_id = ? AND inviter_id = ?",
            (guild_id, inviter_id),
        )
        row = cursor.fetchone()
        return max(0, row["regular_count"] - row["leaves_count"] + row["bonus_count"]) if row else 0


async def adjust_bonus_invites(guild_id: int, inviter_id: int, delta: int) -> int:
    return await asyncio.to_thread(_adjust_bonus_invites_sync, guild_id, inviter_id, delta)


def _get_user_invite_stats_sync(guild_id: int, inviter_id: int) -> Dict[str, int]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT regular_count, leaves_count, bonus_count FROM invite_stats WHERE guild_id = ? AND inviter_id = ?",
            (guild_id, inviter_id),
        )
        row = cursor.fetchone()
        if not row:
            return {"regular": 0, "leaves": 0, "bonus": 0, "total": 0}
        r, l, b = row["regular_count"], row["leaves_count"], row["bonus_count"]
        return {"regular": r, "leaves": l, "bonus": b, "total": max(0, r - l + b)}


async def get_user_invite_stats(guild_id: int, inviter_id: int) -> Dict[str, int]:
    return await asyncio.to_thread(_get_user_invite_stats_sync, guild_id, inviter_id)


def _get_invite_leaderboard_sync(guild_id: int, limit: int = 10) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT inviter_id, regular_count, leaves_count, bonus_count,
                   MAX(0, regular_count - leaves_count + bonus_count) AS total
            FROM invite_stats
            WHERE guild_id = ?
            ORDER BY total DESC, regular_count DESC
            LIMIT ?
            """,
            (guild_id, limit),
        )
        return [dict(row) for row in cursor.fetchall()]


async def get_invite_leaderboard(guild_id: int, limit: int = 10) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_invite_leaderboard_sync, guild_id, limit)


def _reset_guild_invites_sync(guild_id: int):
    with _get_connection() as conn:
        conn.execute("DELETE FROM invite_stats WHERE guild_id = ?", (guild_id,))
        conn.execute("DELETE FROM invited_members WHERE guild_id = ?", (guild_id,))
        conn.commit()


async def reset_guild_invites(guild_id: int):
    await asyncio.to_thread(_reset_guild_invites_sync, guild_id)


# ---------------------------------------------------------------------------
# Staff Applications & Custom Forms Database Operations
# ---------------------------------------------------------------------------

def _set_application_config_sync(
    guild_id: int,
    panel_channel_id: int,
    review_channel_id: int,
    accept_role_id: Optional[int],
    title: str,
    questions: List[str],
):
    q_json = json.dumps(questions)
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO application_configs (
                guild_id, panel_channel_id, review_channel_id, accept_role_id, title, questions_json, is_enabled
            )
            VALUES (?, ?, ?, ?, ?, ?, 1)
            ON CONFLICT(guild_id) DO UPDATE SET
                panel_channel_id = excluded.panel_channel_id,
                review_channel_id = excluded.review_channel_id,
                accept_role_id = excluded.accept_role_id,
                title = excluded.title,
                questions_json = excluded.questions_json,
                is_enabled = 1
            """,
            (guild_id, panel_channel_id, review_channel_id, accept_role_id, title, q_json),
        )
        conn.commit()


async def set_application_config(
    guild_id: int,
    panel_channel_id: int,
    review_channel_id: int,
    accept_role_id: Optional[int],
    title: str,
    questions: List[str],
):
    await asyncio.to_thread(
        _set_application_config_sync,
        guild_id,
        panel_channel_id,
        review_channel_id,
        accept_role_id,
        title,
        questions,
    )


def _get_application_config_sync(guild_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM application_configs WHERE guild_id = ?",
            (guild_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        data = dict(row)
        data["questions"] = json.loads(data.get("questions_json") or "[]")
        return data


async def get_application_config(guild_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_application_config_sync, guild_id)


def _disable_application_config_sync(guild_id: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE application_configs SET is_enabled = 0 WHERE guild_id = ?",
            (guild_id,),
        )
        conn.commit()
        return cursor.rowcount > 0


async def disable_application_config(guild_id: int) -> bool:
    return await asyncio.to_thread(_disable_application_config_sync, guild_id)


def _create_application_sync(
    guild_id: int,
    applicant_id: int,
    answers: List[Dict[str, str]],
) -> int:
    a_json = json.dumps(answers)
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO applications (guild_id, applicant_id, answers_json, status, created_at)
            VALUES (?, ?, ?, 'pending', ?)
            """,
            (guild_id, applicant_id, a_json, time.time()),
        )
        conn.commit()
        return cursor.lastrowid


async def create_application(
    guild_id: int,
    applicant_id: int,
    answers: List[Dict[str, str]],
) -> int:
    return await asyncio.to_thread(_create_application_sync, guild_id, applicant_id, answers)


def _set_application_review_message_sync(app_id: int, message_id: int):
    with _get_connection() as conn:
        conn.execute(
            "UPDATE applications SET review_message_id = ? WHERE id = ?",
            (message_id, app_id),
        )
        conn.commit()


async def set_application_review_message(app_id: int, message_id: int):
    await asyncio.to_thread(_set_application_review_message_sync, app_id, message_id)


def _get_application_sync(app_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM applications WHERE id = ?", (app_id,))
        row = cursor.fetchone()
        if not row:
            return None
        data = dict(row)
        data["answers"] = json.loads(data.get("answers_json") or "[]")
        return data


async def get_application(app_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_application_sync, app_id)


def _get_application_by_message_sync(message_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM applications WHERE review_message_id = ?", (message_id,))
        row = cursor.fetchone()
        if not row:
            return None
        data = dict(row)
        data["answers"] = json.loads(data.get("answers_json") or "[]")
        return data


async def get_application_by_message(message_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_application_by_message_sync, message_id)


def _update_application_status_sync(app_id: int, status: str, reviewer_id: int):
    with _get_connection() as conn:
        conn.execute(
            "UPDATE applications SET status = ?, reviewed_by = ? WHERE id = ?",
            (status, reviewer_id, app_id),
        )
        conn.commit()


async def update_application_status(app_id: int, status: str, reviewer_id: int):
    await asyncio.to_thread(_update_application_status_sync, app_id, status, reviewer_id)


# ---------------------------------------------------------------------------
# Timed Punishments & Temporary Roles Database Operations
# ---------------------------------------------------------------------------

def _add_timed_action_sync(
    guild_id: int,
    user_id: int,
    action_type: str,
    expires_at: float,
    role_id: Optional[int] = None,
    moderator_id: Optional[int] = None,
    reason: str = "No reason provided",
) -> int:
    with _get_connection() as conn:
        cursor = conn.cursor()
        if role_id is None:
            cursor.execute(
                "DELETE FROM timed_actions WHERE guild_id = ? AND user_id = ? AND action_type = ? AND role_id IS NULL",
                (guild_id, user_id, action_type),
            )
        else:
            cursor.execute(
                "DELETE FROM timed_actions WHERE guild_id = ? AND user_id = ? AND action_type = ? AND role_id = ?",
                (guild_id, user_id, action_type, role_id),
            )
        cursor.execute(
            """
            INSERT INTO timed_actions (guild_id, user_id, action_type, role_id, moderator_id, reason, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (guild_id, user_id, action_type, role_id, moderator_id, reason, expires_at),
        )
        conn.commit()
        return cursor.lastrowid


async def add_timed_action(
    guild_id: int,
    user_id: int,
    action_type: str,
    expires_at: float,
    role_id: Optional[int] = None,
    moderator_id: Optional[int] = None,
    reason: str = "No reason provided",
) -> int:
    return await asyncio.to_thread(
        _add_timed_action_sync, guild_id, user_id, action_type, expires_at, role_id, moderator_id, reason
    )


def _get_due_timed_actions_sync(now: float, action_type: Optional[str] = None) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        if action_type:
            cursor.execute(
                "SELECT * FROM timed_actions WHERE action_type = ? AND expires_at <= ?",
                (action_type, now),
            )
        else:
            cursor.execute(
                "SELECT * FROM timed_actions WHERE expires_at <= ?",
                (now,),
            )
        return [dict(row) for row in cursor.fetchall()]


async def get_due_timed_actions(now: float, action_type: Optional[str] = None) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_due_timed_actions_sync, now, action_type)


def _delete_timed_action_sync(action_id: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM timed_actions WHERE id = ?", (action_id,))
        conn.commit()
        return cursor.rowcount > 0


async def delete_timed_action(action_id: int) -> bool:
    return await asyncio.to_thread(_delete_timed_action_sync, action_id)


# ---------------------------------------------------------------------------
# Classic Emoji Reaction Roles Database Operations
# ---------------------------------------------------------------------------

def _add_reaction_role_sync(guild_id: int, channel_id: int, message_id: int, emoji: str, role_id: int):
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO reaction_roles (guild_id, channel_id, message_id, emoji, role_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            (guild_id, channel_id, message_id, emoji, role_id),
        )
        conn.commit()


async def add_reaction_role(guild_id: int, channel_id: int, message_id: int, emoji: str, role_id: int):
    await asyncio.to_thread(_add_reaction_role_sync, guild_id, channel_id, message_id, emoji, role_id)


def _get_reaction_role_sync(message_id: int, emoji: str) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM reaction_roles WHERE message_id = ? AND emoji = ?",
            (message_id, emoji),
        )
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_reaction_role(message_id: int, emoji: str) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_reaction_role_sync, message_id, emoji)


def _get_reaction_roles_by_guild_sync(guild_id: int) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM reaction_roles WHERE guild_id = ? ORDER BY message_id, emoji",
            (guild_id,),
        )
        return [dict(row) for row in cursor.fetchall()]


async def get_reaction_roles_by_guild(guild_id: int) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_reaction_roles_by_guild_sync, guild_id)


def _remove_reaction_role_sync(guild_id: int, message_id: int, emoji: str) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM reaction_roles WHERE guild_id = ? AND message_id = ? AND emoji = ?",
            (guild_id, message_id, emoji),
        )
        conn.commit()
        return cursor.rowcount > 0


async def remove_reaction_role(guild_id: int, message_id: int, emoji: str) -> bool:
    return await asyncio.to_thread(_remove_reaction_role_sync, guild_id, message_id, emoji)


# ---------------------------------------------------------------------------
# Recurring Scheduled Announcements Database Operations
# ---------------------------------------------------------------------------

def _add_scheduled_message_sync(
    guild_id: int,
    channel_id: int,
    author_id: int,
    title: str,
    message: str,
    interval_seconds: int,
    next_run_at: float,
    daily_time: Optional[str] = None,
    timezone: str = "UTC",
) -> int:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO scheduled_messages (
                guild_id, channel_id, author_id, title, message,
                interval_seconds, next_run_at, is_enabled, daily_time, timezone
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                guild_id,
                channel_id,
                author_id,
                title,
                message,
                interval_seconds,
                next_run_at,
                daily_time,
                timezone or "UTC",
            ),
        )
        conn.commit()
        return cursor.lastrowid


async def add_scheduled_message(
    guild_id: int,
    channel_id: int,
    author_id: int,
    title: str,
    message: str,
    interval_seconds: int,
    next_run_at: float,
    daily_time: Optional[str] = None,
    timezone: str = "UTC",
) -> int:
    return await asyncio.to_thread(
        _add_scheduled_message_sync,
        guild_id,
        channel_id,
        author_id,
        title,
        message,
        interval_seconds,
        next_run_at,
        daily_time,
        timezone,
    )


def _get_due_scheduled_messages_sync(now: float) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM scheduled_messages WHERE is_enabled = 1 AND next_run_at <= ? ORDER BY next_run_at ASC",
            (now,),
        )
        return [dict(row) for row in cursor.fetchall()]


async def get_due_scheduled_messages(now: float) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_due_scheduled_messages_sync, now)


def _advance_scheduled_message_sync(schedule_id: int, next_run_at: float):
    with _get_connection() as conn:
        conn.execute(
            "UPDATE scheduled_messages SET next_run_at = ? WHERE id = ?",
            (next_run_at, schedule_id),
        )
        conn.commit()


async def advance_scheduled_message(schedule_id: int, next_run_at: float):
    await asyncio.to_thread(_advance_scheduled_message_sync, schedule_id, next_run_at)


def _get_guild_scheduled_messages_sync(guild_id: int) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM scheduled_messages WHERE guild_id = ? ORDER BY id ASC",
            (guild_id,),
        )
        return [dict(row) for row in cursor.fetchall()]


async def get_guild_scheduled_messages(guild_id: int) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_guild_scheduled_messages_sync, guild_id)


def _delete_scheduled_message_sync(guild_id: int, schedule_id: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM scheduled_messages WHERE guild_id = ? AND id = ?",
            (guild_id, schedule_id),
        )
        conn.commit()
        return cursor.rowcount > 0


async def delete_scheduled_message(guild_id: int, schedule_id: int) -> bool:
    return await asyncio.to_thread(_delete_scheduled_message_sync, guild_id, schedule_id)


def _toggle_scheduled_message_sync(guild_id: int, schedule_id: int, is_enabled: bool) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE scheduled_messages SET is_enabled = ? WHERE guild_id = ? AND id = ?",
            (1 if is_enabled else 0, guild_id, schedule_id),
        )
        conn.commit()
        return cursor.rowcount > 0


async def toggle_scheduled_message(guild_id: int, schedule_id: int, is_enabled: bool) -> bool:
    return await asyncio.to_thread(_toggle_scheduled_message_sync, guild_id, schedule_id, is_enabled)


# ---------------------------------------------------------------------------
# Counting Channel Minigame Database Operations
# ---------------------------------------------------------------------------

def _set_counting_channel_sync(guild_id: int, channel_id: int, allow_math: bool = True):
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO counting_settings (guild_id, channel_id, current_count, last_user_id, high_score, allow_math)
            VALUES (?, ?, 0, NULL, 0, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                allow_math = excluded.allow_math
            """,
            (guild_id, channel_id, 1 if allow_math else 0),
        )
        conn.commit()


async def set_counting_channel(guild_id: int, channel_id: int, allow_math: bool = True):
    await asyncio.to_thread(_set_counting_channel_sync, guild_id, channel_id, allow_math)


def _get_counting_settings_sync(guild_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM counting_settings WHERE guild_id = ?", (guild_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_counting_settings(guild_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_counting_settings_sync, guild_id)


def _disable_counting_channel_sync(guild_id: int) -> bool:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM counting_settings WHERE guild_id = ?", (guild_id,))
        conn.commit()
        return cursor.rowcount > 0


async def disable_counting_channel(guild_id: int) -> bool:
    return await asyncio.to_thread(_disable_counting_channel_sync, guild_id)


def _record_counting_turn_sync(guild_id: int, user_id: int, next_count: int) -> int:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT high_score FROM counting_settings WHERE guild_id = ?", (guild_id,))
        row = cursor.fetchone()
        prev_high = row["high_score"] if row else 0
        new_high = max(prev_high, next_count)
        cursor.execute(
            """
            UPDATE counting_settings
            SET current_count = ?, last_user_id = ?, high_score = ?
            WHERE guild_id = ?
            """,
            (next_count, user_id, new_high, guild_id),
        )
        cursor.execute(
            """
            INSERT INTO counting_user_stats (guild_id, user_id, correct_counts, ruined_counts)
            VALUES (?, ?, 1, 0)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET
                correct_counts = correct_counts + 1
            """,
            (guild_id, user_id),
        )
        conn.commit()
        return new_high


async def record_counting_turn(guild_id: int, user_id: int, next_count: int) -> int:
    return await asyncio.to_thread(_record_counting_turn_sync, guild_id, user_id, next_count)


def _reset_counting_streak_sync(guild_id: int, user_id: int):
    with _get_connection() as conn:
        conn.execute(
            "UPDATE counting_settings SET current_count = 0, last_user_id = NULL WHERE guild_id = ?",
            (guild_id,),
        )
        conn.execute(
            """
            INSERT INTO counting_user_stats (guild_id, user_id, correct_counts, ruined_counts)
            VALUES (?, ?, 0, 1)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET
                ruined_counts = ruined_counts + 1
            """,
            (guild_id, user_id),
        )
        conn.commit()


async def reset_counting_streak(guild_id: int, user_id: int):
    await asyncio.to_thread(_reset_counting_streak_sync, guild_id, user_id)


def _get_counting_user_stats_sync(guild_id: int, user_id: int) -> Dict[str, int]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT correct_counts, ruined_counts FROM counting_user_stats WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        row = cursor.fetchone()
        if not row:
            return {"correct_counts": 0, "ruined_counts": 0}
        return dict(row)


async def get_counting_user_stats(guild_id: int, user_id: int) -> Dict[str, int]:
    return await asyncio.to_thread(_get_counting_user_stats_sync, guild_id, user_id)


def _get_counting_leaderboard_sync(guild_id: int, limit: int = 10) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT user_id, correct_counts, ruined_counts
            FROM counting_user_stats
            WHERE guild_id = ? AND correct_counts > 0
            ORDER BY correct_counts DESC, ruined_counts ASC
            LIMIT ?
            """,
            (guild_id, limit),
        )
        return [dict(row) for row in cursor.fetchall()]


async def get_counting_leaderboard(guild_id: int, limit: int = 10) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_counting_leaderboard_sync, guild_id, limit)


# ---------------------------------------------------------------------------
# Bot Telemetry Snapshot Operations (Shared with Web Dashboard)
# ---------------------------------------------------------------------------

def _save_bot_telemetry_sync(guild_count: int, user_count: int, command_count: int, started_at: float):
    now = time.time()
    with _get_connection() as conn:
        conn.execute(
            """
            INSERT INTO bot_telemetry (id, guild_count, user_count, command_count, started_at, updated_at)
            VALUES (1, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                guild_count = excluded.guild_count,
                user_count = excluded.user_count,
                command_count = excluded.command_count,
                started_at = excluded.started_at,
                updated_at = excluded.updated_at
            """,
            (guild_count, user_count, command_count, started_at, now),
        )
        conn.commit()


async def save_bot_telemetry(guild_count: int, user_count: int, command_count: int, started_at: float):
    await asyncio.to_thread(_save_bot_telemetry_sync, guild_count, user_count, command_count, started_at)


def _get_bot_telemetry_sync() -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM bot_telemetry WHERE id = 1")
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_bot_telemetry() -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_bot_telemetry_sync)


def _sync_bot_guilds_sync(guilds: List[Dict[str, Any]]):
    now = time.time()
    with _get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        active_ids = [int(g["guild_id"]) for g in guilds]
        if active_ids:
            placeholders = ",".join("?" for _ in active_ids)
            conn.execute(f"DELETE FROM bot_guilds WHERE guild_id NOT IN ({placeholders})", active_ids)
        else:
            conn.execute("DELETE FROM bot_guilds")

        for g in guilds:
            conn.execute(
                """
                INSERT INTO bot_guilds (guild_id, name, member_count, owner_id, icon_hash, joined_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET
                    name = excluded.name,
                    member_count = excluded.member_count,
                    owner_id = excluded.owner_id,
                    icon_hash = excluded.icon_hash,
                    joined_at = CASE WHEN bot_guilds.joined_at > 0 THEN bot_guilds.joined_at ELSE excluded.joined_at END,
                    updated_at = excluded.updated_at
                """,
                (
                    int(g["guild_id"]),
                    str(g.get("name") or "Unnamed Server")[:120],
                    int(g.get("member_count") or 0),
                    int(g.get("owner_id") or 0),
                    g.get("icon_hash"),
                    float(g.get("joined_at") or now),
                    now,
                ),
            )
        conn.commit()


async def sync_bot_guilds(guilds: List[Dict[str, Any]]):
    await asyncio.to_thread(_sync_bot_guilds_sync, guilds)


def _get_bot_guilds_sync(search: Optional[str] = None) -> List[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        base_sql = """
            SELECT bg.*, COALESCE(gs.is_premium, 0) AS is_premium
            FROM bot_guilds bg
            LEFT JOIN guild_settings gs ON gs.guild_id = bg.guild_id
        """
        if search and search.strip():
            term = search.strip()
            like = f"%{term}%"
            cursor.execute(
                base_sql
                + " WHERE bg.name LIKE ? OR CAST(bg.guild_id AS TEXT) = ? ORDER BY bg.member_count DESC, bg.name ASC",
                (like, term),
            )
        else:
            cursor.execute(base_sql + " ORDER BY bg.member_count DESC, bg.name ASC")
        return [dict(row) for row in cursor.fetchall()]


async def get_bot_guilds(search: Optional[str] = None) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_bot_guilds_sync, search)


def _get_bot_guild_sync(guild_id: int) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT bg.*, COALESCE(gs.is_premium, 0) AS is_premium
            FROM bot_guilds bg
            LEFT JOIN guild_settings gs ON gs.guild_id = bg.guild_id
            WHERE bg.guild_id = ?
            """,
            (guild_id,),
        )
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_bot_guild(guild_id: int) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_get_bot_guild_sync, guild_id)


# ---------------------------------------------------------------------------
# Vote Webhook Tracking, Rewards & Safe Hot SQLite Backups
# ---------------------------------------------------------------------------

def _record_user_vote_sync(user_id: int, source: str = "topgg", is_weekend: bool = False) -> int:
    now = time.time()
    with _get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO user_votes (user_id, source, is_weekend, voted_at, claimed)
            VALUES (?, ?, ?, ?, 0)
            """,
            (int(user_id), str(source)[:32], 1 if is_weekend else 0, now),
        )
        conn.commit()
        return int(cursor.lastrowid)


async def record_user_vote(user_id: int, source: str = "topgg", is_weekend: bool = False) -> int:
    return await asyncio.to_thread(_record_user_vote_sync, user_id, source, is_weekend)


def _get_unclaimed_vote_count_sync(user_id: int, max_age_seconds: float = 86400.0) -> int:
    cutoff = time.time() - max_age_seconds
    with _get_connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM user_votes WHERE user_id = ? AND claimed = 0 AND voted_at >= ?",
            (int(user_id), cutoff),
        ).fetchone()
        return int(row["cnt"]) if row else 0


async def get_unclaimed_vote_count(user_id: int, max_age_seconds: float = 86400.0) -> int:
    return await asyncio.to_thread(_get_unclaimed_vote_count_sync, user_id, max_age_seconds)


def _claim_user_vote_reward_sync(
    guild_id: int,
    user_id: int,
    base_coins: int = 500,
    base_xp: int = 150,
    max_age_seconds: float = 86400.0,
) -> Optional[Dict[str, Any]]:
    """Atomically claim one recent upvote and grant bonus coins + XP in the chosen server."""
    cutoff = time.time() - max_age_seconds
    with _get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute(
            """
            SELECT id, is_weekend FROM user_votes
            WHERE user_id = ? AND claimed = 0 AND voted_at >= ?
            ORDER BY id ASC LIMIT 1
            """,
            (int(user_id), cutoff),
        ).fetchone()
        if not row:
            return None

        vote_id = int(row["id"])
        multiplier = 2 if row["is_weekend"] else 1
        coins_granted = base_coins * multiplier
        xp_granted = base_xp * multiplier

        cursor.execute(
            "UPDATE user_votes SET claimed = 1, claimed_guild_id = ? WHERE id = ?",
            (int(guild_id), vote_id),
        )

        eco_row = cursor.execute(
            "SELECT balance FROM user_economy WHERE guild_id = ? AND user_id = ?",
            (int(guild_id), int(user_id)),
        ).fetchone()
        new_balance = (int(eco_row["balance"]) if eco_row else 100) + coins_granted
        cursor.execute(
            """
            INSERT INTO user_economy (guild_id, user_id, balance, last_daily)
            VALUES (?, ?, ?, 0)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET balance = excluded.balance
            """,
            (int(guild_id), int(user_id), new_balance),
        )

        lvl_row = cursor.execute(
            "SELECT xp, level FROM user_levels WHERE guild_id = ? AND user_id = ?",
            (int(guild_id), int(user_id)),
        ).fetchone()
        cur_total_xp = _cumulative_xp(lvl_row["level"], lvl_row["xp"]) if lvl_row else 0
        new_level, rem_xp = _upsert_user_xp_conn(conn, int(guild_id), int(user_id), cur_total_xp + xp_granted)
        conn.commit()
        return {
            "vote_id": vote_id,
            "is_weekend": bool(row["is_weekend"]),
            "coins_granted": coins_granted,
            "new_balance": new_balance,
            "xp_granted": xp_granted,
            "new_level": new_level,
            "rem_xp": rem_xp,
        }


async def claim_user_vote_reward(
    guild_id: int,
    user_id: int,
    base_coins: int = 500,
    base_xp: int = 150,
    max_age_seconds: float = 86400.0,
) -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(
        _claim_user_vote_reward_sync, guild_id, user_id, base_coins, base_xp, max_age_seconds
    )


def backup_database_sync(backup_dir: Optional[str] = None, keep: int = 7) -> str:
    """Create a hot, WAL-safe snapshot using sqlite3's online backup API and prune old files."""
    target_dir = backup_dir or os.path.join(DB_DIR, "backups")
    os.makedirs(target_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest_path = os.path.join(target_dir, f"bot-{stamp}.db")
    with _get_connection() as src_conn:
        dst_conn = sqlite3.connect(dest_path, timeout=20.0)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()

    if keep > 0:
        files = sorted(
            (f for f in os.listdir(target_dir) if f.startswith("bot-") and f.endswith(".db")),
            reverse=True,
        )
        for old_file in files[keep:]:
            try:
                os.remove(os.path.join(target_dir, old_file))
            except OSError:
                pass
    return dest_path


async def backup_database(backup_dir: Optional[str] = None, keep: int = 7) -> str:
    return await asyncio.to_thread(backup_database_sync, backup_dir, keep)


# ---------------------------------------------------------------------------
# Cached Discord User Profiles (For Rich Web Leaderboards)
# ---------------------------------------------------------------------------

def _upsert_user_profiles_sync(profiles: List[Dict[str, Any]]):
    if not profiles:
        return
    now = time.time()
    with _get_connection() as conn:
        for p in profiles:
            uid = int(p["user_id"])
            uname = str(p.get("username") or f"User #{uid}")[:64]
            avatar_url = p.get("avatar_url")
            conn.execute(
                """
                INSERT INTO user_profiles (user_id, username, avatar_url, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = excluded.username,
                    avatar_url = excluded.avatar_url,
                    updated_at = excluded.updated_at
                """,
                (uid, uname, str(avatar_url)[:256] if avatar_url else None, now),
            )
        conn.commit()


async def upsert_user_profiles(profiles: List[Dict[str, Any]]):
    await asyncio.to_thread(_upsert_user_profiles_sync, profiles)


def _get_user_profiles_map_sync(user_ids: List[int]) -> Dict[int, Dict[str, Any]]:
    clean_ids = list({int(uid) for uid in user_ids if uid})
    if not clean_ids:
        return {}
    placeholders = ",".join("?" for _ in clean_ids)
    with _get_connection() as conn:
        rows = conn.execute(
            f"SELECT user_id, username, avatar_url FROM user_profiles WHERE user_id IN ({placeholders})",
            clean_ids,
        ).fetchall()
        return {int(r["user_id"]): dict(r) for r in rows}


async def get_user_profiles_map(user_ids: List[int]) -> Dict[int, Dict[str, Any]]:
    return await asyncio.to_thread(_get_user_profiles_map_sync, user_ids)


# ---------------------------------------------------------------------------
# Ignored Channels (AutoMod & XP Exceptions) & Config Export
# ---------------------------------------------------------------------------

def _set_ignored_channel_sync(guild_id: int, channel_id: int, scope: str, ignored: bool = True):
    clean_scope = scope.strip().lower()
    if clean_scope not in ("automod", "xp"):
        raise ValueError(f"Unsupported ignore scope: {scope}")
    with _get_connection() as conn:
        if ignored:
            conn.execute(
                "INSERT OR IGNORE INTO ignored_channels (guild_id, channel_id, scope) VALUES (?, ?, ?)",
                (guild_id, channel_id, clean_scope),
            )
        else:
            conn.execute(
                "DELETE FROM ignored_channels WHERE guild_id = ? AND channel_id = ? AND scope = ?",
                (guild_id, channel_id, clean_scope),
            )
        conn.commit()
    _CONFIG_CACHE.invalidate_guild(int(guild_id))


async def set_ignored_channel(guild_id: int, channel_id: int, scope: str, ignored: bool = True):
    await asyncio.to_thread(_set_ignored_channel_sync, guild_id, channel_id, scope, ignored)


def _get_ignored_channels_sync(guild_id: int, scope: Optional[str] = None) -> List[Dict[str, Any]]:
    cache_key = ("ignored_channels", int(guild_id), scope.strip().lower() if scope else None)
    hit, cached = _CONFIG_CACHE.get(cache_key)
    if hit:
        return [dict(r) for r in cached]
    with _get_connection() as conn:
        if scope:
            rows = conn.execute(
                "SELECT guild_id, channel_id, scope FROM ignored_channels WHERE guild_id = ? AND scope = ? ORDER BY channel_id ASC",
                (guild_id, scope.strip().lower()),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT guild_id, channel_id, scope FROM ignored_channels WHERE guild_id = ? ORDER BY scope ASC, channel_id ASC",
                (guild_id,),
            ).fetchall()
        res = [dict(r) for r in rows]
        _CONFIG_CACHE.set(cache_key, res)
        return [dict(r) for r in res]


async def get_ignored_channels(guild_id: int, scope: Optional[str] = None) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(_get_ignored_channels_sync, guild_id, scope)


def _is_channel_ignored_sync(guild_id: int, channel_id: int, scope: str) -> bool:
    clean_scope = scope.strip().lower()
    cache_key = ("is_ignored", int(guild_id), int(channel_id), clean_scope)
    hit, cached = _CONFIG_CACHE.get(cache_key)
    if hit:
        return bool(cached)
    with _get_connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM ignored_channels WHERE guild_id = ? AND channel_id = ? AND scope = ?",
            (guild_id, channel_id, clean_scope),
        ).fetchone()
        res = row is not None
        _CONFIG_CACHE.set(cache_key, res)
        return res


async def is_channel_ignored(guild_id: int, channel_id: int, scope: str) -> bool:
    return await asyncio.to_thread(_is_channel_ignored_sync, guild_id, channel_id, scope)


def _export_guild_config_sync(guild_id: int) -> Dict[str, Any]:
    """Export non-PII server settings and module configurations for JSON backup."""
    return {
        "guild_id": guild_id,
        "exported_at": time.time(),
        "settings": _get_guild_settings_sync(guild_id),
        "bad_words": _get_bad_words_sync(guild_id),
        "autoresponders": _get_autoresponders_sync(guild_id),
        "autoroles": _get_autoroles_sync(guild_id),
        "level_roles": _get_level_roles_sync(guild_id),
        "counting": _get_counting_settings_sync(guild_id),
        "starboard": _get_starboard_settings_sync(guild_id),
        "schedules": _get_guild_scheduled_messages_sync(guild_id),
        "ignored_channels": _get_ignored_channels_sync(guild_id),
    }


async def export_guild_config(guild_id: int) -> Dict[str, Any]:
    return await asyncio.to_thread(_export_guild_config_sync, guild_id)


def _import_guild_config_sync(guild_id: int, data: Dict[str, Any]):
    """Safely restore backed-up non-billing guild settings and module configs."""
    if not isinstance(data, dict):
        raise ValueError("Backup JSON must be an object.")

    _SAFE_SETTINGS = (
        "anti_invite",
        "anti_spam",
        "anti_mass_mention",
        "anti_word_filter",
        "anti_raid",
        "welcome_channel_id",
        "leave_channel_id",
        "welcome_message",
        "leave_message",
        "mod_log_channel_id",
        "ticket_category_id",
        "ticket_support_role_id",
        "ticket_transcript_channel_id",
        "suggestion_channel_id",
    )
    settings_in = data.get("settings")
    if isinstance(settings_in, dict):
        for key in _SAFE_SETTINGS:
            if key in settings_in:
                val = settings_in[key]
                if key.startswith("anti_"):
                    val = 1 if val else 0
                elif key.endswith("_id"):
                    val = int(val) if isinstance(val, int) and val > 0 else None
                else:
                    val = str(val).strip()[:500] if val is not None else None
                _update_guild_setting_sync(guild_id, key, val)

    words_in = data.get("bad_words")
    if isinstance(words_in, list):
        with _get_connection() as conn:
            conn.execute("DELETE FROM automod_badwords WHERE guild_id = ?", (guild_id,))
            now = time.time()
            for w in words_in[:100]:
                clean_w = str(w).strip().lower()[:50]
                if len(clean_w) >= 2:
                    conn.execute(
                        "INSERT OR IGNORE INTO automod_badwords (guild_id, word, added_by, created_at) VALUES (?, ?, 0, ?)",
                        (guild_id, clean_w, now),
                    )
            conn.commit()

    autoroles_in = data.get("autoroles")
    if isinstance(autoroles_in, dict):
        m_id = autoroles_in.get("member_role_id")
        b_id = autoroles_in.get("bot_role_id")
        if m_id or b_id:
            _set_autoroles_sync(
                guild_id,
                member_role_id=int(m_id) if m_id else None,
                bot_role_id=int(b_id) if b_id else None,
            )

    lr_in = data.get("level_roles")
    if isinstance(lr_in, list):
        for lr in lr_in[:50]:
            if isinstance(lr, dict) and lr.get("level") and lr.get("role_id"):
                lvl = int(lr["level"])
                if 1 <= lvl <= 200:
                    _add_level_role_sync(guild_id, lvl, int(lr["role_id"]))

    ic_in = data.get("ignored_channels")
    if isinstance(ic_in, list):
        for ic in ic_in[:100]:
            if isinstance(ic, dict) and ic.get("channel_id") and ic.get("scope") in ("automod", "xp"):
                _set_ignored_channel_sync(guild_id, int(ic["channel_id"]), str(ic["scope"]), ignored=True)

    ar_in = data.get("autoresponders")
    if isinstance(ar_in, list):
        with _get_connection() as conn:
            conn.execute("DELETE FROM autoresponders WHERE guild_id = ?", (guild_id,))
            conn.commit()
        for ar in ar_in[:50]:
            if isinstance(ar, dict) and ar.get("trigger_phrase") and ar.get("response_text"):
                _add_autoresponder_sync(
                    guild_id,
                    str(ar["trigger_phrase"])[:80],
                    str(ar["response_text"])[:500],
                    is_exact=1 if ar.get("is_exact") else 0,
                )

    cnt_in = data.get("counting")
    if isinstance(cnt_in, dict) and cnt_in.get("channel_id"):
        _set_counting_channel_sync(guild_id, int(cnt_in["channel_id"]), allow_math=bool(cnt_in.get("allow_math", 1)))

    sb_in = data.get("starboard")
    if isinstance(sb_in, dict) and sb_in.get("channel_id"):
        thresh = max(1, min(25, int(sb_in.get("threshold", 3))))
        _set_starboard_settings_sync(
            guild_id, int(sb_in["channel_id"]), threshold=thresh, is_enabled=1 if sb_in.get("is_enabled", 1) else 0
        )
    _CONFIG_CACHE.invalidate_guild(int(guild_id))


async def import_guild_config(guild_id: int, data: Dict[str, Any]):
    await asyncio.to_thread(_import_guild_config_sync, guild_id, data)


# ---------------------------------------------------------------------------
# Bot Metadata KV & Server-Side Web Sessions
# ---------------------------------------------------------------------------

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







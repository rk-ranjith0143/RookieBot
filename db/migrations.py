import asyncio
import sqlite3
from db.core import _get_connection, clear_caches

SCHEMA_VERSION = 2

_DDL_TABLES = (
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
    """,
    """
    CREATE TABLE IF NOT EXISTS user_levels (
        guild_id INTEGER,
        user_id INTEGER,
        xp INTEGER DEFAULT 0,
        level INTEGER DEFAULT 1,
        last_xp_time REAL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_afk (
        guild_id INTEGER,
        user_id INTEGER,
        reason TEXT,
        afk_since REAL,
        PRIMARY KEY (guild_id, user_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS reminders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        channel_id INTEGER,
        message TEXT,
        remind_at REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_economy (
        guild_id INTEGER,
        user_id INTEGER,
        balance INTEGER DEFAULT 100,
        last_daily REAL DEFAULT 0,
        last_work REAL DEFAULT 0,
        last_rob REAL DEFAULT 0,
        daily_streak INTEGER DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sticky_messages (
        channel_id INTEGER PRIMARY KEY,
        guild_id INTEGER DEFAULT NULL,
        message_content TEXT,
        last_message_id INTEGER DEFAULT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS starboard_settings (
        guild_id INTEGER PRIMARY KEY,
        channel_id INTEGER,
        threshold INTEGER DEFAULT 3,
        is_enabled INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS starboard_messages (
        original_message_id INTEGER PRIMARY KEY,
        starboard_message_id INTEGER,
        channel_id INTEGER,
        guild_id INTEGER,
        star_count INTEGER DEFAULT 0
    )
    """,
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
    """,
    """
    CREATE TABLE IF NOT EXISTS suggestion_votes (
        suggestion_id INTEGER,
        user_id INTEGER,
        vote_type INTEGER,
        PRIMARY KEY (suggestion_id, user_id)
    )
    """,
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
    """,
    """
    CREATE TABLE IF NOT EXISTS server_stats_channels (
        guild_id INTEGER,
        stat_type TEXT,
        channel_id INTEGER,
        format_string TEXT,
        PRIMARY KEY (guild_id, stat_type)
    )
    """,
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
    """,
    """
    CREATE TABLE IF NOT EXISTS autoroles (
        guild_id INTEGER PRIMARY KEY,
        member_role_id INTEGER DEFAULT NULL,
        bot_role_id INTEGER DEFAULT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS autoresponders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER,
        trigger_phrase TEXT,
        response_text TEXT,
        is_exact INTEGER DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS level_roles (
        guild_id INTEGER,
        level INTEGER,
        role_id INTEGER,
        PRIMARY KEY (guild_id, level)
    )
    """,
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
    """,
    """
    CREATE TABLE IF NOT EXISTS verification_settings (
        guild_id INTEGER PRIMARY KEY,
        channel_id INTEGER,
        role_id INTEGER,
        message_id INTEGER DEFAULT NULL,
        is_enabled INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS temp_vc_settings (
        guild_id INTEGER PRIMARY KEY,
        master_channel_id INTEGER,
        category_id INTEGER DEFAULT NULL,
        is_enabled INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS temp_vc_channels (
        channel_id INTEGER PRIMARY KEY,
        guild_id INTEGER,
        owner_id INTEGER,
        created_at REAL
    )
    """,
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
    """,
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
    """,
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
    """,
    """
    CREATE TABLE IF NOT EXISTS ignored_channels (
        guild_id INTEGER,
        channel_id INTEGER,
        scope TEXT,
        PRIMARY KEY (guild_id, channel_id, scope)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS automod_badwords (
        guild_id INTEGER,
        word TEXT,
        added_by INTEGER,
        created_at REAL,
        PRIMARY KEY (guild_id, word)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS birthday_settings (
        guild_id INTEGER PRIMARY KEY,
        channel_id INTEGER,
        role_id INTEGER DEFAULT NULL,
        is_enabled INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_birthdays (
        guild_id INTEGER,
        user_id INTEGER,
        month INTEGER,
        day INTEGER,
        last_celebrated_year INTEGER DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS invite_stats (
        guild_id INTEGER,
        inviter_id INTEGER,
        regular_count INTEGER DEFAULT 0,
        leaves_count INTEGER DEFAULT 0,
        bonus_count INTEGER DEFAULT 0,
        PRIMARY KEY (guild_id, inviter_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS invited_members (
        guild_id INTEGER,
        member_id INTEGER,
        inviter_id INTEGER,
        invite_code TEXT,
        joined_at REAL,
        PRIMARY KEY (guild_id, member_id)
    )
    """,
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
    """,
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
    """,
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
    """,
    """
    CREATE TABLE IF NOT EXISTS reaction_roles (
        guild_id INTEGER,
        channel_id INTEGER,
        message_id INTEGER,
        emoji TEXT,
        role_id INTEGER,
        PRIMARY KEY (message_id, emoji)
    )
    """,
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
    """,
    """
    CREATE TABLE IF NOT EXISTS counting_settings (
        guild_id INTEGER PRIMARY KEY,
        channel_id INTEGER,
        current_count INTEGER DEFAULT 0,
        last_user_id INTEGER DEFAULT NULL,
        high_score INTEGER DEFAULT 0,
        allow_math INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS counting_user_stats (
        guild_id INTEGER,
        user_id INTEGER,
        correct_counts INTEGER DEFAULT 0,
        ruined_counts INTEGER DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bot_telemetry (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        guild_count INTEGER DEFAULT 0,
        user_count INTEGER DEFAULT 0,
        command_count INTEGER DEFAULT 0,
        started_at REAL DEFAULT 0,
        updated_at REAL DEFAULT 0
    )
    """,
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
    """,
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
    """,
    """
    CREATE TABLE IF NOT EXISTS user_profiles (
        user_id INTEGER PRIMARY KEY,
        username TEXT NOT NULL,
        avatar_url TEXT DEFAULT NULL,
        updated_at REAL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bot_kv (
        key TEXT PRIMARY KEY,
        value TEXT,
        updated_at REAL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS web_sessions (
        sid TEXT PRIMARY KEY,
        payload_json TEXT NOT NULL,
        expires_at REAL NOT NULL
    )
    """,
)

_ADDITIVE_COLUMNS = (
    "ALTER TABLE guild_settings ADD COLUMN mod_log_channel_id INTEGER DEFAULT NULL",
    "ALTER TABLE guild_settings ADD COLUMN ticket_category_id INTEGER DEFAULT NULL",
    "ALTER TABLE guild_settings ADD COLUMN ticket_support_role_id INTEGER DEFAULT NULL",
    "ALTER TABLE guild_settings ADD COLUMN ticket_transcript_channel_id INTEGER DEFAULT NULL",
    "ALTER TABLE guild_settings ADD COLUMN leave_channel_id INTEGER DEFAULT NULL",
    "ALTER TABLE guild_settings ADD COLUMN welcome_message TEXT DEFAULT NULL",
    "ALTER TABLE guild_settings ADD COLUMN leave_message TEXT DEFAULT NULL",
    "ALTER TABLE guild_settings ADD COLUMN suggestion_channel_id INTEGER DEFAULT NULL",
    "ALTER TABLE guild_settings ADD COLUMN anti_word_filter INTEGER DEFAULT 1",
    "ALTER TABLE guild_settings ADD COLUMN anti_raid INTEGER DEFAULT 1",
    "ALTER TABLE user_economy ADD COLUMN last_work REAL DEFAULT 0",
    "ALTER TABLE user_economy ADD COLUMN last_rob REAL DEFAULT 0",
    "ALTER TABLE user_economy ADD COLUMN daily_streak INTEGER DEFAULT 0",
    "ALTER TABLE sticky_messages ADD COLUMN guild_id INTEGER DEFAULT NULL",
    "ALTER TABLE giveaways ADD COLUMN required_role_id INTEGER DEFAULT NULL",
    "ALTER TABLE scheduled_messages ADD COLUMN daily_time TEXT DEFAULT NULL",
    "ALTER TABLE scheduled_messages ADD COLUMN timezone TEXT DEFAULT 'UTC'",
)

_DDL_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_levels_rank ON user_levels(guild_id, level DESC, xp DESC)",
    "CREATE INDEX IF NOT EXISTS idx_timed_due ON timed_actions(action_type, expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_sched_due ON scheduled_messages(is_enabled, next_run_at)",
    "CREATE INDEX IF NOT EXISTS idx_inf_guild_user ON infractions(guild_id, user_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_ignored_lookup ON ignored_channels(guild_id, scope, channel_id)",
)


def init_db_sync():
    """Initialize SQLite schema and apply versioned migrations tracked via PRAGMA user_version."""
    with _get_connection() as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")

        current_ver = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if current_ver < SCHEMA_VERSION:
            for ddl in _DDL_TABLES:
                conn.execute(ddl)
            for stmt in _ADDITIVE_COLUMNS:
                try:
                    conn.execute(stmt)
                except sqlite3.OperationalError:
                    pass
            for idx_sql in _DDL_INDEXES:
                conn.execute(idx_sql)
            conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
            conn.commit()
    clear_caches()


async def init_db():
    """Async wrapper for initializing the database."""
    await asyncio.to_thread(init_db_sync)


def get_schema_version_sync() -> int:
    with _get_connection() as conn:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])


async def get_schema_version() -> int:
    return await asyncio.to_thread(get_schema_version_sync)

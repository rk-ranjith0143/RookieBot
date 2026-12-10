"""Modular database core, versioned schema migrations, and KV/session repositories."""

from db.core import (
    _CONFIG_CACHE,
    clear_caches,
    get_cache_stats,
    get_db_file_size,
    _get_connection,
    resolve_db_paths,
)
from db.migrations import (
    SCHEMA_VERSION,
    get_schema_version,
    get_schema_version_sync,
    init_db,
    init_db_sync,
)
from db.sessions import (
    create_web_session,
    delete_web_session,
    get_kv,
    get_web_session,
    set_kv,
)

__all__ = [
    "_CONFIG_CACHE",
    "_get_connection",
    "SCHEMA_VERSION",
    "clear_caches",
    "create_web_session",
    "delete_web_session",
    "get_cache_stats",
    "get_db_file_size",
    "get_kv",
    "get_schema_version",
    "get_schema_version_sync",
    "get_web_session",
    "init_db",
    "init_db_sync",
    "resolve_db_paths",
    "set_kv",
]

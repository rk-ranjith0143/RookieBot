"""Online WAL-safe SQLite database backup CLI with configurable snapshot retention."""

import argparse
import os
import sqlite3
from datetime import datetime, timezone
from typing import List, Optional

from db.core import resolve_db_paths


def create_backup(
    source_path: Optional[str] = None,
    backup_dir: Optional[str] = None,
    keep: int = 7,
) -> str:
    """Create a consistent hot SQLite backup using the SQLite Online Backup API."""
    db_dir, default_path = resolve_db_paths()
    src = source_path or default_path
    if not os.path.exists(src):
        raise FileNotFoundError(f"Source database does not exist: {src}")

    out_dir = backup_dir or os.path.join(db_dir, "backups")
    os.makedirs(out_dir, exist_ok=True)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    dest = os.path.join(out_dir, f"bot-{stamp}.db")

    src_conn = sqlite3.connect(src, timeout=20.0)
    dst_conn = sqlite3.connect(dest, timeout=20.0)
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    prune_old_backups(out_dir, keep=keep)
    return dest


def prune_old_backups(backup_dir: str, keep: int = 7) -> List[str]:
    """Delete oldest bot-*.db snapshots exceeding retention count and return removed paths."""
    if keep < 1 or not os.path.isdir(backup_dir):
        return []
    files = sorted(
        f for f in os.listdir(backup_dir)
        if f.startswith("bot-") and f.endswith(".db")
    )
    removed: List[str] = []
    if len(files) > keep:
        for fname in files[: len(files) - keep]:
            full = os.path.join(backup_dir, fname)
            try:
                os.remove(full)
                removed.append(full)
            except OSError:
                pass
    return removed


def main():
    parser = argparse.ArgumentParser(description="Create a hot WAL-safe RookieBot SQLite backup.")
    parser.add_argument("--source", default=None, help="Path to source SQLite DB (defaults to active DB path).")
    parser.add_argument("--out-dir", default=None, help="Directory for snapshot files (defaults to data/backups).")
    parser.add_argument("--keep", type=int, default=7, help="Maximum number of recent backups to retain.")
    args = parser.parse_args()

    out = create_backup(source_path=args.source, backup_dir=args.out_dir, keep=max(1, args.keep))
    print(f"Backup created: {out}")


if __name__ == "__main__":
    main()

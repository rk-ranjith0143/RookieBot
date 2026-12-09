"""Create a hot WAL-safe SQLite snapshot of data/bot.db and prune older backups."""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import database


def main():
    parser = argparse.ArgumentParser(description="Create a hot SQLite backup of RookieBot's database.")
    parser.add_argument("--dir", dest="backup_dir", default=None, help="Backup directory (defaults to data/backups)")
    parser.add_argument("--keep", type=int, default=7, help="Number of recent backups to retain (default: 7)")
    args = parser.parse_args()

    path = database.backup_database_sync(backup_dir=args.backup_dir, keep=args.keep)
    print(f"Database backup written: {path}")


if __name__ == "__main__":
    main()

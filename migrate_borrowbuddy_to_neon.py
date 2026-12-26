"""One-time BorrowBuddy SQLite -> Neon PostgreSQL migration.
Run locally: python3 -m pip install 'psycopg[binary]' && python3 migrate_borrowbuddy_to_neon.py
Set DATABASE_URL in your local environment before running. Does not modify database.db.
"""
import os
import sqlite3
import sys
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

BASE_DIR = Path(__file__).resolve().parent
SQLITE_FILE = BASE_DIR / "database.db"

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        id BIGINT PRIMARY KEY,
        name TEXT NOT NULL,
        email TEXT NOT NULL UNIQUE,
        branch TEXT NOT NULL DEFAULT 'Unspecified',
        year TEXT NOT NULL DEFAULT 'Unspecified',
        roll TEXT NOT NULL,
        password TEXT NOT NULL,
        college_name TEXT,
        student_id_number TEXT,
        id_card_path TEXT,
        email_verified INTEGER NOT NULL DEFAULT 0,
        verification_status TEXT NOT NULL DEFAULT 'pending',
        verified_at TEXT,
        otp_hash TEXT,
        otp_expiry TEXT,
        otp_attempts INTEGER NOT NULL DEFAULT 0,
        otp_last_sent TEXT,
        login_otp_hash TEXT,
        login_otp_expiry TEXT,
        login_otp_attempts INTEGER NOT NULL DEFAULT 0,
        login_otp_last_sent TEXT,
        CONSTRAINT uq_users_branch_roll UNIQUE(branch, roll)
    )""",
    """CREATE TABLE IF NOT EXISTS admins (
        id BIGINT PRIMARY KEY,
        name TEXT NOT NULL,
        email TEXT NOT NULL UNIQUE,
        password TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS items (
        id BIGINT PRIMARY KEY,
        owner_id BIGINT NOT NULL REFERENCES users(id),
        title TEXT NOT NULL,
        category TEXT NOT NULL,
        description TEXT NOT NULL,
        item_condition TEXT NOT NULL DEFAULT 'Good',
        availability TEXT NOT NULL DEFAULT 'Available',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_student_id ON users(student_id_number) WHERE student_id_number IS NOT NULL AND student_id_number <> ''",
    "CREATE INDEX IF NOT EXISTS idx_items_availability ON items(availability)",
    "CREATE INDEX IF NOT EXISTS idx_items_owner ON items(owner_id)",
    "CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)",
]

TABLE_COLUMNS = {
    "users": ["id", "name", "email", "branch", "year", "roll", "password", "college_name", "student_id_number", "id_card_path", "email_verified", "verification_status", "verified_at", "otp_hash", "otp_expiry", "otp_attempts", "otp_last_sent", "login_otp_hash", "login_otp_expiry", "login_otp_attempts", "login_otp_last_sent"],
    "admins": ["id", "name", "email", "password", "created_at"],
    "items": ["id", "owner_id", "title", "category", "description", "item_condition", "availability", "created_at"],
}


def main():
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        sys.exit("ERROR: DATABASE_URL is not set. Set it locally; do not paste it into chat.")
    if not SQLITE_FILE.exists():
        sys.exit(f"ERROR: SQLite database not found: {SQLITE_FILE}")

    source = sqlite3.connect(str(SQLITE_FILE))
    source.row_factory = sqlite3.Row
    try:
        with psycopg.connect(url, row_factory=dict_row) as target:
            with target.cursor() as cur:
                for statement in SCHEMA:
                    cur.execute(statement)

                for table, columns in TABLE_COLUMNS.items():
                    names = ", ".join(f'"{c}"' for c in columns)
                    placeholders = ", ".join(["%s"] * len(columns))
                    rows = source.execute(f'SELECT {names} FROM "{table}" ORDER BY id').fetchall()
                    for row in rows:
                        values = [row[c] for c in columns]
                        cur.execute(
                            f'INSERT INTO "{table}" ({names}) VALUES ({placeholders}) '
                            f'ON CONFLICT (id) DO UPDATE SET ' +
                            ", ".join(f'"{c}" = EXCLUDED."{c}"' for c in columns if c != "id"),
                            values,
                        )
                    print(f"{table}: migrated {len(rows)} row(s)")

                # Keep generated IDs above the highest imported IDs.
                for table in TABLE_COLUMNS:
                    cur.execute(
                        f'''SELECT setval(pg_get_serial_sequence('"{table}"', 'id'),
                        GREATEST(COALESCE((SELECT MAX(id) FROM "{table}"), 1), 1),
                        EXISTS (SELECT 1 FROM "{table}"))'''
                    )

                for table in TABLE_COLUMNS:
                    cur.execute(f'SELECT COUNT(*) AS n FROM "{table}"')
                    print(f"Neon {table}: {cur.fetchone()['n']} row(s)")
        print("\nMigration completed. Original database.db was not changed.")
    finally:
        source.close()


if __name__ == "__main__":
    main()

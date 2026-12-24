"""SQLite connection management and schema initialization."""
import re
import sqlite3
from .config import DATABASE

def get_db():

    conn = sqlite3.connect(
        str(DATABASE),
        timeout=10
    )

    conn.row_factory = sqlite3.Row

    conn.execute("PRAGMA foreign_keys = ON")

    return conn

def create_table():

    conn = get_db()

    try:

        # Create users table if it does not exist
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (

                id INTEGER PRIMARY KEY AUTOINCREMENT,

                name TEXT NOT NULL,

                email TEXT NOT NULL
                    COLLATE NOCASE UNIQUE,

                branch TEXT NOT NULL DEFAULT 'Unspecified',

                year TEXT NOT NULL DEFAULT 'Unspecified',

                roll TEXT NOT NULL,

                password TEXT NOT NULL,

                UNIQUE(branch, roll)
            )
        """)

        conn.commit()

        # Check existing users table columns
        columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(users)"
            ).fetchall()
        }

        # Check existing table constraints
        table_info = conn.execute("""
            SELECT sql
            FROM sqlite_master
            WHERE type = 'table'
            AND name = 'users'
        """).fetchone()

        table_sql = (
            table_info["sql"] or ""
        ).lower() if table_info else ""

        compact_sql = re.sub(
            r"\s+",
            "",
            table_sql
        )

        # Rebuild old table if it has global roll uniqueness
        needs_rebuild = (
            "branch" not in columns
            or "year" not in columns
            or "unique(branch,roll)" not in compact_sql
            or "rolltextunique" in compact_sql
        )

        if needs_rebuild:

            conn.execute("PRAGMA foreign_keys = OFF")

            conn.execute("BEGIN")

            conn.execute("""
                CREATE TABLE users_new (

                    id INTEGER PRIMARY KEY AUTOINCREMENT,

                    name TEXT NOT NULL,

                    email TEXT NOT NULL
                        COLLATE NOCASE UNIQUE,

                    branch TEXT NOT NULL DEFAULT 'Unspecified',

                    year TEXT NOT NULL DEFAULT 'Unspecified',

                    roll TEXT NOT NULL,

                    password TEXT NOT NULL,

                    UNIQUE(branch, roll)
                )
            """)

            old_columns = {
                row["name"]
                for row in conn.execute(
                    "PRAGMA table_info(users)"
                ).fetchall()
            }

            # Prepare values from the previous database
            branch_value = (
                "COALESCE(NULLIF(UPPER(TRIM(branch)), ''), 'UNSPECIFIED')"
                if "branch" in old_columns
                else "'UNSPECIFIED'"
            )

            year_value = (
                "COALESCE(NULLIF(TRIM(year), ''), 'UNSPECIFIED')"
                if "year" in old_columns
                else "'UNSPECIFIED'"
            )

            conn.execute(f"""
                INSERT OR IGNORE INTO users_new
                (
                    id,
                    name,
                    email,
                    branch,
                    year,
                    roll,
                    password
                )

                SELECT
                    id,
                    TRIM(name),
                    LOWER(TRIM(email)),
                    {branch_value},
                    {year_value},
                    UPPER(TRIM(roll)),
                    password

                FROM users
            """)

            conn.execute("DROP TABLE users")

            conn.execute("""
                ALTER TABLE users_new
                RENAME TO users
            """)

            conn.commit()

            conn.execute("PRAGMA foreign_keys = ON")

        # Create items table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS items (

                id INTEGER PRIMARY KEY AUTOINCREMENT,

                owner_id INTEGER NOT NULL,

                title TEXT NOT NULL,

                category TEXT NOT NULL,

                description TEXT NOT NULL,

                item_condition TEXT NOT NULL DEFAULT 'Good',

                availability TEXT NOT NULL DEFAULT 'Available',

                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (owner_id)
                    REFERENCES users(id)
            )
        """)

        # Check existing item columns
        item_columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(items)"
            ).fetchall()
        }

        # Add missing columns without deleting existing listings
        if "item_condition" not in item_columns:

            conn.execute("""
                ALTER TABLE items
                ADD COLUMN item_condition TEXT NOT NULL DEFAULT 'Good'
            """)

        if "availability" not in item_columns:

            conn.execute("""
                ALTER TABLE items
                ADD COLUMN availability TEXT NOT NULL DEFAULT 'Available'
            """)

        if "created_at" not in item_columns:

            conn.execute("""
                ALTER TABLE items
                ADD COLUMN created_at TEXT
            """)

            conn.execute("""
                UPDATE items
                SET created_at = CURRENT_TIMESTAMP
                WHERE created_at IS NULL
            """)

        # Borrow requests: one active request per item/requester pair.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS borrow_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id INTEGER NOT NULL,
                requester_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL,
                message TEXT NOT NULL DEFAULT '',
                requested_return_date TEXT,
                status TEXT NOT NULL DEFAULT 'Pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(item_id) REFERENCES items(id),
                FOREIGN KEY(requester_id) REFERENCES users(id),
                FOREIGN KEY(owner_id) REFERENCES users(id)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_id INTEGER NOT NULL,
                sender_id INTEGER NOT NULL,
                body TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(request_id) REFERENCES borrow_requests(id),
                FOREIGN KEY(sender_id) REFERENCES users(id)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS id_verifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL UNIQUE,
                document_filename TEXT NOT NULL,
                document_original_name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Pending',
                submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                reviewed_at TIMESTAMP,
                reviewer_id INTEGER,
                review_note TEXT,
                FOREIGN KEY(user_id) REFERENCES users(id),
                FOREIGN KEY(reviewer_id) REFERENCES users(id)
            )
        """)

        # Database indexes
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_items_availability
            ON items(availability)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_items_owner
            ON items(owner_id)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_users_email
            ON users(email)
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_requests_owner ON borrow_requests(owner_id, status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_requests_requester ON borrow_requests(requester_id, status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_request ON messages(request_id, created_at)")

        conn.commit()

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()

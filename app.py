
# ============================================================
# BORROWBUDDY - MAIN FLASK APPLICATION
# Department of Information Technology | FY 2026-27
# Student Verification Integrated Version
# ============================================================

# 1. IMPORTS
# ============================================================

import os
import re
import pg8000.dbapi as pg8000_dbapi
from urllib.parse import urlparse, unquote
import smtplib
import secrets
import click
from supabase import create_client
import traceback

from pathlib import Path
from functools import wraps
from email.message import EmailMessage
from datetime import datetime, timedelta
from uuid import uuid4

from dotenv import load_dotenv

from itsdangerous import (
    URLSafeTimedSerializer,
    BadSignature,
    SignatureExpired
)

from flask import (
    Flask, Blueprint, render_template, request,
    redirect, url_for, session, flash, abort
)

from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)

from werkzeug.utils import secure_filename


# ============================================================
# 2. CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env")

app = Flask(__name__)

app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY", "borrowbuddy-local-dev-key"),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=False
)

app.config["MAX_CONTENT_LENGTH"] = 3 * 1024 * 1024

load_dotenv(override=True)

DATABASE_URL = os.environ.get("DATABASE_URL")

parsed = urlparse(DATABASE_URL) if DATABASE_URL else None

if parsed:
    print("DATABASE PROTOCOL:", parsed.scheme)
    print("DATABASE USER:", parsed.username)
    print("DATABASE HOST:", parsed.hostname)
    print("DATABASE NAME:", parsed.path)

ALLOWED_EXTENSIONS = {
    "jpg", "jpeg", "png", "webp"
}

OTP_EXPIRY_MINUTES = 10

MAX_OTP_ATTEMPTS = 5

# Supabase Storage configuration. Keep the service-role/secret key
# exclusively on the server; never expose it in templates or JavaScript.
SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY")
ITEM_PHOTOS_BUCKET = "item-photos"       # Public bucket
STUDENT_IDS_BUCKET = "student-ids"       # Private bucket

supabase = None
if SUPABASE_URL and SUPABASE_KEY:
    supabase = create_client(SUPABASE_URL, SUPABASE_KEY)


def get_supabase():
    if supabase is None:
        raise RuntimeError(
            "Supabase is not configured. Set SUPABASE_URL and SUPABASE_KEY."
        )
    return supabase


def upload_to_supabase(file_storage, bucket, folder):
    """Upload an allowed image and return its object path."""
    if not file_storage or not file_storage.filename:
        return None

    if not allowed_file(file_storage.filename):
        raise ValueError("Only JPG, JPEG, PNG and WEBP files are allowed.")

    extension = file_storage.filename.rsplit(".", 1)[1].lower()
    object_path = f"{folder}/{uuid4().hex}.{extension}"
    content_types = {
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "png": "image/png",
        "webp": "image/webp",
    }
    file_bytes = file_storage.read()
    if not file_bytes:
        raise ValueError("The uploaded file is empty.")

    get_supabase().storage.from_(bucket).upload(
        path=object_path,
        file=file_bytes,
        file_options={
            "content-type": content_types[extension],
            "upsert": "false",
        },
    )
    return object_path


def get_public_item_photo_url(object_path):
    if not object_path:
        return None
    result = get_supabase().storage.from_(ITEM_PHOTOS_BUCKET).get_public_url(object_path)
    if isinstance(result, dict):
        return result.get("publicUrl") or result.get("publicURL")
    return getattr(result, "public_url", None) or str(result)


# ============================================================
# 3. CONSTANTS
# ============================================================

YEAR_OPTIONS = [
    f"{year}-{year + 4}"
    for year in range(2026, 2021, -1)
]

BRANCH_OPTIONS = [
    "IT",
    "AIML",
    "CSE",
    "ENTC",
    "OTHER"
]

CATEGORY_OPTIONS = [
    "Books",
    "Electronics",
    "Stationery",
    "Sports",
    "Other"
]

CONDITION_OPTIONS = [
    "New",
    "Like New",
    "Good",
    "Fair"
]

COLLEGE_NAME = os.environ.get(
    "COLLEGE_NAME",
    "Vishwakarma Institute of Technology"
)

ADMIN_EMAILS = {
    email.strip().lower()
    for email in os.environ.get(
        "ADMIN_EMAILS", ""
    ).split(",")
    if email.strip()
}


# ============================================================
# 4. DATABASE CONNECTION
# ============================================================


# pg8000 compatibility layer: keeps the existing conn.execute(...),
# dict-style rows, and psycopg-like exception handling used below.
class DatabaseError(Exception):
    pass


class DatabaseIntegrityError(DatabaseError):
    pass


class DatabaseUniqueViolation(DatabaseIntegrityError):
    pass


class DictCursor:
    def __init__(self, cursor):
        self._cursor = cursor

    @property
    def rowcount(self):
        return self._cursor.rowcount

    def _as_dict(self, row):
        if row is None:
            return None
        columns = [column[0] for column in (self._cursor.description or [])]
        return dict(zip(columns, row))

    def fetchone(self):
        return self._as_dict(self._cursor.fetchone())

    def fetchall(self):
        return [self._as_dict(row) for row in self._cursor.fetchall()]


class DatabaseConnection:
    def __init__(self, connection):
        self._connection = connection

    def execute(self, query, params=None):
        cursor = self._connection.cursor()
        try:
            cursor.execute(query, params or ())
        except pg8000_dbapi.IntegrityError as exc:
            cursor.close()
            # PostgreSQL SQLSTATE 23505 means unique_violation.
            details = exc.args[0] if exc.args else {}
            sqlstate = details.get("C") if isinstance(details, dict) else None
            if sqlstate == "23505":
                raise DatabaseUniqueViolation(str(exc)) from exc
            raise DatabaseIntegrityError(str(exc)) from exc
        except pg8000_dbapi.DatabaseError as exc:
            cursor.close()
            raise DatabaseError(str(exc)) from exc
        return DictCursor(cursor)

    def commit(self):
        return self._connection.commit()

    def rollback(self):
        return self._connection.rollback()

    def close(self):
        return self._connection.close()


def get_db():
    """Open a PostgreSQL connection to Neon."""
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not configured.")
    parsed_url = urlparse(DATABASE_URL)
    if parsed_url.scheme not in ("postgres", "postgresql"):
        raise RuntimeError("DATABASE_URL must be a PostgreSQL connection URL.")
    connection = pg8000_dbapi.connect(
        user=unquote(parsed_url.username or ""),
        password=unquote(parsed_url.password or ""),
        host=parsed_url.hostname,
        port=parsed_url.port or 5432,
        database=(parsed_url.path or "/").lstrip("/"),
        ssl_context=True,
        timeout=20,
    )
    return DatabaseConnection(connection)

@app.context_processor
def inject_admin_sidebar_counts():

    if not session.get("admin_id"):
        return {"admin_pending_count": 0}

    conn = get_db()

    try:
        result = conn.execute("""
            SELECT COUNT(*) AS total
            FROM users
            WHERE verification_status = 'pending'
              AND email_verified = 1
        """).fetchone()

        return {
            "admin_pending_count": result["total"] or 0
        }

    except Exception:
        app.logger.exception("Unable to fetch admin sidebar counts.")
        return {"admin_pending_count": 0}

    finally:
        conn.close()



# ============================================================
# 5. DATABASE INITIALIZATION AND MIGRATION
# ============================================================

def create_table():

    conn = get_db()

    try:
        # Migration imported explicit IDs; enable generated IDs for new records.
        for table_name in ("users", "admins", "items"):
            identity = conn.execute(
                """SELECT is_identity FROM information_schema.columns
                   WHERE table_schema = current_schema()
                     AND table_name = %s AND column_name = 'id'""",
                (table_name,)
            ).fetchone()
            if identity and identity["is_identity"] == "NO":
                conn.execute(
                    f'ALTER TABLE "{table_name}" ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY'
                )

        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (

                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,

                name TEXT NOT NULL,

                email TEXT NOT NULL UNIQUE,

                branch TEXT NOT NULL DEFAULT 'Unspecified',

                year TEXT NOT NULL DEFAULT 'Unspecified',

                roll TEXT NOT NULL,

                password TEXT NOT NULL,

                UNIQUE(branch, roll)
            )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS admins (
        id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        name TEXT NOT NULL,
        email TEXT NOT NULL UNIQUE,
        password TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
        """)

        # Existing database migration
        columns = {
            row["name"]
            for row in conn.execute(
                "SELECT column_name AS name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'users'"
            ).fetchall()
        }

        new_columns = {

            "college_name": "TEXT",

            "student_id_number": "TEXT",

            "id_card_path": "TEXT",

            "email_verified": "INTEGER NOT NULL DEFAULT 0",

            "verification_status":
                "TEXT NOT NULL DEFAULT 'pending'",

            "verified_at": "TEXT",

            "otp_hash": "TEXT",

            "otp_expiry": "TEXT",

            "otp_attempts": "INTEGER NOT NULL DEFAULT 0",

            "otp_last_sent": "TEXT",
            "login_otp_hash": "TEXT",
            "login_otp_expiry": "TEXT",
            "login_otp_attempts": "INTEGER NOT NULL DEFAULT 0",
            "login_otp_last_sent": "TEXT",
            "is_active": "BOOLEAN NOT NULL DEFAULT TRUE"

        }

        for column, definition in new_columns.items():

            if column not in columns:

                conn.execute(f"""
                    ALTER TABLE users
                    ADD COLUMN {column} {definition}
                """)

        # Student ID number uniqueness
        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS
            idx_users_student_id
            ON users(student_id_number)
            WHERE student_id_number IS NOT NULL
            AND student_id_number != ''
        """)

        # Items table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS items (

                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,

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

        item_columns = {
            row["name"]
            for row in conn.execute(
                "SELECT column_name AS name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'items'"
            ).fetchall()
        }
        if "image_url" not in item_columns:
            conn.execute("""
            ALTER TABLE items
            ADD COLUMN image_url TEXT
            """)

        if "item_condition" not in item_columns:

            conn.execute("""
                ALTER TABLE items
                ADD COLUMN item_condition
                TEXT NOT NULL DEFAULT 'Good'
            """)

        if "availability" not in item_columns:

            conn.execute("""
                ALTER TABLE items
                ADD COLUMN availability
                TEXT NOT NULL DEFAULT 'Available'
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

        # Indexes
        conn.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_items_availability
            ON items(availability)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_items_owner
            ON items(owner_id)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_users_email
            ON users(email)
        """)

        for table_name in ("users", "admins", "items"):
            conn.execute(
                f"SELECT setval(pg_get_serial_sequence('\"{table_name}\"', 'id'), "
                f"GREATEST(COALESCE((SELECT MAX(id) FROM \"{table_name}\"), 1), 1), "
                f"EXISTS (SELECT 1 FROM \"{table_name}\"))"
            )

                # Borrow requests table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS borrow_requests (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                item_id BIGINT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
                requester_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                owner_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'accepted', 'rejected')),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Add request-period and purpose fields to existing installations.
        request_columns = {
            row["name"]
            for row in conn.execute("""
                SELECT column_name AS name
                FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = 'borrow_requests'
            """).fetchall()
        }
        request_new_columns = {
            "pickup_date": "DATE",
            "return_date": "DATE",
            "purpose": "TEXT",
            "message": "TEXT",
        }
        for column, definition in request_new_columns.items():
            if column not in request_columns:
                conn.execute(
                    f"ALTER TABLE borrow_requests ADD COLUMN {column} {definition}"
                )

        CREATE_REQUEST_INDEXES = [
            """
            CREATE INDEX IF NOT EXISTS idx_borrow_requests_owner
            ON borrow_requests(owner_id, status)
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_borrow_requests_requester
            ON borrow_requests(requester_id, status)
            """,
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_one_pending_request
            ON borrow_requests(item_id, requester_id)
            WHERE status = 'pending'
            """
        ]

        for statement in CREATE_REQUEST_INDEXES:
            conn.execute(statement)
                    # Categories table for admin category management
        conn.execute("""
            CREATE TABLE IF NOT EXISTS categories (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                is_active BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Seed the default categories
        default_categories = [
            "Books",
            "Electronics",
            "Stationery",
            "Sports",
            "Other"
        ]

        for category_name in default_categories:
            conn.execute("""
                INSERT INTO categories (name)
                VALUES (%s)
                ON CONFLICT (name) DO NOTHING
            """, (category_name,))

        conn.commit()

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


# ============================================================
# 6. EMAIL CONFIGURATION
# ============================================================

def send_email(recipient, subject, body):

    host = os.environ.get("MAIL_SERVER")

    username = os.environ.get("MAIL_USERNAME")

    password = os.environ.get(
        "MAIL_PASSWORD", ""
    ).replace(" ", "")

    sender = os.environ.get(
        "MAIL_DEFAULT_SENDER",
        username or ""
    )

    port = int(
        os.environ.get("MAIL_PORT", "587")
    )

    if not all([
        host,
        username,
        password,
        sender
    ]):

        raise ValueError(
            "Email configuration is missing in .env"
        )

    msg = EmailMessage()

    msg["Subject"] = subject

    msg["From"] = sender

    msg["To"] = recipient

    msg.set_content(body)

    with smtplib.SMTP(host, port, timeout=20) as smtp:
        smtp.set_debuglevel(1)
        smtp.ehlo()
        smtp.starttls()
        smtp.ehlo()
        smtp.login(username, password)
        smtp.send_message(msg)


# ============================================================
# 7. PASSWORD RESET CONFIGURATION
# ============================================================

def reset_serializer():

    return URLSafeTimedSerializer(
        app.secret_key,
        salt="borrowbuddy-password-reset"
    )


# ============================================================
# 8. SEND PASSWORD RESET EMAIL
# ============================================================

def send_reset_email(recipient, reset_url):

    send_email(
        recipient,
        "BorrowBuddy - Password Reset",
        f"""
Hello,

We received a request to reset your BorrowBuddy password.

Use the link below:

{reset_url}

This link expires in 30 minutes.

If you did not request this, ignore this email.

Regards,
BorrowBuddy Team
"""
    )


# ============================================================
# 9. STUDENT EMAIL OTP SYSTEM
# ============================================================

def send_student_otp(user_id, email):

    conn = get_db()

    try:

        user = conn.execute("""
            SELECT otp_last_sent
            FROM users
            WHERE id = %s
        """, (user_id,)).fetchone()

        if user and user["otp_last_sent"]:

            last_sent = datetime.fromisoformat(
                user["otp_last_sent"]
            )

            if datetime.utcnow() - last_sent < timedelta(seconds=60):

                return False, "Please wait 60 seconds before requesting another OTP."

        otp = str(
            secrets.randbelow(900000) + 100000
        )

        otp_hash = generate_password_hash(
        otp,
        method="pbkdf2:sha256",
        salt_length=16
)

        expiry = (
            datetime.utcnow()
            + timedelta(minutes=OTP_EXPIRY_MINUTES)
        ).isoformat()

        sent_at = datetime.utcnow().isoformat()

        send_email(
            email,
            "BorrowBuddy - Student Email Verification",
            f"""
Hello,

Your BorrowBuddy email verification OTP is:

{otp}

This OTP expires in 10 minutes.

Do not share this OTP with anyone.

Regards,
BorrowBuddy Team
"""
        )

        conn.execute("""
            UPDATE users

            SET
                otp_hash = %s,
                otp_expiry = %s,
                otp_attempts = 0,
                otp_last_sent = %s

            WHERE id = %s
        """, (
            otp_hash,
            expiry,
            sent_at,
            user_id
        ))

        conn.commit()

        return True, "OTP sent successfully."

    finally:

        conn.close()


def send_login_otp(user_id, email):
    """Generate and email a separate OTP for student login."""
    conn = get_db()
    try:
        user = conn.execute(
            "SELECT login_otp_last_sent FROM users WHERE id = %s",
            (user_id,)
        ).fetchone()

        if user and user["login_otp_last_sent"]:
            last_sent = datetime.fromisoformat(user["login_otp_last_sent"])
            if datetime.utcnow() - last_sent < timedelta(seconds=60):
                return False, "Please wait 60 seconds before requesting another login OTP."

        otp = str(secrets.randbelow(900000) + 100000)
        otp_hash = generate_password_hash(
            otp, method="pbkdf2:sha256", salt_length=16
        )
        sent_at = datetime.utcnow()
        expiry = (sent_at + timedelta(minutes=OTP_EXPIRY_MINUTES)).isoformat()

        send_email(
            email,
            "BorrowBuddy - Login Verification OTP",
            f"""Hello,

Your BorrowBuddy login OTP is:

{otp}

This OTP expires in {OTP_EXPIRY_MINUTES} minutes.
Do not share this OTP with anyone.

Regards,
BorrowBuddy Team
"""
        )

        conn.execute("""
            UPDATE users
            SET login_otp_hash = %s,
                login_otp_expiry = %s,
                login_otp_attempts = 0,
                login_otp_last_sent = %s
            WHERE id = %s
        """, (otp_hash, expiry, sent_at.isoformat(), user_id))
        conn.commit()
        return True, "Login OTP sent to your registered email address."
    finally:
        conn.close()


# ============================================================
# 10. LOGIN REQUIRED DECORATOR
# ============================================================

def login_required(route_function):

    @wraps(route_function)
    def wrapper(*args, **kwargs):

        user_id = session.get("user_id")
        if not user_id:
            flash("Please login first.")
            return redirect(url_for("login"))

        conn = get_db()
        try:
            user = conn.execute(
                "SELECT is_active FROM users WHERE id = %s",
                (user_id,)
            ).fetchone()
        finally:
            conn.close()

        if not user or not user["is_active"]:
            session.clear()
            flash("Your account is no longer active. Please contact the administrator.")
            return redirect(url_for("login"))

        return route_function(*args, **kwargs)

    return wrapper


# ============================================================
# 11. VERIFIED STUDENT DECORATOR
# ============================================================

def student_verified_required(route_function):

    @wraps(route_function)
    @login_required
    def wrapper(*args, **kwargs):

        conn = get_db()

        try:

            user = conn.execute("""
                SELECT
                    email_verified,
                    verification_status

                FROM users

                WHERE id = %s
            """, (
                session["user_id"],
            )).fetchone()

        finally:

            conn.close()

        if not user:

            session.clear()

            return redirect(url_for("login"))

        if not user["email_verified"]:

            flash("Please verify your college email first.")

            return redirect(
                url_for("verify_student")
            )

        if user["verification_status"] != "verified":

            flash(
                "Your student verification is awaiting admin approval."
            )

            return redirect(
                url_for("verification_status")
            )

        return route_function(*args, **kwargs)

    return wrapper


# ============================================================
# 12. ADMIN REQUIRED DECORATOR
# ============================================================

def admin_required(route_function):

    @wraps(route_function)
    def wrapper(*args, **kwargs):

        if "admin_id" not in session:
            return redirect(url_for("admin_login"))

        conn = get_db()

        try:
            admin = conn.execute(
                "SELECT id FROM admins WHERE id = %s",
                (session["admin_id"],)
            ).fetchone()
        finally:
            conn.close()

        if not admin:
            session.clear()
            return redirect(url_for("admin_login"))

        return route_function(*args, **kwargs)

    return wrapper
admin_portal = Blueprint("admin_portal", __name__, url_prefix="/admin")


@admin_portal.route("/categories")
@admin_required
def categories():
    conn = get_db()
    try:
        rows = conn.execute("""
            SELECT c.id, c.name, c.is_active,
                   COUNT(i.id) AS listing_count
            FROM categories c
            LEFT JOIN items i
                ON LOWER(i.category) = LOWER(c.name)
            GROUP BY c.id, c.name, c.is_active
            ORDER BY LOWER(c.name)
        """).fetchall()

        return render_template(
            "admin_portal.html",
            page="categories",
            rows=rows
        )
    finally:
        conn.close()


@admin_portal.route("/categories/add", methods=["POST"])
@admin_required
def add_category():
    name = request.form.get("name", "").strip()

    if not name or len(name) > 40:
        flash("Enter a valid category name.")
        return redirect(url_for("admin_portal.categories"))

    conn = get_db()
    try:
        existing = conn.execute(
            "SELECT id FROM categories WHERE LOWER(name) = LOWER(%s)",
            (name,)
        ).fetchone()

        if existing:
            flash("This category already exists.")
        else:
            conn.execute(
                "INSERT INTO categories (name) VALUES (%s)",
                (name,)
            )
            conn.commit()
            flash("Category added successfully.")

    except Exception:
        conn.rollback()
        flash("Could not add category.")
    finally:
        conn.close()

    return redirect(url_for("admin_portal.categories"))


@admin_portal.route("/categories/<int:category_id>/toggle", methods=["POST"])
@admin_required
def toggle_category(category_id):
    conn = get_db()
    try:
        result = conn.execute("""
            UPDATE categories
            SET is_active = NOT is_active
            WHERE id = %s
            RETURNING name, is_active
        """, (category_id,)).fetchone()

        if result:
            conn.commit()
            flash("Category visibility updated.")
        else:
            flash("Category not found.")

    except Exception:
        conn.rollback()
        flash("Could not update category.")
    finally:
        conn.close()

    return redirect(url_for("admin_portal.categories"))

# ============================================================
# 13. FILE VALIDATION
# ============================================================

def allowed_file(filename):

    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower()
        in ALLOWED_EXTENSIONS
    )


import os
import re

def save_student_id(file_storage, student_id_number):
    extension = os.path.splitext(file_storage.filename)[1].lower()

    if extension not in [".jpg", ".jpeg", ".png", ".webp"]:
        raise ValueError("Invalid student ID image format")

    safe_student_id = re.sub(
        r"[^a-zA-Z0-9_-]", "",
        student_id_number.strip()
    )

    if not safe_student_id:
        raise ValueError("Invalid Student ID Number")

    return upload_to_supabase(
        file_storage,
        bucket=STUDENT_IDS_BUCKET,
        folder=safe_student_id
    )



# ============================================================
# 14. HOME PAGE
# ============================================================

@app.route("/")
def home():

    conn = get_db()

    try:

        stats = conn.execute("""

            SELECT

                COUNT(*) AS available_items,

                SUM(
                    CASE
                        WHEN owner_id = %s
                        THEN 1
                        ELSE 0
                    END
                ) AS my_listings

            FROM items

            WHERE availability = 'Available'

        """, (
            session.get("user_id", -1),
        )).fetchone()

        recent_items = conn.execute("""

            SELECT
                items.*,
                users.name AS owner_name

            FROM items

            JOIN users
                ON items.owner_id = users.id

            WHERE items.availability = 'Available'
              AND users.is_active = TRUE
              AND users.verification_status = 'verified'

            ORDER BY items.created_at DESC

            LIMIT 6

        """).fetchall()

    finally:

        conn.close()

    return render_template(

        "index.html",

        available_items=stats["available_items"] or 0,

        my_listings=stats["my_listings"] or 0,

        recent_items=recent_items

    )


# ============================================================
# 15. STUDENT REGISTRATION
# ============================================================

@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        name = " ".join(request.form.get("name", "").split())
        email = request.form.get("email", "").strip().lower()
        branch = request.form.get("branch", "").strip().upper()
        year = request.form.get("year", "").strip()
        roll = request.form.get("roll", "").strip().upper()
        college_name = request.form.get("college_name", COLLEGE_NAME).strip()
        student_id_number = request.form.get("student_id_number", "").strip().upper()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        id_card = request.files.get("student_id_card")

        # Validate submitted form data before opening a database connection.
        if not all([
            name, email, branch, year, roll, college_name,
            student_id_number, password, confirm_password
        ]):
            flash("Please fill all required fields.")
            return redirect(url_for("register"))

        if len(name) > 100 or len(college_name) > 150:
            flash("Name or college name is too long.")
            return redirect(url_for("register"))

        if len(email) > 254 or not re.fullmatch(
            r"[^\s@]+@[^\s@]+\.[^\s@]+", email
        ):
            flash("Please enter a valid email address.")
            return redirect(url_for("register"))

        if branch not in BRANCH_OPTIONS:
            flash("Please select a valid branch.")
            return redirect(url_for("register"))

        if year not in YEAR_OPTIONS:
            flash("Please select a valid academic batch.")
            return redirect(url_for("register"))

        if len(roll) > 30 or len(student_id_number) > 50:
            flash("Invalid roll number or student ID number.")
            return redirect(url_for("register"))

        if password != confirm_password:
            flash("Passwords do not match.")
            return redirect(url_for("register"))

        if len(password) < 8:
            flash("Password must contain at least 8 characters.")
            return redirect(url_for("register"))

        if not id_card or not id_card.filename:
            flash("Please upload your college ID card.")
            return redirect(url_for("register"))

        if not allowed_file(id_card.filename):
            flash("Upload a JPG, JPEG, PNG or WEBP ID card.")
            return redirect(url_for("register"))

        conn = get_db()
        saved_file = None
        user_id = None

        # Phase 1: save the account. Email delivery is deliberately kept
        # outside this transaction so an SMTP failure cannot undo/obscure
        # a successfully created account or delete its ID-card file.
        try:
            existing_email = conn.execute(
                "SELECT id FROM users WHERE email = %s", (email,)
            ).fetchone()
            if existing_email:
                flash("This email is already registered.")
                return redirect(url_for("register"))

            existing_roll = conn.execute(
                "SELECT id FROM users WHERE branch = %s AND roll = %s",
                (branch, roll)
            ).fetchone()
            if existing_roll:
                flash(f"Roll number {roll} is already registered in {branch}.")
                return redirect(url_for("register"))

            existing_student_id = conn.execute(
                "SELECT id FROM users WHERE student_id_number = %s",
                (student_id_number,)
            ).fetchone()
            if existing_student_id:
                flash("This student ID number is already registered.")
                return redirect(url_for("register"))

            saved_file = save_student_id(id_card, student_id_number)

            cursor = conn.execute("""
                INSERT INTO users
                (
                    name, email, branch, year, roll, password,
                    college_name, student_id_number, id_card_path,
                    email_verified, verification_status
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 0, 'pending')
                RETURNING id
            """, (
                name,
                email,
                branch,
                year,
                roll,
                generate_password_hash(password, method="pbkdf2:sha256"),
                college_name,
                student_id_number,
                saved_file
            ))

            user_id = cursor.fetchone()["id"]
            conn.commit()

        except DatabaseIntegrityError:
            conn.rollback()
            flash(
                "This email, student ID or branch and roll number "
                "is already registered."
            )
            return redirect(url_for("register"))

        except Exception:
            conn.rollback()
            app.logger.exception("Registration database/file step failed.")
            flash("Unable to create your account. Please try again.")
            return redirect(url_for("register"))

        finally:
            conn.close()

        # Phase 2: establish the session and send the verification OTP.
        # If SMTP is down, the account remains created and the user can
        # request another OTP from the verification page.
        session.clear()
        session["user_id"] = user_id
        session["user_name"] = name

        try:
            success, message = send_student_otp(user_id, email)
        except Exception:
            app.logger.exception("Registration succeeded, but OTP email delivery failed.")
            flash(
                "Your account was created, but the verification email could not be sent. "
                "Please use Resend OTP on the next page."
            )
            return redirect(url_for("verify_student"))

        if not success:
            flash(message)
            return redirect(url_for("verify_student"))

        flash("Account created! Verify your email using the OTP.")
        return redirect(url_for("verify_student"))

    return render_template(
        "register.html",
        year_options=YEAR_OPTIONS,
        branch_options=BRANCH_OPTIONS,
        college_name=COLLEGE_NAME
    )


# ============================================================
# 16. STUDENT EMAIL VERIFICATION
# ============================================================

@app.route("/verify-student", methods=["GET", "POST"])
@login_required
def verify_student():

    conn = get_db()

    try:

        user = conn.execute("""
            SELECT
                id,
                name,
                email,
                email_verified,
                verification_status

            FROM users

            WHERE id = %s
        """, (
            session["user_id"],
        )).fetchone()

    finally:

        conn.close()

    if not user:

        session.clear()

        return redirect(url_for("login"))

    if user["email_verified"]:

        return redirect(
            url_for("verification_status")
        )

    if request.method == "POST":

        otp = request.form.get(
            "otp", ""
        ).strip()

        if not re.fullmatch(r"\d{6}", otp):

            flash("Enter a valid six-digit OTP.")

            return redirect(url_for("verify_student"))

        conn = get_db()

        try:

            record = conn.execute("""
                SELECT
                    otp_hash,
                    otp_expiry,
                    otp_attempts

                FROM users

                WHERE id = %s
            """, (
                session["user_id"],
            )).fetchone()

            if not record or not record["otp_hash"]:

                flash("Please request a new OTP.")

                return redirect(url_for("verify_student"))

            if record["otp_attempts"] >= MAX_OTP_ATTEMPTS:

                conn.execute("""
                    UPDATE users
                    SET otp_hash = NULL,
                        otp_expiry = NULL
                    WHERE id = %s
                """, (
                    session["user_id"],
                ))

                conn.commit()

                flash("Too many incorrect attempts. Request a new OTP.")

                return redirect(url_for("verify_student"))

            expiry = datetime.fromisoformat(
                record["otp_expiry"]
            )

            if datetime.utcnow() > expiry:

                flash("OTP expired. Please request a new one.")

                return redirect(url_for("verify_student"))

            if not check_password_hash(
                record["otp_hash"],
                otp
            ):

                conn.execute("""
                    UPDATE users
                    SET otp_attempts = otp_attempts + 1
                    WHERE id = %s
                """, (
                    session["user_id"],
                ))

                conn.commit()

                flash("Incorrect OTP.")

                return redirect(url_for("verify_student"))

            conn.execute("""
                UPDATE users

                SET
                    email_verified = 1,
                    otp_hash = NULL,
                    otp_expiry = NULL,
                    otp_attempts = 0,
                    verification_status = 'pending'

                WHERE id = %s
            """, (
                session["user_id"],
            ))

            conn.commit()

            flash(
                "Email verified! Your ID card is now awaiting admin approval."
            )

            return redirect(
                url_for("verification_status")
            )

        finally:

            conn.close()

    return render_template(
        "verify_email.html",
        user=user
    )


# ============================================================
# 17. RESEND OTP
# ============================================================

@app.route("/resend-otp", methods=["POST"])
@login_required
def resend_otp():

    conn = get_db()

    try:

        user = conn.execute("""
            SELECT id, email, email_verified
            FROM users
            WHERE id = %s
        """, (
            session["user_id"],
        )).fetchone()

    finally:

        conn.close()

    if not user:

        return redirect(url_for("login"))

    if user["email_verified"]:

        return redirect(
            url_for("verification_status")
        )

    try:

        success, message = send_student_otp(
            user["id"],
            user["email"]
        )

        flash(message)

    except Exception:

        app.logger.exception("OTP resend failed.")

        flash("Unable to send OTP. Please try again later.")

    return redirect(
        url_for("verify_student")
    )


# ============================================================
# 18. VERIFICATION STATUS
# ============================================================

@app.route("/verification-status")
@login_required
def verification_status():

    conn = get_db()

    try:

        user = conn.execute("""
            SELECT
                name,
                email,
                email_verified,
                verification_status

            FROM users

            WHERE id = %s
        """, (
            session["user_id"],
        )).fetchone()

    finally:

        conn.close()

    if not user:

        session.clear()

        return redirect(url_for("login"))

    return render_template(
        "verification_status.html",
        user=user
    )


# ============================================================
# ============================================================
# 19. ADMIN VERIFICATION DASHBOARD
# ============================================================

@app.route("/admin/verifications")
@admin_required
def admin_verifications():

    conn = get_db()

    try:
        pending_users = conn.execute("""
            SELECT
                id, name, email, college_name, branch,
                year, roll, student_id_number, email_verified
            FROM users
            WHERE verification_status = 'pending'
              AND email_verified = 1
            ORDER BY id DESC
        """).fetchall()

        verified_count = conn.execute("""
            SELECT COUNT(*) AS total
            FROM users
            WHERE verification_status = 'verified'
              AND is_active = TRUE
        """).fetchone()["total"]

    finally:
        conn.close()

    return render_template(
        "admin_verifications.html",
        pending_users=pending_users,
        verified_count=verified_count
    )
# ============================================================
# ADMIN - REJECTED STUDENTS (SEPARATE PAGE)
# ============================================================

@app.route("/admin/rejected-students")
@admin_required
def rejected_students():
    conn = get_db()
    try:
        students = conn.execute("""
            SELECT
                id, name, email, college_name, branch,
                year, roll, student_id_number
            FROM users
            WHERE verification_status = 'rejected'
            ORDER BY id DESC
        """).fetchall()
    finally:
        conn.close()

    return render_template("rejected_students.html", students=students)


# ============================================================
# ADMIN - VERIFIED STUDENTS HISTORY
# ============================================================

@app.route("/admin/verified-students")
@admin_required
def verified_students():

    conn = get_db()

    try:
        students = conn.execute("""
            SELECT
                id,
                name,
                email,
                college_name,
                branch,
                year,
                roll,
                student_id_number,
                verified_at
            FROM users
            WHERE verification_status = 'verified'
              AND is_active = TRUE
            ORDER BY verified_at DESC NULLS LAST, id DESC
        """).fetchall()

    finally:
        conn.close()

    return render_template(
        "verified_students.html",
        students=students
    )


@app.route("/admin/deactivate-student/<int:user_id>", methods=["POST"])
@admin_required
def deactivate_student(user_id):
    """Deactivate a verified student while preserving borrowing history."""
    conn = get_db()
    try:
        student = conn.execute("""
            SELECT id, name, verification_status, is_active
            FROM users
            WHERE id = %s
            FOR UPDATE
        """, (user_id,)).fetchone()

        if not student:
            flash("Student account not found.")
            return redirect(url_for("verified_students"))

        if student["verification_status"] != "verified":
            flash("Only verified student accounts can be deactivated here.")
            return redirect(url_for("verified_students"))

        if not student["is_active"]:
            flash("This student account is already inactive.")
            return redirect(url_for("verified_students"))

        conn.execute("""
            UPDATE users
            SET is_active = FALSE,
                login_otp_hash = NULL,
                login_otp_expiry = NULL,
                login_otp_attempts = 0
            WHERE id = %s
        """, (user_id,))

        # Hide all listings owned by this student without deleting history.
        conn.execute("""
            UPDATE items
            SET availability = 'Unavailable'
            WHERE owner_id = %s
        """, (user_id,))

        # Cancel pending requests involving the deactivated student.
        conn.execute("""
            UPDATE borrow_requests
            SET status = 'rejected',
                updated_at = CURRENT_TIMESTAMP
            WHERE status = 'pending'
              AND (owner_id = %s OR requester_id = %s)
        """, (user_id, user_id))

        conn.commit()
        flash(
            f"{student['name']}'s account has been deactivated. "
            "Their listings are hidden and borrowing history is preserved."
        )

    except Exception:
        conn.rollback()
        app.logger.exception("Student account deactivation failed.")
        flash("Unable to deactivate this student account.")
    finally:
        conn.close()

    return redirect(url_for("verified_students"))

@app.route(
    "/admin/delete-student-permanently/<int:user_id>",
    methods=["POST"]
)
@admin_required
def delete_student_permanently(user_id):
    """Permanently delete a verified student and associated database records."""

    conn = get_db()
    student = None
    id_card_path = None

    try:
        student = conn.execute("""
            SELECT id, name, verification_status, id_card_path
            FROM users
            WHERE id = %s
            FOR UPDATE
        """, (user_id,)).fetchone()

        if not student:
            flash("Student account not found.")
            return redirect(url_for("verified_students"))

        if student["verification_status"] != "verified":
            flash("Only verified student accounts can be permanently deleted here.")
            return redirect(url_for("verified_students"))

        id_card_path = student["id_card_path"]

        # Remove borrow requests involving this student.
        conn.execute("""
            DELETE FROM borrow_requests
            WHERE owner_id = %s OR requester_id = %s
        """, (user_id, user_id))

        # Remove items owned by this student.
        conn.execute("""
            DELETE FROM items
            WHERE owner_id = %s
        """, (user_id,))

        # Finally remove the student account.
        conn.execute("""
            DELETE FROM users
            WHERE id = %s
        """, (user_id,))

        conn.commit()

    except Exception:
        conn.rollback()
        app.logger.exception("Permanent student deletion failed.")
        flash("Unable to permanently delete this student account.")
        return redirect(url_for("verified_students"))

    finally:
        conn.close()

    # Remove the private student ID document from Supabase.
    storage_warning = False

    if id_card_path:
        try:
            get_supabase().storage.from_(STUDENT_IDS_BUCKET).remove(
                [id_card_path]
            )
        except Exception:
            storage_warning = True
            app.logger.exception(
                "Student account was deleted, but ID document cleanup failed."
            )

    if storage_warning:
        flash(
            f"{student['name']}'s account was permanently deleted, "
            "but their uploaded ID document could not be removed from storage."
        )
    else:
        flash(
            f"{student['name']}'s account and associated database records "
            "were permanently deleted."
        )

    return redirect(url_for("verified_students"))



# ============================================================
# 20. ADMIN VIEW STUDENT ID CARD
# ============================================================

@app.route("/admin/student-id/<int:user_id>")
@admin_required
def view_student_id(user_id):

    conn = get_db()

    try:

        user = conn.execute("""
            SELECT id_card_path
            FROM users
            WHERE id = %s
        """, (
            user_id,
        )).fetchone()

    finally:

        conn.close()

    if not user or not user["id_card_path"]:

        abort(404)

    try:
        signed_result = get_supabase().storage.from_(STUDENT_IDS_BUCKET).create_signed_url(
            user["id_card_path"],
            300
        )
        signed_url = (
            signed_result.get("signedURL")
            or signed_result.get("signedUrl")
            or signed_result.get("signed_url")
        )
        if not signed_url:
            app.logger.error("Supabase did not return a signed URL for student ID %s", user_id)
            abort(502)
        return redirect(signed_url)
    except Exception:
        app.logger.exception("Unable to create private student ID URL for user %s", user_id)
        abort(502)


# ============================================================
# 21. ADMIN APPROVE STUDENT
# ============================================================

@app.route(
    "/admin/approve-student/<int:user_id>",
    methods=["POST"]
)
@admin_required
def approve_student(user_id):

    conn = get_db()

    try:

        user = conn.execute("""
            SELECT email_verified, verification_status
            FROM users
            WHERE id = %s
        """, (
            user_id,
        )).fetchone()

        if not user:

            abort(404)

        if not user["email_verified"]:

            flash("Student must verify their email first.")

            return redirect(url_for("admin_verifications"))

        if user["verification_status"] != "pending":

            flash("This application has already been processed.")

            return redirect(url_for("admin_verifications"))

        conn.execute("""
            UPDATE users

            SET
                verification_status = 'verified',
                verified_at = %s

            WHERE id = %s
        """, (
            datetime.utcnow().isoformat(),
            user_id
        ))

        conn.commit()

        flash("Student successfully verified!")

    finally:

        conn.close()

    return redirect(
        url_for("admin_verifications")
    )


# ============================================================
# 22. ADMIN REJECT STUDENT
# ============================================================

@app.route(
    "/admin/reject-student/<int:user_id>",
    methods=["POST"]
)
@admin_required
def reject_student(user_id):

    conn = get_db()

    try:

        user = conn.execute("""
            SELECT verification_status
            FROM users
            WHERE id = %s
        """, (
            user_id,
        )).fetchone()

        if not user:

            abort(404)

        if user["verification_status"] != "pending":

            flash("This application has already been processed.")

            return redirect(url_for("admin_verifications"))

        conn.execute("""
            UPDATE users

            SET verification_status = 'rejected'

            WHERE id = %s
        """, (
            user_id,
        ))

        conn.commit()

        flash("Student verification rejected.")

    finally:

        conn.close()

    return redirect(
        url_for("admin_verifications")
    )


# ============================================================
# 23. FORGOT PASSWORD
# ============================================================

@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():

    if request.method == "POST":

        email = request.form.get(
            "email", ""
        ).strip().lower()

        if not re.fullmatch(
            r"[^\s@]+@[^\s@]+\.[^\s@]+",
            email
        ):

            flash("Please enter a valid email address.")

            return redirect(url_for("forgot_password"))

        conn = get_db()

        try:

            user = conn.execute("""
                SELECT id, email
                FROM users
                WHERE email = %s
            """, (
                email,
            )).fetchone()

        finally:

            conn.close()

        if user:

            token = reset_serializer().dumps({

                "user_id": user["id"],

                "email": user["email"]

            })

            reset_url = url_for(
                "reset_password",
                token=token,
                _external=True
            )

            try:

                send_reset_email(
                    user["email"],
                    reset_url
                )

            except Exception:

                app.logger.exception(
                    "Password reset email failed."
                )

                flash("Unable to send reset email. Please try again.")

                return redirect(url_for("forgot_password"))

        flash(
            "If your email is registered, a password reset link has been sent."
        )

        return redirect(url_for("login"))

    return render_template(
        "forgot_password.html"
    )


# ============================================================
# 24. RESET PASSWORD
# ============================================================

@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):

    try:

        data = reset_serializer().loads(
            token,
            max_age=1800
        )

    except SignatureExpired:

        flash("Password reset link expired.")

        return redirect(url_for("forgot_password"))

    except BadSignature:

        flash("Invalid password reset link.")

        return redirect(url_for("forgot_password"))

    if request.method == "POST":

        password = request.form.get(
            "password", ""
        )

        confirm_password = request.form.get(
            "confirm_password", ""
        )

        if len(password) < 8:

            flash("Password must contain at least 8 characters.")

            return redirect(
                url_for("reset_password", token=token)
            )

        if password != confirm_password:

            flash("Passwords do not match.")

            return redirect(
                url_for("reset_password", token=token)
            )

        conn = get_db()

        try:

            result = conn.execute("""
                UPDATE users

                SET password = %s

                WHERE id = %s
                AND email = %s
            """, (

                generate_password_hash(
                    password,
                    method="pbkdf2:sha256"
                ),

                data["user_id"],

                data["email"]

            ))

            conn.commit()

            if result.rowcount == 0:

                flash("Account not found.")

                return redirect(url_for("login"))

        finally:

            conn.close()

        flash("Password updated successfully!")

        return redirect(url_for("login"))

    return render_template(
        "reset_password.html"
    )


# ============================================================
# ADMIN LOGIN (separate page; uses an existing registered account)
# ============================================================

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    """Authenticate using the separate admins table and admin password hash."""
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        conn = get_db()
        try:
            admin = conn.execute(
                "SELECT id, name, email, password FROM admins WHERE email = %s",
                (email,)
            ).fetchone()
        finally:
            conn.close()

        if not admin or not check_password_hash(admin["password"], password):
            flash("Invalid administrator email or password.")
            return redirect(url_for("admin_login"))

        session.clear()
        session["admin_id"] = admin["id"]
        session["admin_name"] = admin["name"]
        return redirect(url_for("admin_verifications"))

    return render_template("admin_login.html")


# ============================================================
# 25. STUDENT LOGIN
# ============================================================

@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        conn = get_db()
        try:
            user = conn.execute("""
                SELECT id, name, email, password, is_active
                FROM users
                WHERE email = %s
            """, (email,)).fetchone()
        finally:
            conn.close()

        if not user or not check_password_hash(user["password"], password):
            flash("Invalid email or password.")
            return redirect(url_for("login"))

        if not user["is_active"]:
            flash("This account is no longer active. Please contact the administrator.")
            return redirect(url_for("login"))

        # User is not authenticated until the OTP is verified.
        session.clear()
        session["pending_login_user_id"] = user["id"]

        try:
            success, message = send_login_otp(user["id"], user["email"])
        except Exception:
            session.clear()
            app.logger.exception("Login OTP email failed.")
            flash("Unable to send login OTP. Check email configuration and try again.")
            return redirect(url_for("login"))

        if not success:
            session.clear()
            flash(message)
            return redirect(url_for("login"))

        flash(message)
        return redirect(url_for("verify_login_otp"))

    return render_template("login.html")


@app.route("/login-otp", methods=["GET", "POST"])
def verify_login_otp():

    pending_user_id = session.get("pending_login_user_id")
    if not pending_user_id:
        flash("Please enter your email and password first.")
        return redirect(url_for("login"))

    if request.method == "POST":
        otp = request.form.get("otp", "").strip()
        if not re.fullmatch(r"\d{6}", otp):
            flash("Enter a valid six-digit OTP.")
            return redirect(url_for("verify_login_otp"))

        conn = get_db()
        try:
            user = conn.execute("""
                SELECT id, name, email, email_verified,
                       verification_status, login_otp_hash,
                       login_otp_expiry, login_otp_attempts, is_active
                FROM users
                WHERE id = %s
            """, (pending_user_id,)).fetchone()

            if not user or not user["is_active"]:
                session.pop("pending_login_user_id", None)
                flash("This account is no longer active. Please contact the administrator.")
                return redirect(url_for("login"))

            if not user["login_otp_hash"] or not user["login_otp_expiry"]:
                session.pop("pending_login_user_id", None)
                flash("Login OTP is unavailable. Please log in again.")
                return redirect(url_for("login"))

            if user["login_otp_attempts"] >= MAX_OTP_ATTEMPTS:
                conn.execute("""
                    UPDATE users
                    SET login_otp_hash = NULL, login_otp_expiry = NULL,
                        login_otp_attempts = 0
                    WHERE id = %s
                """, (pending_user_id,))
                conn.commit()
                session.pop("pending_login_user_id", None)
                flash("Too many incorrect attempts. Please log in again.")
                return redirect(url_for("login"))

            expiry = datetime.fromisoformat(user["login_otp_expiry"])
            if datetime.utcnow() > expiry:
                conn.execute("""
                    UPDATE users
                    SET login_otp_hash = NULL, login_otp_expiry = NULL
                    WHERE id = %s
                """, (pending_user_id,))
                conn.commit()
                session.pop("pending_login_user_id", None)
                flash("Login OTP expired. Please log in again.")
                return redirect(url_for("login"))

            if not check_password_hash(user["login_otp_hash"], otp):
                conn.execute("""
                    UPDATE users
                    SET login_otp_attempts = login_otp_attempts + 1
                    WHERE id = %s
                """, (pending_user_id,))
                conn.commit()
                flash("Incorrect OTP. Please try again.")
                return redirect(url_for("verify_login_otp"))

            conn.execute("""
                UPDATE users
                SET login_otp_hash = NULL, login_otp_expiry = NULL,
                    login_otp_attempts = 0
                WHERE id = %s
            """, (pending_user_id,))
            conn.commit()
        finally:
            conn.close()

        session.clear()
        session["user_id"] = user["id"]
        session["user_name"] = user["name"]
        flash("Login successful!")

        if not user["email_verified"]:
            return redirect(url_for("verify_student"))
        if user["verification_status"] != "verified":
            return redirect(url_for("verification_status"))
        return redirect(url_for("dashboard"))

    return render_template("login_otp.html")


@app.route("/login-otp/resend", methods=["POST"])
def resend_login_otp():

    pending_user_id = session.get("pending_login_user_id")
    if not pending_user_id:
        flash("Please log in again.")
        return redirect(url_for("login"))

    conn = get_db()
    try:
        user = conn.execute(
            "SELECT id, email, is_active FROM users WHERE id = %s",
            (pending_user_id,)
        ).fetchone()
    finally:
        conn.close()

    if not user or not user["is_active"]:
        session.pop("pending_login_user_id", None)
        flash("This account is no longer active. Please contact the administrator.")
        return redirect(url_for("login"))

    try:
        success, message = send_login_otp(user["id"], user["email"])
        flash(message)
    except Exception:
        app.logger.exception("Login OTP resend failed.")
        flash("Unable to resend login OTP. Please try again later.")

    return redirect(url_for("verify_login_otp"))


# ============================================================
# 26. STUDENT DASHBOARD
# ============================================================

@app.route("/dashboard")
@login_required
def dashboard():

    conn = get_db()

    try:

        user = conn.execute("""
            SELECT
                name,
                email,
                branch,
                year,
                roll,
                email_verified,
                verification_status,
                verified_at

            FROM users

            WHERE id = %s
        """, (
            session["user_id"],
        )).fetchone()

        if not user:

            session.clear()

            flash("Account not found. Please login again.")

            return redirect(url_for("login"))

        my_items = conn.execute("""
            SELECT *
            FROM items
            WHERE owner_id = %s
            ORDER BY created_at DESC
        """, (
            session["user_id"],
        )).fetchall()

        total_items = len(my_items)

        available_items = sum(
            1 for item in my_items
            if item["availability"] == "Available"
        )

        categories = conn.execute("""
            SELECT
                category,
                COUNT(*) AS total

            FROM items

            WHERE owner_id = %s

            GROUP BY category
        """, (
            session["user_id"],
        )).fetchall()

    finally:

        conn.close()

    return render_template(
        "dashboard.html",
        user=user,
        user_name=user["name"],
        my_items=my_items,
        total_items=total_items,
        available_items=available_items,
        categories=categories
    )


# ============================================================

# ============================================================
# 27. ADD / LIST AN ITEM
# ============================================================

def get_active_categories():
    conn = get_db()

    try:
        rows = conn.execute("""
            SELECT name
            FROM categories
            WHERE is_active = TRUE
            ORDER BY LOWER(name)
        """).fetchall()

        return [row["name"] for row in rows]

    finally:
        conn.close()


@app.route("/add-item", methods=["GET", "POST"])
@student_verified_required
def add_item():

    categories = get_active_categories()

    if request.method == "POST":

        title = request.form.get("title", "").strip()
        category = request.form.get("category", "").strip()
        description = request.form.get("description", "").strip()
        item_condition = request.form.get("item_condition", "").strip()

        if not all([title, category, description, item_condition]):
            flash("Please fill all item details.")
            return redirect(url_for("add_item"))

        if len(title) > 100:
            flash("Item name cannot exceed 100 characters.")
            return redirect(url_for("add_item"))

        if len(description) > 500:
            flash("Description cannot exceed 500 characters.")
            return redirect(url_for("add_item"))

        if category not in categories:
            flash("Please select a valid category.")
            return redirect(url_for("add_item"))

        if item_condition not in CONDITION_OPTIONS:
            flash("Please select a valid item condition.")
            return redirect(url_for("add_item"))

        item_image = request.files.get("item_image")

        if not item_image or not item_image.filename:
            flash("Please upload a photo of your item.")
            return redirect(url_for("add_item"))

        if not allowed_file(item_image.filename):
            flash("Only JPG, JPEG, PNG and WEBP images are allowed.")
            return redirect(url_for("add_item"))

        try:
            item_image_path = upload_to_supabase(
                item_image,
                bucket=ITEM_PHOTOS_BUCKET,
                folder="listings"
            )

            image_url = get_public_item_photo_url(item_image_path)

            if not image_url:
                raise RuntimeError(
                    "Supabase did not return a public item-photo URL."
                )

        except Exception:
            app.logger.exception("Supabase item-photo upload failed.")
            flash("Image upload failed. Please try again.")
            return redirect(url_for("add_item"))

        conn = get_db()

        try:
            conn.execute("""
                INSERT INTO items
                (
                    owner_id,
                    title,
                    category,
                    description,
                    item_condition,
                    availability,
                    image_url
                )
                VALUES (%s, %s, %s, %s, %s, 'Available', %s)
            """, (
                session["user_id"],
                title,
                category,
                description,
                item_condition,
                image_url
            ))

            conn.commit()

            flash("Your item has been listed successfully!")

        except DatabaseError:
            conn.rollback()
            app.logger.exception("Unable to add item.")
            flash("Unable to list your item. Please try again.")
            return redirect(url_for("add_item"))

        finally:
            conn.close()

        return redirect(url_for("explore"))

    return render_template(
        "add_item.html",
        categories=categories
    )


# ============================================================
# 28. EXPLORE CAMPUS ITEMS
# ============================================================

@app.route("/explore")
def explore():

    categories = get_active_categories()

    search = request.args.get("q", "").strip()
    category = request.args.get("category", "").strip()

    query = """
        SELECT
            items.*,
            users.name AS owner_name,
            users.branch AS owner_branch,
            users.year AS owner_year
        FROM items
        JOIN users
            ON items.owner_id = users.id
        WHERE items.availability = 'Available'
        AND users.verification_status = 'verified'
        AND users.is_active = TRUE
    """

    params = []

    if search:

        query += """
            AND (
                items.title LIKE %s
                OR items.description LIKE %s
                OR items.category LIKE %s
                OR users.name LIKE %s
            )
        """

        term = f"%{search}%"

        params.extend([
            term,
            term,
            term,
            term
        ])

    if category:

        if category not in categories:
            category = ""

        else:
            query += """
                AND items.category = %s
            """

            params.append(category)

    query += """
        ORDER BY items.created_at DESC
    """

    conn = get_db()

    try:
        items = conn.execute(
            query,
            params
        ).fetchall()

    finally:
        conn.close()

    return render_template(
        "explore.html",
        items=items,
        search=search,
        selected_category=category,
        categories=categories
    )


# ============================================================
# BORROW REQUEST
# ============================================================

# ============================================================

@app.route("/request-item/<int:item_id>", methods=["GET", "POST"])
@student_verified_required
def request_item(item_id):
    requester_id = session["user_id"]
    conn = get_db()
    try:
        item = conn.execute("""
            SELECT i.id, i.owner_id, i.title, i.category, i.description,
                   i.item_condition, i.image_url, i.availability,
                   u.name AS owner_name
            FROM items i
            JOIN users u ON u.id = i.owner_id
            WHERE i.id = %s
              AND u.is_active = TRUE
              AND u.verification_status = 'verified'
        """, (item_id,)).fetchone()

        if not item:
            abort(404)
        if item["owner_id"] == requester_id:
            flash("You cannot request your own item.")
            return redirect(url_for("explore"))
        if item["availability"] != "Available":
            flash("This item is no longer available.")
            return redirect(url_for("explore"))

        if request.method == "POST":
            pickup_raw = request.form.get("pickup_date", "").strip()
            return_raw = request.form.get("return_date", "").strip()
            purpose = " ".join(request.form.get("purpose", "").split())
            message = request.form.get("message", "").strip()
            try:
                pickup_date = datetime.strptime(pickup_raw, "%Y-%m-%d").date()
                return_date = datetime.strptime(return_raw, "%Y-%m-%d").date()
            except ValueError:
                flash("Please select valid pickup and return dates.")
                return redirect(url_for("request_item", item_id=item_id))

            if pickup_date < datetime.utcnow().date():
                flash("Pickup date cannot be in the past.")
                return redirect(url_for("request_item", item_id=item_id))
            if return_date <= pickup_date:
                flash("Return date must be after the pickup date.")
                return redirect(url_for("request_item", item_id=item_id))
            if not purpose or len(purpose) > 300:
                flash("Please enter a purpose (maximum 300 characters).")
                return redirect(url_for("request_item", item_id=item_id))
            if len(message) > 1000:
                flash("Additional message cannot exceed 1000 characters.")
                return redirect(url_for("request_item", item_id=item_id))

            try:
                conn.execute("""
                    INSERT INTO borrow_requests
                        (item_id, requester_id, owner_id,
                         pickup_date, return_date, purpose, message)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                """, (item_id, requester_id, item["owner_id"],
                      pickup_date, return_date, purpose, message or None))
                conn.commit()
                flash("Borrow request sent successfully!")
                return redirect(url_for("my_requests"))
            except DatabaseUniqueViolation:
                conn.rollback()
                flash("You already have a pending request for this item.")
                return redirect(url_for("my_requests"))

        today = datetime.utcnow().date().isoformat()
        return render_template("request_item.html", item=item, today=today)
    finally:
        conn.close()


@app.route(
    "/manage-request/<int:request_id>/<action>",
    methods=["POST"]
)
@student_verified_required
def manage_request(request_id, action):

    if action not in ("accept", "reject"):
        abort(404)

    new_status = "accepted" if action == "accept" else "rejected"

    conn = get_db()

    try:
        borrow_request = conn.execute("""
            SELECT br.id, br.item_id, br.status, i.availability
            FROM borrow_requests br
            JOIN items i ON i.id = br.item_id
            WHERE br.id = %s
              AND br.owner_id = %s
            FOR UPDATE OF br, i
        """, (request_id, session["user_id"])).fetchone()

        if not borrow_request:
            abort(404)

        if borrow_request["status"] != "pending":
            flash("This request has already been processed.")
            return redirect(url_for("incoming_requests"))

        if action == "accept":
            if borrow_request["availability"] != "Available":
                flash("This item is no longer available.")
                return redirect(url_for("incoming_requests"))

            conn.execute("""
                UPDATE items
                SET availability = 'Unavailable'
                WHERE id = %s
            """, (borrow_request["item_id"],))

            conn.execute("""
                UPDATE borrow_requests
                SET status = 'rejected',
                    updated_at = CURRENT_TIMESTAMP
                WHERE item_id = %s
                  AND id != %s
                  AND status = 'pending'
            """, (borrow_request["item_id"], request_id))

        conn.execute("""
            UPDATE borrow_requests
            SET status = %s,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = %s
        """, (new_status, request_id))

        conn.commit()
        flash(f"Request {new_status} successfully.")

    except Exception:
        conn.rollback()
        app.logger.exception("Request management failed.")
        flash("Unable to update request.")

    finally:
        conn.close()

    return redirect(url_for("incoming_requests"))
    
# ============================================================
# INCOMING BORROW REQUESTS
# ============================================================

@app.route("/incoming-requests")
@student_verified_required
def incoming_requests():

    conn = get_db()

    try:
        incoming = conn.execute("""
            SELECT
                br.id,
                br.status,
                br.created_at,
                br.pickup_date,
                br.return_date,
                br.purpose,
                br.message,
                i.id AS item_id,
                i.title AS item_title,
                i.category,
                u.name AS requester_name,
                u.email AS requester_email,
                u.branch AS requester_branch,
                u.year AS requester_year

            FROM borrow_requests br

            JOIN items i
                ON br.item_id = i.id

            JOIN users u
                ON br.requester_id = u.id

            WHERE br.owner_id = %s

            ORDER BY
                CASE
                    WHEN br.status = 'pending' THEN 0
                    ELSE 1
                END,
                br.created_at DESC

        """, (session["user_id"],)).fetchall()

    finally:
        conn.close()

    return render_template(
        "incoming_requests.html",
        incoming=incoming
    )

@app.route("/my-requests")
@student_verified_required
def my_requests():
    conn = get_db()

    try:
        requests = conn.execute("""
            SELECT
                br.id,
                br.status,
                br.created_at,
                br.pickup_date,
                br.return_date,
                br.purpose,
                br.message,
                i.id AS item_id,
                i.title AS item_title,
                i.category,
                u.name AS owner_name,
                u.email AS owner_email
            FROM borrow_requests br
            JOIN items i ON br.item_id = i.id
            JOIN users u ON br.owner_id = u.id
            WHERE br.requester_id = %s
            ORDER BY
                CASE
                    WHEN br.status = 'pending' THEN 0
                    WHEN br.status = 'accepted' THEN 1
                    ELSE 2
                END,
                br.created_at DESC
        """, (session["user_id"],)).fetchall()

    finally:
        conn.close()

    return render_template("my_requests.html", requests=requests)

# ============================================================
# 29. LOGOUT
# ============================================================

@app.route("/logout")
def logout():

    session.clear()

    flash("You have been logged out.")

    return redirect(url_for("login"))


# ============================================================
# 30. ERROR HANDLING
# ============================================================

@app.errorhandler(403)
def forbidden(error):

    return render_template(
        "403.html"
    ), 403


@app.errorhandler(413)
def file_too_large(error):

    flash("Uploaded file exceeds the 3 MB limit.")

    return redirect(url_for("register"))


# ============================================================
# 31. INITIALIZE DATABASE
# ============================================================

create_table()


# ============================================================
# 32. RUN APPLICATION
# ============================================================

@app.cli.command("create-admin")
def create_admin():

    name = input("Admin name: ").strip()
    email = input("Admin email: ").strip().lower()
    password = click.prompt(
        "Admin password",
        hide_input=True,
        confirmation_prompt=True
    )

    if len(password) < 12:
        print("Password must be at least 12 characters.")
        return

    conn = get_db()

    try:
        conn.execute("""
            INSERT INTO admins (name, email, password)
            VALUES (%s, %s, %s)
        """, (
            name,
            email,
            generate_password_hash(password, method="pbkdf2:sha256", salt_length=16)
        ))

        conn.commit()
        print("Admin account created successfully!")
        print("DATABASE:", conn.execute("SELECT current_database() AS name").fetchone()["name"])

    except Exception as e:
        print("Error:", e)

    finally:
        conn.close()

@app.cli.command("change-admin-email")
def change_admin_email():

    current_email = input("Current admin email: ").strip().lower()
    new_email = input("New admin email: ").strip().lower()

    if not current_email or not new_email:
        print("Email cannot be empty.")
        return

    if current_email == new_email:
        print("New email is the same as the current email.")
        return

    conn = get_db()

    try:
        admin = conn.execute(
            "SELECT id FROM admins WHERE email = %s",
            (current_email,)
        ).fetchone()

        if not admin:
            print("Current admin account not found.")
            return

        existing = conn.execute(
            "SELECT id FROM admins WHERE email = %s",
            (new_email,)
        ).fetchone()

        if existing:
            print("This email is already registered as an admin.")
            return

        conn.execute(
            "UPDATE admins SET email = %s WHERE id = %s",
            (new_email, admin["id"])
        )

        conn.commit()

        print("Admin email updated successfully!")
        print("New login email:", new_email)

    except Exception as e:
        conn.rollback()
        print("Error:", e)

    finally:
        conn.close()

app.register_blueprint(admin_portal)

if __name__ == "__main__":

    app.run(

        debug=os.environ.get(
            "FLASK_DEBUG",
            "1"
        ) == "1"

    )


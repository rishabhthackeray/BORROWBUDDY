from flask import render_template, request, redirect, url_for, flash, session
import re
import sqlite3
import os
import smtplib
from email.message import EmailMessage
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from flask import current_app
from werkzeug.security import generate_password_hash, check_password_hash
from .database import get_db
from .decorators import login_required
from .config import YEAR_OPTIONS, BRANCH_OPTIONS, CATEGORY_OPTIONS, CONDITION_OPTIONS


def register_routes(app):

    def _reset_serializer():
        return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="borrowbuddy-password-reset")

    def _send_reset_email(recipient, reset_url):
        host = os.environ.get("MAIL_SERVER")
        username = os.environ.get("MAIL_USERNAME")
        password = os.environ.get("MAIL_PASSWORD")
        sender = os.environ.get("MAIL_DEFAULT_SENDER", username or "")
        if not all((host, username, password, sender)):
            current_app.logger.error("Password reset email is not configured; set MAIL_SERVER, MAIL_USERNAME, MAIL_PASSWORD and MAIL_DEFAULT_SENDER.")
            return False
        msg = EmailMessage()
        msg["Subject"] = "Reset your BorrowBuddy password"
        msg["From"] = sender
        msg["To"] = recipient
        msg.set_content(f"We received a request to reset your BorrowBuddy password. This link expires in 30 minutes:\n\n{reset_url}\n\nIf you did not request this, ignore this email.")
        port = int(os.environ.get("MAIL_PORT", "587"))
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            smtp.starttls()
            smtp.login(username, password)
            smtp.send_message(msg)
        return True

    @app.route("/forgot-password", methods=["GET", "POST"])
    def forgot_password():
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            conn = get_db()
            try:
                user = conn.execute("SELECT id, email FROM users WHERE email=? COLLATE NOCASE", (email,)).fetchone()
            finally:
                conn.close()
            # Same response for known and unknown addresses to prevent account enumeration.
            if user:
                token = _reset_serializer().dumps({"user_id": user["id"], "email": user["email"]})
                reset_url = url_for("reset_password", token=token, _external=True)
                try:
                    sent = _send_reset_email(user["email"], reset_url)
                except Exception:
                    current_app.logger.exception("Could not send password reset email")
                    sent = False
                if not sent:
                    flash("Email service is not configured. Ask the administrator to configure SMTP before using password reset.")
                    return redirect(url_for("forgot_password"))
            flash("If that email is registered, a password reset link has been sent. Check your inbox.")
            return redirect(url_for("login"))
        return render_template("forgot_password.html")

    @app.route("/reset-password/<token>", methods=["GET", "POST"])
    def reset_password(token):
        try:
            data = _reset_serializer().loads(token, max_age=1800)
        except (BadSignature, SignatureExpired):
            flash("This password reset link is invalid or has expired. Request a new one.")
            return redirect(url_for("forgot_password"))
        if request.method == "POST":
            password = request.form.get("password", "")
            confirm = request.form.get("confirm_password", "")
            if len(password) < 8:
                flash("Password must contain at least 8 characters.")
            elif password != confirm:
                flash("Passwords do not match.")
            else:
                conn = get_db()
                try:
                    conn.execute("UPDATE users SET password=? WHERE id=? AND email=?", (generate_password_hash(password, method="pbkdf2:sha256"), data["user_id"], data["email"]))
                    conn.commit()
                finally:
                    conn.close()
                flash("Password updated. Please log in with your new password.")
                return redirect(url_for("login"))
        return render_template("reset_password.html")

    @app.route("/register", methods=["GET", "POST"])
    def register():

        if request.method == "POST":

            name = " ".join(
                request.form.get("name", "").split()
            )

            email = request.form.get(
                "email", ""
            ).strip().lower()

            branch = request.form.get(
                "branch", ""
            ).strip().upper()

            year = request.form.get(
                "year", ""
            ).strip()

            roll = request.form.get(
                "roll", ""
            ).strip().upper()

            password = request.form.get(
                "password", ""
            )

            confirm_password = request.form.get(
                "confirm_password", ""
            )

            # Required fields
            if not all([
                name,
                email,
                branch,
                year,
                roll,
                password,
                confirm_password
            ]):

                flash("Please fill all fields.")

                return redirect(url_for("register"))

            # Name validation
            if len(name) > 100:

                flash("Name is too long.")

                return redirect(url_for("register"))

            # Email validation
            if len(email) > 254 or not re.fullmatch(
                r"[^\s@]+@[^\s@]+\.[^\s@]+",
                email
            ):

                flash("Please enter a valid email address.")

                return redirect(url_for("register"))

            # Branch validation
            if branch not in BRANCH_OPTIONS:

                flash("Please select a valid branch.")

                return redirect(url_for("register"))

            # Academic batch validation
            if year not in YEAR_OPTIONS:

                flash("Please select a valid academic batch.")

                return redirect(url_for("register"))

            # Roll validation
            if len(roll) > 30:

                flash("Invalid roll number.")

                return redirect(url_for("register"))

            # Password validation
            if password != confirm_password:

                flash("Passwords do not match.")

                return redirect(url_for("register"))

            if len(password) < 8:

                flash("Password must contain at least 8 characters.")

                return redirect(url_for("register"))

            conn = get_db()

            try:

                # EMAIL DUPLICITY CHECK
                # Email must be unique across every branch

                existing_email = conn.execute("""

                    SELECT id

                    FROM users

                    WHERE email = ? COLLATE NOCASE

                """, (
                    email,
                )).fetchone()

                if existing_email:

                    flash(
                        "This email is already registered. "
                        "Please login or use another email."
                    )

                    return redirect(url_for("register"))

                # ROLL NUMBER DUPLICITY CHECK
                # Same roll number is allowed in different branches

                existing_roll = conn.execute("""

                    SELECT id

                    FROM users

                    WHERE branch = ? COLLATE NOCASE

                    AND roll = ? COLLATE NOCASE

                """, (
                    branch,
                    roll
                )).fetchone()

                if existing_roll:

                    flash(
                        f"Roll number {roll} is already registered "
                        f"in {branch}."
                    )

                    return redirect(url_for("register"))

                # NAME DUPLICITY CHECK
                # Same names are allowed

                same_name = conn.execute("""

                    SELECT id

                    FROM users

                    WHERE name = ? COLLATE NOCASE

                """, (
                    name,
                )).fetchone()

                if same_name:

                    flash(
                        "A student with this name already exists. "
                        "You can continue registration."
                    )

                # Hash password before saving
                hashed_password = generate_password_hash(
                    password,
                    method="pbkdf2:sha256"
                )

                # Insert student
                conn.execute("""

                    INSERT INTO users

                    (
                        name,
                        email,
                        branch,
                        year,
                        roll,
                        password
                    )

                    VALUES (?, ?, ?, ?, ?, ?)

                """, (
                    name,
                    email,
                    branch,
                    year,
                    roll,
                    hashed_password
                ))

                conn.commit()

                flash(
                    "Account created successfully! Please login."
                )

                return redirect(url_for("login"))

            except sqlite3.IntegrityError:

                conn.rollback()

                flash(
                    "This email or branch and roll number "
                    "is already registered."
                )

                return redirect(url_for("register"))

            finally:

                conn.close()

        return render_template(

            "register.html",

            year_options=YEAR_OPTIONS

        )

    @app.route("/login", methods=["GET", "POST"])
    def login():

        if request.method == "POST":

            email = request.form.get(
                "email", ""
            ).strip().lower()

            password = request.form.get(
                "password", ""
            )

            conn = get_db()

            try:

                user = conn.execute("""

                    SELECT *

                    FROM users

                    WHERE email = ? COLLATE NOCASE

                """, (
                    email,
                )).fetchone()

            finally:

                conn.close()

            if user and check_password_hash(
                user["password"],
                password
            ):

                session.clear()

                session["user_id"] = user["id"]

                session["user_name"] = user["name"]

                flash("Login successful!")

                return redirect(
                    url_for("dashboard")
                )

            flash("Invalid email or password.")

            return redirect(
                url_for("login")
            )

        return render_template("login.html")

    @app.route("/logout")
    def logout():

        session.clear()

        flash("You have been logged out.")

        return redirect(
            url_for("login")
        )

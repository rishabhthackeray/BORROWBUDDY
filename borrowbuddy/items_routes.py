from flask import render_template, request, redirect, url_for, flash, session
import sqlite3
from werkzeug.security import generate_password_hash, check_password_hash
from .database import get_db
from .decorators import login_required
from .config import YEAR_OPTIONS, BRANCH_OPTIONS, CATEGORY_OPTIONS, CONDITION_OPTIONS


def register_routes(app):
    @app.route("/dashboard")
    @login_required
    def dashboard():

        conn = get_db()

        try:
            user = conn.execute("""
                SELECT name, email, branch, year, roll
                FROM users
                WHERE id = ?
            """, (session["user_id"],)).fetchone()

            my_items = conn.execute("""
                SELECT *
                FROM items
                WHERE owner_id = ?
                ORDER BY created_at DESC
            """, (session["user_id"],)).fetchall()

            total_items = len(my_items)

            available_items = sum(
                1 for item in my_items
                if item["availability"] == "Available"
            )

            categories = conn.execute("""
                SELECT category, COUNT(*) AS total
                FROM items
                WHERE owner_id = ?
                GROUP BY category
            """, (session["user_id"],)).fetchall()

        finally:
            conn.close()

        return render_template(
            "dashboard.html",
            user=user,
            user_name=user["name"] if user else "Student",
            my_items=my_items,
            total_items=total_items,
            available_items=available_items,
            categories=categories
        )

    @app.route("/add-item", methods=["GET", "POST"])
    @login_required
    def add_item():

        if request.method == "POST":

            title = request.form.get(
                "title", ""
            ).strip()

            category = request.form.get(
                "category", ""
            ).strip()

            description = request.form.get(
                "description", ""
            ).strip()

            item_condition = request.form.get(
                "item_condition", ""
            ).strip()

            # Required fields
            if not all([
                title,
                category,
                description,
                item_condition
            ]):

                flash("Please fill all item details.")

                return redirect(
                    url_for("add_item")
                )

            # Title validation
            if len(title) > 100:

                flash("Item name cannot exceed 100 characters.")

                return redirect(
                    url_for("add_item")
                )

            # Description validation
            if len(description) > 500:

                flash("Description cannot exceed 500 characters.")

                return redirect(
                    url_for("add_item")
                )

            # Category validation
            if category not in CATEGORY_OPTIONS:

                flash("Please select a valid category.")

                return redirect(
                    url_for("add_item")
                )

            # Condition validation
            if item_condition not in CONDITION_OPTIONS:

                flash("Please select a valid item condition.")

                return redirect(
                    url_for("add_item")
                )

            conn = get_db()

            try:

                # Save item in database
                conn.execute("""

                    INSERT INTO items

                    (
                        owner_id,
                        title,
                        category,
                        description,
                        item_condition,
                        availability
                    )

                    VALUES (?, ?, ?, ?, ?, 'Available')

                """, (
                    session["user_id"],
                    title,
                    category,
                    description,
                    item_condition
                ))

                conn.commit()

                flash(
                    "Your item has been listed successfully!"
                )

            except sqlite3.Error:

                conn.rollback()

                flash(
                    "Unable to list your item. Please try again."
                )

                return redirect(
                    url_for("add_item")
                )

            finally:

                conn.close()

            # Newly listed items can be seen in Explore
            return redirect(
                url_for("explore")
            )

        return render_template(
            "add_item.html"
        )

    @app.route("/explore")
    def explore():

        search = request.args.get(
            "q", ""
        ).strip()

        category = request.args.get(
            "category", ""
        ).strip()

        # Base query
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

        """

        params = []

        # Search functionality
        if search:

            query += """

                AND (

                    items.title LIKE ?

                    OR items.description LIKE ?

                    OR items.category LIKE ?

                    OR users.name LIKE ?

                )

            """

            term = f"%{search}%"

            params.extend([
                term,
                term,
                term,
                term
            ])

        # Category filter
        if category:

            if category not in CATEGORY_OPTIONS:

                category = ""

            else:

                query += """

                    AND items.category = ?

                """

                params.append(category)

        # Latest items first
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

            selected_category=category

        )

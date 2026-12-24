from flask import render_template, request, redirect, url_for, flash, session
from werkzeug.security import generate_password_hash, check_password_hash
from .database import get_db
from .decorators import login_required
from .config import YEAR_OPTIONS, BRANCH_OPTIONS, CATEGORY_OPTIONS, CONDITION_OPTIONS


def register_routes(app):
    @app.route("/")
    def home():

        conn = get_db()

        try:

            stats = conn.execute("""

                SELECT

                    COUNT(*) AS available_items,

                    SUM(
                        CASE
                            WHEN owner_id = ?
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

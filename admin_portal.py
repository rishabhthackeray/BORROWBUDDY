from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, session
from psycopg.errors import UniqueViolation

def register_admin_portal(app, get_db, admin_required):
    """
    Register BorrowBuddy's extended admin portal.
    Call this once in app.py AFTER get_db() and admin_required() are defined,
    and BEFORE create_table() is called.
    """
    admin = Blueprint("admin_portal", __name__, url_prefix="/admin")

    def log_action(conn, action, target_type=None, target_id=None, details=None):
        conn.execute("""
            INSERT INTO admin_activity_logs
                (admin_id, action, target_type, target_id, details)
            VALUES (%s, %s, %s, %s, %s)
        """, (session.get("admin_id"), action, target_type, target_id, details))

    @admin.get("/")
    @admin_required
    def dashboard():
        conn = get_db()
        try:
            stats = {
                "students": conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"],
                "verified": conn.execute("SELECT COUNT(*) AS n FROM users WHERE verification_status='verified'").fetchone()["n"],
                "pending": conn.execute("SELECT COUNT(*) AS n FROM users WHERE verification_status='pending' AND email_verified=TRUE").fetchone()["n"],
                "rejected": conn.execute("SELECT COUNT(*) AS n FROM users WHERE verification_status='rejected'").fetchone()["n"],
                "suspended": conn.execute("SELECT COUNT(*) AS n FROM users WHERE is_suspended=TRUE").fetchone()["n"],
                "listings": conn.execute("SELECT COUNT(*) AS n FROM items").fetchone()["n"],
                "available": conn.execute("SELECT COUNT(*) AS n FROM items WHERE availability='Available'").fetchone()["n"],
                "unavailable": conn.execute("SELECT COUNT(*) AS n FROM items WHERE availability='Unavailable'").fetchone()["n"],
                "requests": conn.execute("SELECT COUNT(*) AS n FROM borrow_requests").fetchone()["n"],
                "pending_requests": conn.execute("SELECT COUNT(*) AS n FROM borrow_requests WHERE status='pending'").fetchone()["n"],
            }
            recent = conn.execute("""
                SELECT l.*, a.name AS admin_name
                FROM admin_activity_logs l
                LEFT JOIN admins a ON a.id=l.admin_id
                ORDER BY l.created_at DESC LIMIT 8
            """).fetchall()
            return render_template("admin_portal.html", page="dashboard", stats=stats, recent=recent)
        finally:
            conn.close()

    @admin.get("/students")
    @admin_required
    def students():
        status = request.args.get("status", "all")
        q = request.args.get("q", "").strip()
        where, params = [], []
        if status == "verified":
            where.append("verification_status='verified'")
        elif status == "pending":
            where.append("verification_status='pending'")
        elif status == "rejected":
            where.append("verification_status='rejected'")
        elif status == "suspended":
            where.append("is_suspended=TRUE")
        if q:
            where.append("(name ILIKE %s OR email ILIKE %s OR student_id_number ILIKE %s OR roll ILIKE %s)")
            params.extend([f"%{q}%"] * 4)
        sql = "SELECT id,name,email,branch,year,roll,student_id_number,email_verified,verification_status,is_suspended,created_at FROM users"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT 300"
        conn = get_db()
        try:
            rows = conn.execute(sql, params).fetchall()
            return render_template("admin_portal.html", page="students", rows=rows, status=status, q=q)
        finally:
            conn.close()

    @admin.post("/students/<int:user_id>/suspend")
    @admin_required
    def suspend_student(user_id):
        reason = request.form.get("reason", "").strip()[:500]
        if not reason:
            flash("Suspension reason is required.")
            return redirect(url_for("admin_portal.students", status="all"))
        conn = get_db()
        try:
            result = conn.execute("""
                UPDATE users SET is_suspended=TRUE, suspension_reason=%s,
                    suspended_at=CURRENT_TIMESTAMP WHERE id=%s
            """, (reason, user_id))
            if result.rowcount == 0:
                abort(404)
            log_action(conn, "Suspended student", "user", user_id, reason)
            conn.commit()
            flash("Student account suspended.")
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return redirect(url_for("admin_portal.students"))

    @admin.post("/students/<int:user_id>/unsuspend")
    @admin_required
    def unsuspend_student(user_id):
        conn = get_db()
        try:
            result = conn.execute("""
                UPDATE users SET is_suspended=FALSE, suspension_reason=NULL,
                    suspended_at=NULL WHERE id=%s
            """, (user_id,))
            if result.rowcount == 0:
                abort(404)
            log_action(conn, "Reactivated student account", "user", user_id)
            conn.commit()
            flash("Student account reactivated.")
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return redirect(url_for("admin_portal.students", status="suspended"))

    @admin.get("/listings")
    @admin_required
    def listings():
        state = request.args.get("state", "all")
        q = request.args.get("q", "").strip()
        where, params = [], []
        if state in ("Available", "Unavailable"):
            where.append("i.availability=%s")
            params.append(state)
        if q:
            where.append("(i.title ILIKE %s OR i.category ILIKE %s OR u.name ILIKE %s)")
            params.extend([f"%{q}%"] * 3)
        sql = """
            SELECT i.id,i.title,i.category,i.availability,i.item_condition,
                   i.created_at,u.name AS owner_name,u.email AS owner_email
            FROM items i JOIN users u ON u.id=i.owner_id
        """
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY i.created_at DESC LIMIT 300"
        conn = get_db()
        try:
            rows = conn.execute(sql, params).fetchall()
            return render_template("admin_portal.html", page="listings", rows=rows, state=state, q=q)
        finally:
            conn.close()

    @admin.post("/listings/<int:item_id>/availability")
    @admin_required
    def listing_availability(item_id):
        state = request.form.get("availability")
        if state not in ("Available", "Unavailable"):
            abort(400)
        conn = get_db()
        try:
            result = conn.execute("UPDATE items SET availability=%s WHERE id=%s", (state, item_id))
            if result.rowcount == 0:
                abort(404)
            log_action(conn, f"Set listing {state.lower()}", "item", item_id)
            conn.commit()
            flash(f"Listing marked {state.lower()}.")
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return redirect(url_for("admin_portal.listings"))

    @admin.get("/requests")
    @admin_required
    def requests():
        status = request.args.get("status", "all")
        params = []
        sql = """
            SELECT br.id,br.status,br.created_at,br.pickup_date,br.return_date,
                   i.title AS item_title,u.name AS requester_name,
                   o.name AS owner_name
            FROM borrow_requests br
            JOIN items i ON i.id=br.item_id
            JOIN users u ON u.id=br.requester_id
            JOIN users o ON o.id=br.owner_id
        """
        if status in ("pending", "accepted", "rejected"):
            sql += " WHERE br.status=%s"
            params.append(status)
        sql += " ORDER BY br.created_at DESC LIMIT 300"
        conn = get_db()
        try:
            rows = conn.execute(sql, params).fetchall()
            return render_template("admin_portal.html", page="requests", rows=rows, status=status)
        finally:
            conn.close()

    @admin.get("/categories")
    @admin_required
    def categories():
        conn = get_db()
        try:
            rows = conn.execute("""
                SELECT c.id,c.name,c.is_active,COUNT(i.id) AS listing_count
                FROM admin_categories c LEFT JOIN items i ON i.category=c.name
                GROUP BY c.id ORDER BY c.name
            """).fetchall()
            return render_template("admin_portal.html", page="categories", rows=rows)
        finally:
            conn.close()

    @admin.post("/categories")
    @admin_required
    def add_category():
        name = " ".join(request.form.get("name", "").split())
        if not name or len(name) > 40:
            flash("Enter a category name (maximum 40 characters).")
            return redirect(url_for("admin_portal.categories"))
        conn = get_db()
        try:
            conn.execute("INSERT INTO admin_categories(name) VALUES (%s)", (name,))
            log_action(conn, "Added category", "category", None, name)
            conn.commit()
            flash("Category added. Note: update CATEGORY_OPTIONS in app.py so students can select it.")
        except UniqueViolation:
            conn.rollback()
            flash("That category already exists.")
        finally:
            conn.close()
        return redirect(url_for("admin_portal.categories"))

    @admin.post("/categories/<int:category_id>/toggle")
    @admin_required
    def toggle_category(category_id):
        conn = get_db()
        try:
            result = conn.execute("""
                UPDATE admin_categories SET is_active=NOT is_active WHERE id=%s
                RETURNING name,is_active
            """, (category_id,)).fetchone()
            if not result:
                abort(404)
            log_action(conn, "Toggled category", "category", category_id,
                       f"{result['name']}: {result['is_active']}")
            conn.commit()
            flash("Category visibility updated.")
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return redirect(url_for("admin_portal.categories"))

    @admin.route("/announcements", methods=["GET", "POST"])
    @admin_required
    def announcements():
        conn = get_db()
        try:
            if request.method == "POST":
                title = request.form.get("title", "").strip()
                body = request.form.get("body", "").strip()
                audience = request.form.get("audience", "all")
                if not title or not body or len(title) > 120 or audience not in ("all", "verified", "pending"):
                    flash("Check announcement title, message and audience.")
                    return redirect(url_for("admin_portal.announcements"))
                conn.execute("""
                    INSERT INTO admin_announcements(title,body,audience,is_published,created_by)
                    VALUES (%s,%s,%s,TRUE,%s)
                """, (title, body, audience, session.get("admin_id")))
                log_action(conn, "Published announcement", "announcement", None, title)
                conn.commit()
                flash("Announcement published.")
                return redirect(url_for("admin_portal.announcements"))
            rows = conn.execute("SELECT * FROM admin_announcements ORDER BY created_at DESC").fetchall()
            return render_template("admin_portal.html", page="announcements", rows=rows)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @admin.post("/announcements/<int:announcement_id>/toggle")
    @admin_required
    def toggle_announcement(announcement_id):
        conn = get_db()
        try:
            row = conn.execute("""
                UPDATE admin_announcements
                SET is_published=NOT is_published,updated_at=CURRENT_TIMESTAMP
                WHERE id=%s RETURNING title,is_published
            """, (announcement_id,)).fetchone()
            if not row:
                abort(404)
            log_action(conn, "Toggled announcement", "announcement", announcement_id,
                       f"{row['title']}: {row['is_published']}")
            conn.commit()
            flash("Announcement status updated.")
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return redirect(url_for("admin_portal.announcements"))

    @admin.route("/settings", methods=["GET", "POST"])
    @admin_required
    def settings():
        conn = get_db()
        try:
            if request.method == "POST":
                values = {
                    "site_name": request.form.get("site_name", "BorrowBuddy").strip()[:80],
                    "registration_enabled": "true" if request.form.get("registration_enabled") else "false",
                    "listing_enabled": "true" if request.form.get("listing_enabled") else "false",
                    "maintenance_mode": "true" if request.form.get("maintenance_mode") else "false",
                }
                for key, value in values.items():
                    conn.execute("""
                        INSERT INTO admin_settings(setting_key,setting_value,updated_by,updated_at)
                        VALUES (%s,%s,%s,CURRENT_TIMESTAMP)
                        ON CONFLICT(setting_key) DO UPDATE SET
                          setting_value=EXCLUDED.setting_value,
                          updated_by=EXCLUDED.updated_by,
                          updated_at=CURRENT_TIMESTAMP
                    """, (key, value, session.get("admin_id")))
                log_action(conn, "Updated website settings", "settings")
                conn.commit()
                flash("Settings saved. Maintenance mode and registration/listing flags need app.py guards before they enforce behaviour.")
                return redirect(url_for("admin_portal.settings"))
            rows = conn.execute("SELECT setting_key,setting_value FROM admin_settings ORDER BY setting_key").fetchall()
            values = {r["setting_key"]: r["setting_value"] for r in rows}
            return render_template("admin_portal.html", page="settings", settings=values)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @admin.get("/activity")
    @admin_required
    def activity():
        conn = get_db()
        try:
            rows = conn.execute("""
                SELECT l.*,a.name AS admin_name
                FROM admin_activity_logs l LEFT JOIN admins a ON a.id=l.admin_id
                ORDER BY l.created_at DESC LIMIT 250
            """).fetchall()
            return render_template("admin_portal.html", page="activity", rows=rows)
        finally:
            conn.close()

    app.register_blueprint(admin)

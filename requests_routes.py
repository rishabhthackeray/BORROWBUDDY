import os
import uuid
from pathlib import Path
from datetime import date
from flask import render_template, request, redirect, url_for, flash, session, abort, current_app, send_file
from werkzeug.utils import secure_filename
from .database import get_db
from .decorators import login_required
from .config import UPLOAD_DIR, ALLOWED_ID_EXTENSIONS, ADMIN_EMAIL


def _verified(conn, user_id):
    row = conn.execute("SELECT status FROM id_verifications WHERE user_id=?", (user_id,)).fetchone()
    return bool(row and row["status"] == "Verified")

def _request_for_participant(conn, request_id, user_id):
    row = conn.execute("SELECT * FROM borrow_requests WHERE id=? AND (owner_id=? OR requester_id=?)", (request_id, user_id, user_id)).fetchone()
    if not row:
        abort(404)
    return row

def register_routes(app):
    app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024

    @app.route("/borrow/request/<int:item_id>", methods=["POST"])
    @login_required
    def create_borrow_request(item_id):
        conn = get_db()
        try:
            if not _verified(conn, session["user_id"]):
                flash("Verify your student ID card before sending borrow requests.")
                return redirect(url_for("id_verification"))
            item = conn.execute("SELECT * FROM items WHERE id=? AND availability='Available'", (item_id,)).fetchone()
            if not item or item["owner_id"] == session["user_id"]:
                flash("This item is not available to request.")
                return redirect(url_for("explore"))
            if not _verified(conn, item["owner_id"]):
                flash("The lender must complete student ID verification before this item can be requested.")
                return redirect(url_for("explore"))
            message = request.form.get("message", "").strip()[:1000]
            return_date = request.form.get("return_date", "").strip() or None
            if return_date:
                try:
                    if date.fromisoformat(return_date) < date.today(): raise ValueError
                except ValueError:
                    flash("Choose a valid future return date.")
                    return redirect(url_for("explore"))
            existing = conn.execute("SELECT id FROM borrow_requests WHERE item_id=? AND requester_id=? AND status IN ('Pending','Accepted','Borrowed')", (item_id, session["user_id"])).fetchone()
            if existing:
                flash("You already have an active request for this item.")
                return redirect(url_for("my_requests"))
            conn.execute("INSERT INTO borrow_requests(item_id, requester_id, owner_id, message, requested_return_date) VALUES(?,?,?,?,?)", (item_id, session["user_id"], item["owner_id"], message, return_date))
            conn.commit()
            flash("Borrow request sent. You can chat with the lender after they accept.")
            return redirect(url_for("my_requests"))
        finally: conn.close()

    @app.route("/requests")
    @login_required
    def my_requests():
        conn=get_db()
        try:
            incoming=conn.execute("SELECT br.*, i.title, u.name AS requester_name FROM borrow_requests br JOIN items i ON i.id=br.item_id JOIN users u ON u.id=br.requester_id WHERE br.owner_id=? ORDER BY br.created_at DESC", (session["user_id"],)).fetchall()
            outgoing=conn.execute("SELECT br.*, i.title, u.name AS owner_name FROM borrow_requests br JOIN items i ON i.id=br.item_id JOIN users u ON u.id=br.owner_id WHERE br.requester_id=? ORDER BY br.created_at DESC", (session["user_id"],)).fetchall()
        finally: conn.close()
        return render_template("requests.html", incoming=incoming, outgoing=outgoing)

    @app.route("/requests/<int:request_id>/<action>", methods=["POST"])
    @login_required
    def update_borrow_request(request_id, action):
        if action not in {"accept", "reject", "cancel", "borrowed", "returned"}: abort(404)
        conn=get_db()
        try:
            r=conn.execute("SELECT * FROM borrow_requests WHERE id=?", (request_id,)).fetchone()
            if not r: abort(404)
            uid=session["user_id"]
            if action in {"accept", "reject", "borrowed", "returned"} and r["owner_id"] != uid: abort(403)
            if action == "cancel" and r["requester_id"] != uid: abort(403)
            allowed={"accept":("Pending","Accepted"),"reject":("Pending","Rejected"),"cancel":("Pending","Cancelled"),"borrowed":("Accepted","Borrowed"),"returned":("Borrowed","Returned")}
            old,new=allowed[action]
            if r["status"] != old:
                flash("That request can no longer be updated.")
            else:
                conn.execute("UPDATE borrow_requests SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", (new,request_id))
                if action == "borrowed": conn.execute("UPDATE items SET availability='Borrowed' WHERE id=?", (r["item_id"],))
                if action == "returned": conn.execute("UPDATE items SET availability='Available' WHERE id=?", (r["item_id"],))
                conn.commit(); flash(f"Request {new.lower()}.")
        finally: conn.close()
        return redirect(url_for("my_requests"))

    @app.route("/requests/<int:request_id>/chat", methods=["GET","POST"])
    @login_required
    def request_chat(request_id):
        conn=get_db()
        try:
            r=_request_for_participant(conn, request_id, session["user_id"])
            if r["status"] not in ("Accepted","Borrowed","Returned"):
                flash("Chat becomes available once the lender accepts the request.")
                return redirect(url_for("my_requests"))
            if request.method == "POST":
                body=request.form.get("body","").strip()
                if not body or len(body)>2000:
                    flash("Message must be between 1 and 2,000 characters.")
                else:
                    conn.execute("INSERT INTO messages(request_id,sender_id,body) VALUES(?,?,?)", (request_id,session["user_id"],body)); conn.commit()
                    return redirect(url_for("request_chat",request_id=request_id))
            messages=conn.execute("SELECT m.*,u.name AS sender_name FROM messages m JOIN users u ON u.id=m.sender_id WHERE m.request_id=? ORDER BY m.created_at", (request_id,)).fetchall()
            other_id=r["owner_id"] if session["user_id"]==r["requester_id"] else r["requester_id"]
            other=conn.execute("SELECT name FROM users WHERE id=?",(other_id,)).fetchone()
        finally: conn.close()
        return render_template("chat.html", request_row=r, messages=messages, other=other)

    @app.route("/id-verification", methods=["GET","POST"])
    @login_required
    def id_verification():
        conn=get_db()
        try:
            current=conn.execute("SELECT * FROM id_verifications WHERE user_id=?",(session["user_id"],)).fetchone()
            if request.method=="POST":
                upload=request.files.get("id_document")
                if not upload or not upload.filename:
                    flash("Choose a photo or PDF of your current student ID card.")
                else:
                    original=secure_filename(upload.filename)
                    ext=Path(original).suffix.lower().lstrip(".")
                    if ext not in ALLOWED_ID_EXTENSIONS:
                        flash("Upload JPG, PNG or PDF only.")
                    else:
                        UPLOAD_DIR.mkdir(parents=True,exist_ok=True)
                        stored=f"{session['user_id']}_{uuid.uuid4().hex}.{ext}"
                        upload.save(UPLOAD_DIR/stored)
                        if current and current["document_filename"]:
                            try: (UPLOAD_DIR/current["document_filename"]).unlink(missing_ok=True)
                            except OSError: pass
                        conn.execute("INSERT INTO id_verifications(user_id,document_filename,document_original_name,status,submitted_at,reviewed_at,reviewer_id,review_note) VALUES(?,?,?,'Pending',CURRENT_TIMESTAMP,NULL,NULL,NULL) ON CONFLICT(user_id) DO UPDATE SET document_filename=excluded.document_filename,document_original_name=excluded.document_original_name,status='Pending',submitted_at=CURRENT_TIMESTAMP,reviewed_at=NULL,reviewer_id=NULL,review_note=NULL",(session["user_id"],stored,original))
                        conn.commit(); flash("ID card submitted securely. Verification is pending manual review.")
                        return redirect(url_for("id_verification"))
            current=conn.execute("SELECT * FROM id_verifications WHERE user_id=?",(session["user_id"],)).fetchone()
        finally: conn.close()
        return render_template("id_verification.html", verification=current)

    def _is_admin(conn):
        if not ADMIN_EMAIL: return False
        row=conn.execute("SELECT email FROM users WHERE id=?",(session.get("user_id"),)).fetchone()
        return bool(row and row["email"].lower()==ADMIN_EMAIL.lower())

    @app.route("/admin/id-verifications")
    @login_required
    def admin_verifications():
        conn=get_db()
        try:
            if not _is_admin(conn): abort(403)
            rows=conn.execute("SELECT v.*,u.name,u.email,u.branch,u.year,u.roll FROM id_verifications v JOIN users u ON u.id=v.user_id ORDER BY CASE v.status WHEN 'Pending' THEN 0 ELSE 1 END,v.submitted_at DESC").fetchall()
        finally: conn.close()
        return render_template("admin_verifications.html", verifications=rows)

    @app.route("/admin/id-verifications/<int:user_id>/document")
    @login_required
    def admin_verification_document(user_id):
        conn=get_db()
        try:
            if not _is_admin(conn): abort(403)
            row=conn.execute("SELECT document_filename FROM id_verifications WHERE user_id=?",(user_id,)).fetchone()
            if not row: abort(404)
            path=UPLOAD_DIR/row["document_filename"]
            if not path.is_file(): abort(404)
        finally: conn.close()
        return send_file(path, as_attachment=False, download_name=path.name)

    @app.route("/admin/id-verifications/<int:user_id>/<decision>", methods=["POST"])
    @login_required
    def review_id_verification(user_id,decision):
        if decision not in {"verify","reject"}: abort(404)
        conn=get_db()
        try:
            if not _is_admin(conn): abort(403)
            conn.execute("UPDATE id_verifications SET status=?,reviewed_at=CURRENT_TIMESTAMP,reviewer_id=?,review_note=? WHERE user_id=?",("Verified" if decision=="verify" else "Rejected",session["user_id"],request.form.get("note","").strip()[:500],user_id))
            conn.commit(); flash("ID verification status updated.")
        finally: conn.close()
        return redirect(url_for("admin_verifications"))

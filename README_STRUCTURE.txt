BORROWBUDDY PROJECT STRUCTURE

Templates:
- templates/partials/brand.html: one source for the BorrowBuddy wordmark.
- templates/partials/navbar.html: one shared student-facing navbar.
- Other templates: page content.

Stylesheets:
- static/style.css: existing page and component styling.
- static/css/brand-nav.css: ONLY shared logo and navbar styling.

Navigation behavior:
- Logged-out visitors see HOME, EXPLORE, LOG IN and JOIN BORROWBUDDY.
- Logged-in students additionally see DASHBOARD and LIST AN ITEM, plus LOG OUT.
- LOG OUT is not rendered when neither user_id nor admin_id is in session.

Sensitive local files are intentionally not included in this clean project copy:
.env, database.db and private_uploads/. Keep your originals backed up.

Run from this directory using your existing virtual environment and requirements:
python3 app.py

# BorrowBuddy

## Run locally

1. Create and activate a virtual environment.
2. Install dependencies: `pip install -r requirements.txt` (or install `Flask`).
3. Start the app: `python app.py`.
4. Open `http://127.0.0.1:5000`.

## Project structure

- `app.py` — application entry point.
- `borrowbuddy/config.py` — paths, secret key, and form options.
- `borrowbuddy/database.py` — SQLite connection and schema migrations.
- `borrowbuddy/decorators.py` — authentication decorator.
- `borrowbuddy/*_routes.py` — routes grouped by feature.
- `templates/` — Jinja pages.
- `static/` — CSS, JavaScript, and images.

The existing SQLite database and frontend assets are retained. Route URLs and template endpoint names remain unchanged.

**Deployment:** set a strong `SECRET_KEY` environment variable and set `FLASK_DEBUG=0`.
# BORROWBUDDY

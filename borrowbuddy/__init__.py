"""BorrowBuddy application package."""
from flask import Flask
from .config import BASE_DIR
from .config import SECRET_KEY
from .database import create_table
from .routes import register_routes


def create_app():
    app = Flask(
        __name__,
        template_folder=str(BASE_DIR / "templates"),
        static_folder=str(BASE_DIR / "static"),
        static_url_path="/static"
    )
    app.config["SECRET_KEY"] = SECRET_KEY
    register_routes(app)
    create_table()
    return app

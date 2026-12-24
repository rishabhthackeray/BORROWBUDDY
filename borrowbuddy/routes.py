"""Register all application routes."""
from .main_routes import register_routes as register_main
from .auth_routes import register_routes as register_auth
from .items_routes import register_routes as register_items


def register_routes(app):
    register_main(app)
    register_auth(app)
    register_items(app)

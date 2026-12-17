"""Реестр blueprints приложения."""
from app.blueprints.admin.catalog import bp as admin_catalog_bp
from app.blueprints.admin.locations import bp as admin_locations_bp
from app.blueprints.admin.matches import bp as admin_matches_bp
from app.blueprints.orders import bp as orders_bp
from app.blueprints.orders_new import bp as orders_new_bp
from app.blueprints.settings import bp as settings_bp


def get_blueprints():
    """Вернуть список blueprints для регистрации в create_app()."""
    return [
        admin_catalog_bp,
        admin_locations_bp,
        admin_matches_bp,
        orders_new_bp,
        orders_bp,
        settings_bp,
    ]

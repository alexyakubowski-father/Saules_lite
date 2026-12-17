"""Пакет saules_lite: фабрика приложения."""
from flask import Flask, redirect, url_for

from app.blueprints import get_blueprints
from app.cli import register_cli as register_uploads_cli
from app.config import load_config
from app.data.db import init_app as init_db_app
from app.logging_setup import setup_logging
from app.paths import ensure_dirs


def create_app(overrides=None):
    """Создать приложение Flask.

    overrides — словарь поверх конфигурации из окружения (для тестов).
    """
    config = load_config(overrides=overrides)

    app = Flask(__name__)
    app.config.from_mapping(config)

    ensure_dirs()
    init_db_app(app)
    setup_logging(app)
    register_uploads_cli(app)

    for blueprint in get_blueprints():
        app.register_blueprint(blueprint)

    @app.route('/')
    def index():
        """Корень: сразу на форму новой заявки."""
        return redirect(url_for('orders_new.new'))

    @app.route('/health')
    def health():
        return 'ok', 200, {'Content-Type': 'text/plain; charset=utf-8'}

    return app

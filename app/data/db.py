"""Подключение к SQLite, PRAGMA, транзакции и инициализация схемы.

Без Alembic: схема создаётся `metadata.create_all`, версия схемы хранится
в `PRAGMA user_version`. Запись — через `transaction(engine)` с явным
`BEGIN IMMEDIATE`, чтобы проверка и изменение шли в одной транзакции.
"""
from contextlib import contextmanager
from pathlib import Path

from flask import current_app
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine

from app.data.models import metadata

SCHEMA_VERSION = 1


def configure_connection(dbapi_connection, _connection_record):
    """Настроить каждое новое соединение SQLite."""
    # Отключаем неявные транзакции pysqlite: BEGIN IMMEDIATE выполняем сами.
    dbapi_connection.isolation_level = None
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute('PRAGMA foreign_keys=ON')
        cursor.execute('PRAGMA journal_mode=WAL')
        cursor.execute('PRAGMA busy_timeout=5000')
    finally:
        cursor.close()


def create_engine_for_path(db_path) -> Engine:
    """Создать движок SQLite для указанного файла БД."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f'sqlite:///{db_path}',
        future=True,
        connect_args={'timeout': 30},
    )
    event.listen(engine, 'connect', configure_connection)
    return engine


def init_db(db_path) -> Engine:
    """Создать движок, таблицы и выставить `PRAGMA user_version`."""
    engine = create_engine_for_path(db_path)
    metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql(f'PRAGMA user_version={SCHEMA_VERSION}')
    return engine


@contextmanager
def transaction(engine):
    """Транзакция записи с BEGIN IMMEDIATE; при ошибке — откат."""
    with engine.connect() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def init_app(app) -> Engine:
    """Инициализировать БД при старте приложения и сохранить движок."""
    engine = init_db(app.config['DB_PATH'])
    app.extensions['lite_db'] = engine
    return engine


def get_engine(app=None) -> Engine:
    """Вернуть движок приложения (по умолчанию — текущего)."""
    app = app or current_app
    return app.extensions['lite_db']

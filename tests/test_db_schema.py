"""Тесты схемы БД: 6 таблиц, user_version, ограничения и нумерация заявок."""
import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from app import create_app
from app.data import counters
from app.data.db import get_engine, transaction


@pytest.fixture()
def app(tmp_path):
    return create_app(overrides={
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'lite.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads'),
        'LOG_FILE': str(tmp_path / 'app.log'),
    })


def test_six_tables_created(app):
    engine = get_engine(app)
    names = set(inspect(engine).get_table_names())
    assert names == {
        'locations', 'products', 'name_matches',
        'orders', 'order_items', 'order_counters',
    }


def test_user_version(app):
    engine = get_engine(app)
    with engine.connect() as conn:
        version = conn.exec_driver_sql('PRAGMA user_version').scalar()
    assert version == 1


def test_foreign_keys_enabled(app):
    engine = get_engine(app)
    with engine.connect() as conn:
        assert conn.exec_driver_sql('PRAGMA foreign_keys').scalar() == 1


def test_order_item_requires_order(app):
    engine = get_engine(app)
    with pytest.raises(IntegrityError), transaction(engine) as conn:
        conn.exec_driver_sql(
            'INSERT INTO order_items (order_id, line_no) VALUES (999, 1)'
        )


def test_match_method_check(app):
    engine = get_engine(app)
    with transaction(engine) as conn:
        conn.exec_driver_sql(
            "INSERT INTO orders (number, created_at) "
            "VALUES ('X-1', '2026-01-01 00:00:00')"
        )
        order_id = conn.exec_driver_sql('SELECT last_insert_rowid()').scalar()

    with pytest.raises(IntegrityError), transaction(engine) as conn:
        conn.exec_driver_sql(
            "INSERT INTO order_items (order_id, line_no, match_method) "
            "VALUES (?, 1, 'bad')",
            (order_id,),
        )


def test_next_order_number(app):
    engine = get_engine(app)
    with transaction(engine) as conn:
        first = counters.next_order_number(conn, '2026-12-09 10:00:00')
    with transaction(engine) as conn:
        second = counters.next_order_number(conn, '2026-12-09 11:00:00')
    with transaction(engine) as conn:
        next_year = counters.next_order_number(conn, '2027-01-02 09:00:00')

    assert first == '261209-0001'
    assert second == '261209-0002'
    assert next_year == '270102-0001'

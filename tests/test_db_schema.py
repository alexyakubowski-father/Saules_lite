"""Тесты схемы БД: 7 таблиц, user_version, ограничения и нумерация заявок."""
import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from app import create_app
from app.data import counters
from app.data.db import get_engine, init_db, transaction


@pytest.fixture()
def app(tmp_path):
    return create_app(overrides={
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'lite.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads'),
        'LOG_FILE': str(tmp_path / 'app.log'),
    })


def test_tables_created(app):
    engine = get_engine(app)
    names = set(inspect(engine).get_table_names())
    assert names == {
        'locations', 'products', 'name_matches',
        'orders', 'order_items', 'order_counters', 'settings',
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


def test_order_items_ai_fields_and_checks(app):
    engine = get_engine(app)
    columns = {
        row['name'] for row in inspect(engine).get_columns('order_items')
    }
    assert {'ai_check', 'ai_confirmed'} <= columns

    with transaction(engine) as conn:
        conn.exec_driver_sql(
            "INSERT INTO orders (number, created_at) "
            "VALUES ('X-2', '2026-01-01 00:00:00')"
        )
        order_id = conn.exec_driver_sql('SELECT last_insert_rowid()').scalar()
        conn.exec_driver_sql(
            "INSERT INTO order_items "
            "(order_id, line_no, ai_check, ai_confirmed) "
            "VALUES (?, 1, 'match', 1)",
            (order_id,),
        )

    with pytest.raises(IntegrityError), transaction(engine) as conn:
        conn.exec_driver_sql(
            "INSERT INTO order_items "
            "(order_id, line_no, ai_check) VALUES (?, 2, 'bad')",
            (order_id,),
        )

    with pytest.raises(IntegrityError), transaction(engine) as conn:
        conn.exec_driver_sql(
            "INSERT INTO order_items "
            "(order_id, line_no, ai_confirmed) VALUES (?, 3, 2)",
            (order_id,),
        )


def test_old_db_gets_ai_columns_idempotently(tmp_path):
    db_path = tmp_path / 'old.db'
    engine = init_db(db_path)
    with transaction(engine) as conn:
        conn.exec_driver_sql('DROP TABLE order_items')
        conn.exec_driver_sql(
            "CREATE TABLE order_items ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "order_id INTEGER NOT NULL, line_no INTEGER NOT NULL, "
            "raw_barcode TEXT, raw_name TEXT, raw_qty TEXT, raw_unit TEXT, "
            "product_id INTEGER, product_name_snapshot TEXT, "
            "barcode_snapshot TEXT, ordered_qty INTEGER NOT NULL DEFAULT 0, "
            "qty_note TEXT, match_method TEXT NOT NULL DEFAULT 'unknown', "
            "candidate_barcode TEXT, candidate_name TEXT, "
            "is_removed INTEGER NOT NULL DEFAULT 0)"
        )
        conn.exec_driver_sql(
            "INSERT INTO orders (number, created_at) "
            "VALUES ('OLD-1', '2026-01-01 00:00:00')"
        )
        order_id = conn.exec_driver_sql('SELECT last_insert_rowid()').scalar()
        conn.exec_driver_sql(
            "INSERT INTO order_items (order_id, line_no, raw_name) "
            "VALUES (?, 1, 'Мыло')",
            (order_id,),
        )
    engine.dispose()

    engine = init_db(db_path)
    engine = init_db(db_path)
    columns = {
        row['name'] for row in inspect(engine).get_columns('order_items')
    }
    assert {'ai_check', 'ai_confirmed'} <= columns
    with engine.connect() as conn:
        row = conn.exec_driver_sql(
            'SELECT ai_check, ai_confirmed FROM order_items'
        ).one()
    assert row[0] is None
    assert row[1] == 0

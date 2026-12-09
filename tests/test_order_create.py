"""Тесты создания заявки: номер, атомарность и сборка позиций."""
import re

import pytest
from sqlalchemy import func, select

from app import create_app
from app.data import order_items as order_items_repo
from app.data import orders as orders_repo
from app.data import products as products_repo
from app.data.db import get_engine, transaction
from app.data.models import order_items as order_items_table
from app.services.orders import build_items_from_ai, create_order


@pytest.fixture()
def app(tmp_path):
    return create_app(overrides={
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'lite.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads'),
        'LOG_FILE': str(tmp_path / 'app.log'),
    })


def _seed_product(app, barcode, name):
    with transaction(get_engine(app)) as conn:
        _, product_id = products_repo.insert_or_update(
            conn, barcode=barcode, name=name)
    return product_id


def _parsed(**overrides):
    """Позиция в формате ядра с разумными значениями по умолчанию."""
    row = {
        'parse_row': 2,
        'raw_name': 'Мыло',
        'raw_quantity': '2',
        'quantity': 2,
        'qty_note': None,
        'barcode': None,
        'final_name': 'Мыло',
        'match_method': 'unknown',
        'candidate_barcode': None,
        'candidate_name': None,
        'raw_barcode': None,
    }
    row.update(overrides)
    return row


def test_number_format(app):
    engine = get_engine(app)

    result = create_order('ООО Тест', [_parsed()], engine=engine)

    assert re.fullmatch(r'\d{6}-\d{4}', result.number)
    assert result.number.endswith('-0001')
    with engine.connect() as conn:
        order = orders_repo.get_order(conn, result.order_id)
    assert order.number == result.number
    assert order.client_name == 'ООО Тест'
    assert order.source_type == 'table'


def test_atomicity_rolls_back_number(app, monkeypatch):
    engine = get_engine(app)

    with monkeypatch.context() as patch:
        def boom(*args, **kwargs):
            raise RuntimeError('сбой посреди транзакции')

        patch.setattr(order_items_repo, 'insert_items', boom)
        with pytest.raises(RuntimeError):
            create_order('Клиент', [_parsed()], engine=engine)

    # Ни заявки, ни позиций не осталось.
    with engine.connect() as conn:
        assert orders_repo.list_orders(conn) == []
        assert conn.execute(
            select(func.count()).select_from(order_items_table)
        ).scalar_one() == 0

    # Номер не израсходован: следующая заявка получает 0001.
    result = create_order('Клиент', [_parsed()], engine=engine)
    assert result.number.endswith('-0001')


def test_items_resolved_and_candidate(app):
    engine = get_engine(app)
    product_id = _seed_product(app, '2000000000015', 'Мыло 500')

    parsed = [
        _parsed(
            parse_row=2, match_method='barcode',
            barcode='2000000000015', raw_barcode='2000000000015',
            final_name='Мыло 500',
        ),
        _parsed(
            parse_row=3, raw_name='Гель', final_name='Гель',
            match_method='name_exact', barcode='2000000000015',
        ),
        _parsed(
            parse_row=4, raw_name='Крем', final_name='Крем',
            match_method='fuzzy_hint', barcode=None,
            candidate_barcode='2000000000015', candidate_name='Мыло 500',
        ),
    ]

    result = create_order('Клиент', parsed, engine=engine)
    with engine.connect() as conn:
        items = order_items_repo.list_items(conn, result.order_id)

    # barcode: товар и снимки заполнены.
    assert items[0].product_id == product_id
    assert items[0].barcode_snapshot == '2000000000015'
    assert items[0].product_name_snapshot == 'Мыло 500'
    assert items[0].ordered_qty == 2
    assert items[0].line_no == 2

    # name_exact: тоже решение, товар известен.
    assert items[1].product_id == product_id
    assert items[1].barcode_snapshot == '2000000000015'

    # fuzzy_hint: только кандидат, товар не назначен.
    assert items[2].product_id is None
    assert items[2].barcode_snapshot is None
    assert items[2].candidate_barcode == '2000000000015'
    assert items[2].candidate_name == 'Мыло 500'


def test_line_no_fallback(app):
    engine = get_engine(app)

    result = create_order(
        'Клиент', [_parsed(parse_row=None)], engine=engine)

    with engine.connect() as conn:
        items = order_items_repo.list_items(conn, result.order_id)
    assert items[0].line_no == 1


def test_build_items_from_ai(app):
    engine = get_engine(app)
    _seed_product(app, '2000000000015', 'Мыло 500')
    with engine.connect() as conn:
        products = {
            row.barcode: {'name': row.name, 'aliases': []}
            for row in products_repo.list_all(conn)
            if row.barcode
        }

    ai_rows = [
        {
            'raw_barcode': '2000000000015', 'raw_name': 'Мыло',
            'raw_qty': '2', 'raw_unit': 'шт',
            'suggested_barcode': None, 'ai_note': None,
        },
        {
            'raw_barcode': None, 'raw_name': 'Мыло 500',
            'raw_qty': '1', 'raw_unit': 'кор',
            'suggested_barcode': '2000000000015', 'ai_note': None,
        },
    ]

    parsed = build_items_from_ai(None, ai_rows, products, {})

    # ШК из строки AI решает: товар и количество разобраны.
    assert parsed[0]['match_method'] == 'barcode'
    assert parsed[0]['barcode'] == '2000000000015'
    assert parsed[0]['quantity'] == 2
    assert parsed[0]['qty_note'] is None
    assert parsed[0]['parse_row'] == 1

    # Подсказка AI сохраняется кандидатом, упаковочная единица — 0 с пометкой.
    assert parsed[1]['match_method'] == 'ai_hint'
    assert parsed[1]['candidate_barcode'] == '2000000000015'
    assert parsed[1]['candidate_name'] == 'Мыло 500'
    assert parsed[1]['quantity'] == 0
    assert parsed[1]['qty_note']
    assert parsed[1]['parse_row'] == 2

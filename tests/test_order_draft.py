"""Блок 4. Правка заявки на экране доводки: количество, товар, соответствия.

Заявки создаются через `app.services.orders.create_order` с подготовленными
`parsed_rows`; проверки — через `app.services.order_edit` и слой данных.
"""
import pytest

from app import create_app
from app.data import name_matches as name_matches_repo
from app.data import order_items as order_items_repo
from app.data import products as products_repo
from app.data.db import get_engine, transaction
from app.services import order_edit
from app.services.orders import create_order


@pytest.fixture()
def app(tmp_path):
    return create_app(overrides={
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'lite.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads' / 'tmp'),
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


def _create(app, parsed, **kwargs):
    return create_order(
        'ООО Тест', parsed, engine=get_engine(app), **kwargs)


def _items(app, order_id):
    with get_engine(app).connect() as conn:
        return order_items_repo.list_items(conn, order_id)


def test_set_quantity_clears_qty_note(app):
    result = _create(app, [_parsed(
        quantity=0, qty_note='неоднозначное количество')])
    item = _items(app, result.order_id)[0]

    state = order_edit.set_item_quantity(
        result.order_id, item.id, 5, engine=get_engine(app))

    assert state['items'][0]['ordered_qty'] == 5
    assert state['items'][0]['qty_note'] == ''
    with get_engine(app).connect() as conn:
        stored = order_items_repo.get_item(conn, item.id)
    assert stored.ordered_qty == 5
    assert stored.qty_note is None


def test_set_product_manual(app):
    product_id = _seed_product(app, '2000000000015', 'Мыло 500')
    result = _create(app, [_parsed(raw_name='Мыло', qty_note='пометка')])
    item = _items(app, result.order_id)[0]

    state = order_edit.set_item_product(
        result.order_id, item.id, product_id, engine=get_engine(app))

    row = state['items'][0]
    assert row['product_id'] == product_id
    assert row['product_name'] == 'Мыло 500'
    assert row['barcode'] == '2000000000015'
    assert row['match_method'] == 'manual'
    assert row['qty_note'] == 'пометка'


def test_remember_creates_match_and_no_duplicate(app):
    product_id = _seed_product(app, '2000000000015', 'Мыло 500')
    result = _create(app, [_parsed(raw_name='Мыло')])
    item = _items(app, result.order_id)[0]

    state = order_edit.set_item_product(
        result.order_id, item.id, product_id, remember=True,
        engine=get_engine(app))
    assert state['remember']['status'] == 'saved'

    with get_engine(app).connect() as conn:
        matches = name_matches_repo.list_matches(conn)
    assert len(matches) == 1
    assert matches[0].product_id == product_id
    assert matches[0].normalized_name == 'мыло'

    state = order_edit.set_item_product(
        result.order_id, item.id, product_id, remember=True,
        engine=get_engine(app))
    assert state['remember']['status'] == 'exists'
    with get_engine(app).connect() as conn:
        matches = name_matches_repo.list_matches(conn)
    assert len(matches) == 1


def test_remember_conflict_not_overwritten(app):
    first_id = _seed_product(app, '2000000000015', 'Мыло 500')
    second_id = _seed_product(app, '2000000000022', 'Мыло 1 кг')
    result = _create(app, [_parsed(raw_name='Мыло')])
    item = _items(app, result.order_id)[0]

    order_edit.set_item_product(
        result.order_id, item.id, first_id, remember=True,
        engine=get_engine(app))
    state = order_edit.set_item_product(
        result.order_id, item.id, second_id, remember=True,
        engine=get_engine(app))

    assert state['remember']['status'] == 'conflict'
    assert state['items'][0]['product_id'] == second_id
    with get_engine(app).connect() as conn:
        match = name_matches_repo.get_match(conn, 'мыло')
    assert match.product_id == first_id


def test_confirm_candidate(app):
    product_id = _seed_product(app, '2000000000015', 'Мыло 500')
    result = _create(app, [_parsed(
        raw_name='Мыло', match_method='ai_hint',
        candidate_barcode='2000000000015', candidate_name='Мыло 500',
    )])
    item = _items(app, result.order_id)[0]

    state = order_edit.confirm_candidate(
        result.order_id, item.id, engine=get_engine(app))

    row = state['items'][0]
    assert row['product_id'] == product_id
    assert row['product_name'] == 'Мыло 500'
    assert row['barcode'] == '2000000000015'
    assert row['match_method'] == 'manual'
    assert row['candidate_barcode'] == ''
    assert row['candidate_name'] == ''


def test_remove_and_restore(app):
    result = _create(app, [_parsed()])
    item = _items(app, result.order_id)[0]

    state = order_edit.set_item_removed(
        result.order_id, item.id, True, engine=get_engine(app))
    assert state['items'][0]['is_removed'] is True

    state = order_edit.set_item_removed(
        result.order_id, item.id, False, engine=get_engine(app))
    assert state['items'][0]['is_removed'] is False


def test_update_header(app):
    result = _create(app, [_parsed()])

    state = order_edit.update_header(
        result.order_id,
        client_name='ООО Новый',
        address='ул. Мира, 1',
        shipment_date='2026-12-10',
        note='примечание',
        engine=get_engine(app),
    )

    order = state['order']
    assert order['client_name'] == 'ООО Новый'
    assert order['address'] == 'ул. Мира, 1'
    assert order['shipment_date'] == '2026-12-10'
    assert order['note'] == 'примечание'


def test_blockers_duplicate_unrecognized_zero(app):
    result = _create(app, [
        _parsed(
            parse_row=2, raw_name='Мыло', match_method='barcode',
            barcode='2000000000015', final_name='Мыло 500'),
        _parsed(
            parse_row=3, raw_name='Мыло', match_method='barcode',
            barcode='2000000000015', final_name='Мыло 500'),
        _parsed(
            parse_row=4, raw_name='Гель', match_method='unknown',
            final_name='Гель'),
        _parsed(
            parse_row=5, raw_name='Крем', quantity=0,
            match_method='unknown', final_name='Крем'),
    ])

    state = order_edit.get_draft(result.order_id, engine=get_engine(app))
    codes = [blocker['code'] for blocker in state['blockers']]

    assert 'duplicate_barcode' in codes
    assert 'unrecognized' in codes
    assert 'zero_qty' in codes


def test_search_products_by_barcode_and_name(app):
    _seed_product(app, '2000000000015', 'Мыло 500')
    _seed_product(app, '2000000000022', 'Гель для душа')

    by_barcode = order_edit.search_products(
        '2000000000015', engine=get_engine(app))
    assert [product['name'] for product in by_barcode] == ['Мыло 500']

    by_name = order_edit.search_products('гель', engine=get_engine(app))
    assert [product['name'] for product in by_name] == ['Гель для душа']

    by_upper = order_edit.search_products('МЫЛО', engine=get_engine(app))
    assert [product['name'] for product in by_upper] == ['Мыло 500']

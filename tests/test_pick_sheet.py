"""Блок 5. Лист отбора: группировка, порядок обхода и блокеры печати."""
import pytest

from app import create_app
from app.data import locations as locations_repo
from app.data import order_items as order_items_repo
from app.data import products as products_repo
from app.data.db import get_engine, transaction
from app.services import pick_sheet
from app.services.orders import create_order


@pytest.fixture()
def app(tmp_path):
    return create_app(overrides={
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'lite.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads' / 'tmp'),
        'LOG_FILE': str(tmp_path / 'app.log'),
    })


def _seed_product(app, barcode, name, location_code=None, zone=None):
    """Товар каталога; при `location_code` — с адресом и зоной."""
    with transaction(get_engine(app)) as conn:
        location_id = None
        if location_code:
            location_id = locations_repo.get_or_create_location(
                conn, location_code, zone=zone)
        _, product_id = products_repo.insert_or_update(
            conn, barcode=barcode, name=name, location_id=location_id)
    return product_id


def _parsed(**overrides):
    """Позиция в формате ядра с разумными значениями по умолчанию."""
    row = {
        'parse_row': 1,
        'raw_name': 'Товар',
        'raw_quantity': '2',
        'quantity': 2,
        'qty_note': None,
        'barcode': None,
        'final_name': 'Товар',
        'match_method': 'barcode',
        'candidate_barcode': None,
        'candidate_name': None,
        'raw_barcode': None,
    }
    row.update(overrides)
    return row


def _create(app, parsed, **kwargs):
    """Заявка без блокеров: дата и адрес заданы по умолчанию."""
    params = {
        'shipment_date': '2026-12-10',
        'address': 'ул. Мира, 1',
    }
    params.update(kwargs)
    return create_order(
        params.pop('client_name', 'ООО Тест'), parsed,
        engine=get_engine(app), **params)


def _sheet(app, order_id):
    return pick_sheet.build_pick_sheet(order_id, engine=get_engine(app))


def test_groups_by_zone_and_walk_order(app):
    _seed_product(app, '2000000000015', 'Товар A2', 'A2', zone='Зона 1')
    _seed_product(app, '2000000000022', 'Товар A10', 'A10', zone='Зона 1')
    _seed_product(app, '2000000000039', 'Товар B1', 'B1', zone='Зона 2')
    _seed_product(app, '2000000000046', 'Без адреса')

    result = _create(app, [
        _parsed(parse_row=1, barcode='2000000000022',
                final_name='Товар A10'),
        _parsed(parse_row=2, barcode='2000000000039',
                final_name='Товар B1'),
        _parsed(parse_row=3, barcode='2000000000015',
                final_name='Товар A2'),
        _parsed(parse_row=4, barcode='2000000000046',
                final_name='Без адреса'),
    ])

    data = _sheet(app, result.order_id)

    assert [group['label'] for group in data['groups']] == [
        'Зона 1', 'Зона 2',
    ]
    zone1 = data['groups'][0]['items']
    assert [item['address'] for item in zone1] == ['A2', 'A10']
    assert [item['name'] for item in zone1] == ['Товар A2', 'Товар A10']
    assert [item['address'] for item in data['groups'][1]['items']] == ['B1']

    assert [item['name'] for item in data['unassigned']] == ['Без адреса']
    assert data['unassigned'][0]['address'] == '—'
    assert data['total_qty'] == 8


def test_group_label_falls_back_to_letter(app):
    _seed_product(app, '2000000000015', 'Товар A2', 'A2')
    _seed_product(app, '2000000000022', 'Товар A10', 'A10')

    result = _create(app, [
        _parsed(parse_row=1, barcode='2000000000022',
                final_name='Товар A10'),
        _parsed(parse_row=2, barcode='2000000000015',
                final_name='Товар A2'),
    ])

    data = _sheet(app, result.order_id)

    assert [group['label'] for group in data['groups']] == ['A']
    assert [item['address'] for item in data['groups'][0]['items']] == [
        'A2', 'A10',
    ]


def test_removed_and_zero_items_not_printed(app):
    _seed_product(app, '2000000000015', 'Товар A2', 'A2')
    _seed_product(app, '2000000000022', 'Удалённый', 'A10')
    _seed_product(app, '2000000000039', 'Нулевой', 'B1')

    result = _create(app, [
        _parsed(parse_row=1, barcode='2000000000015',
                final_name='Товар A2', quantity=2),
        _parsed(parse_row=2, barcode='2000000000022',
                final_name='Удалённый', quantity=5),
        _parsed(parse_row=3, barcode='2000000000039',
                final_name='Нулевой', quantity=0),
    ])

    with get_engine(app).connect() as conn:
        items = order_items_repo.list_items(conn, result.order_id)
    with transaction(get_engine(app)) as conn:
        order_items_repo.update_item(conn, items[1].id, is_removed=1)
        order_items_repo.update_item(conn, items[2].id, is_removed=1)

    data = _sheet(app, result.order_id)

    names = [
        item['name']
        for group in data['groups'] for item in group['items']
    ]
    assert names == ['Товар A2']
    assert data['total_qty'] == 2


def test_blockers_raise(app):
    _seed_product(app, '2000000000015', 'Товар', 'A2')
    result = create_order(
        'ООО Тест',
        [_parsed(parse_row=1, barcode='2000000000015', final_name='Товар')],
        engine=get_engine(app),
    )

    with pytest.raises(pick_sheet.PickSheetBlocked) as exc:
        _sheet(app, result.order_id)

    codes = [blocker['code'] for blocker in exc.value.blockers]
    assert 'no_shipment_date' in codes
    assert 'no_address' in codes


def test_not_found(app):
    with pytest.raises(pick_sheet.PickSheetNotFound):
        _sheet(app, 999)


def test_route_blocked_redirects(app):
    result = create_order(
        'ООО Тест', [_parsed()], engine=get_engine(app))
    client = app.test_client()

    response = client.get(f'/order/{result.order_id}/pick-sheet')

    assert response.status_code == 302
    assert response.headers['Location'].endswith(f'/order/{result.order_id}')

    followed = client.get(
        f'/order/{result.order_id}/pick-sheet', follow_redirects=True)
    body = followed.get_data(as_text=True)
    assert 'Лист отбора' not in body
    assert 'Не указана дата отгрузки' in body


def test_route_renders_sheet(app):
    _seed_product(app, '2000000000015', 'Товар A2', 'A2')
    result = _create(app, [
        _parsed(parse_row=1, barcode='2000000000015',
                final_name='Товар A2'),
    ])
    client = app.test_client()

    response = client.get(f'/order/{result.order_id}/pick-sheet')

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert 'Лист отбора' in body
    assert 'Итого' in body
    assert '10.12.2026' in body
    assert 'Товар A2' in body

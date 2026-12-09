"""Блок 5. Архив заявок: список, поиск и ссылки на печать/экспорт."""
import pytest

from app import create_app
from app.data.db import get_engine
from app.services.orders import create_order


@pytest.fixture()
def app(tmp_path):
    return create_app(overrides={
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'lite.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads' / 'tmp'),
        'LOG_FILE': str(tmp_path / 'app.log'),
    })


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


def _create(app, client_name):
    return create_order(
        client_name, [_parsed()], engine=get_engine(app))


def test_list_contains_created_orders(app):
    first = _create(app, 'ООО Альфа')
    second = _create(app, 'ООО Бета')
    client = app.test_client()

    response = client.get('/orders')

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert first.number in body
    assert second.number in body
    assert 'ООО Альфа' in body
    assert 'ООО Бета' in body


def test_search_by_number(app):
    first = _create(app, 'ООО Альфа')
    second = _create(app, 'ООО Бета')
    client = app.test_client()

    response = client.get('/orders', query_string={'q': first.number})

    body = response.get_data(as_text=True)
    assert first.number in body
    assert second.number not in body


def test_search_by_client(app):
    first = _create(app, 'ООО Альфа')
    second = _create(app, 'ООО Бета')
    client = app.test_client()

    response = client.get('/orders', query_string={'q': 'Бета'})

    body = response.get_data(as_text=True)
    assert second.number in body
    assert first.number not in body


def test_list_has_pick_sheet_and_export_links(app):
    result = _create(app, 'ООО Альфа')
    client = app.test_client()

    body = client.get('/orders').get_data(as_text=True)

    assert f'href="/order/{result.order_id}"' in body
    assert f'/order/{result.order_id}/pick-sheet' in body
    assert f'/order/{result.order_id}/export' in body

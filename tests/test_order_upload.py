"""Тесты загрузки заявки: разметка, создание, архив и AI-ветки."""
import json
import re
from io import BytesIO
from pathlib import Path

import pytest
from openpyxl import Workbook
from PIL import Image

from app import create_app
from app.data import orders as orders_repo
from app.data import products as products_repo
from app.data.db import get_engine, transaction


def _app(tmp_path, **overrides):
    config = {
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'lite.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads'),
        'LOG_FILE': str(tmp_path / 'app.log'),
    }
    config.update(overrides)
    return create_app(overrides=config)


@pytest.fixture()
def app(tmp_path):
    return _app(tmp_path)


@pytest.fixture()
def app_ai(tmp_path):
    return _app(tmp_path, AI_API_KEY='test-key')


def _xlsx_bytes(rows):
    workbook = Workbook()
    sheet = workbook.worksheets[0]
    for row in rows:
        sheet.append(list(row))
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return buffer


def _upload_id(body):
    match = re.search(r'name="upload_id" value="([0-9a-f]{32})"', body)
    assert match, 'upload_id не найден на странице разметки'
    return match.group(1)


def _seed_product(app, barcode, name):
    with transaction(get_engine(app)) as conn:
        products_repo.insert_or_update(conn, barcode=barcode, name=name)


def _order_rows():
    return [
        ['Наименование', 'Штрих-код', 'Количество'],
        ['Мыло', '2000000000015', 2],
    ]


def test_upload_xlsx_shows_map(app):
    client = app.test_client()

    response = client.post('/order/upload', data={
        'client_name': 'ООО Тест',
        'file': (_xlsx_bytes(_order_rows()), 'order.xlsx'),
    }, content_type='multipart/form-data')

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert 'map-form' in body
    assert 'ООО Тест' in body


def test_create_from_map_archives_file(app):
    _seed_product(app, '2000000000015', 'Мыло 500')
    client = app.test_client()

    upload = client.post('/order/upload', data={
        'client_name': 'ООО Тест',
        'file': (_xlsx_bytes(_order_rows()), 'order.xlsx'),
    }, content_type='multipart/form-data')
    upload_id = _upload_id(upload.get_data(as_text=True))

    response = client.post('/order/create', json={
        'upload_id': upload_id,
        'client_name': 'ООО Тест',
        'header_row': 0,
        'force_cols': {'name': 1, 'barcode': 2, 'qty': 3},
    })

    assert response.status_code == 201
    data = response.get_json()
    assert data['number'].endswith('-0001')

    archive_dir = Path(app.config['UPLOAD_DIR']).parent / 'archive'
    assert (archive_dir / f"{data['number']}.xlsx").is_file()

    with get_engine(app).connect() as conn:
        order = orders_repo.get_order(conn, data['order_id'])
    assert order.source_type == 'table'
    assert order.source_file == f"uploads/archive/{data['number']}.xlsx"


def test_doc_rejected(app):
    client = app.test_client()

    response = client.post('/order/upload', data={
        'client_name': 'X',
        'file': (BytesIO(b'x'), 'scan.doc'),
    }, content_type='multipart/form-data', follow_redirects=True)

    body = response.get_data(as_text=True)
    assert 'не поддерживается' in body


def test_image_ai_disabled(app):
    client = app.test_client()

    response = client.post('/order/upload', data={
        'client_name': 'X',
        'file': (BytesIO(b'fake'), 'scan.png'),
    }, content_type='multipart/form-data', follow_redirects=True)

    body = response.get_data(as_text=True)
    assert 'Распознавание изображений отключено' in body


def test_image_ai_enabled_creates_order(app_ai, monkeypatch):
    monkeypatch.setattr(
        'app.blueprints.orders_new.extract_from_image',
        lambda path, catalog: [{
            'raw_barcode': None, 'raw_name': 'Мыло', 'raw_qty': '2',
            'raw_unit': 'шт', 'suggested_barcode': None, 'ai_note': None,
        }],
    )
    client = app_ai.test_client()
    image = BytesIO()
    Image.new('RGB', (200, 150), 'white').save(image, format='PNG')
    image.seek(0)

    uploaded = client.post('/order/upload', data={
        'client_name': 'ООО Тест',
        'file': (image, 'scan.png'),
    }, content_type='multipart/form-data')
    assert uploaded.status_code == 200
    upload_id = _upload_id(uploaded.get_data(as_text=True))

    response = client.post('/order/crop', data={
        'upload_id': upload_id,
        'client_name': 'ООО Тест',
        'selection': json.dumps({'pages': [{
            'page': 0,
            'rect': {'x': 0, 'y': 0, 'w': 1, 'h': 1},
        }]}),
    })

    assert response.status_code == 302
    with get_engine(app_ai).connect() as conn:
        orders = orders_repo.list_orders(conn)
    assert len(orders) == 1
    assert orders[0].source_type == 'ai_image'
    assert orders[0].client_name == 'ООО Тест'


def test_from_text_creates_order(app_ai, monkeypatch):
    monkeypatch.setattr(
        'app.blueprints.orders_new.extract_from_text',
        lambda text, catalog: [{
            'raw_barcode': None, 'raw_name': 'Мыло', 'raw_qty': '2',
            'raw_unit': 'шт', 'suggested_barcode': None, 'ai_note': None,
        }],
    )
    client = app_ai.test_client()

    response = client.post('/order/from-text', data={
        'client_name': 'ООО Тест',
        'raw_text': 'Мыло 2 шт',
    })

    assert response.status_code == 302
    with get_engine(app_ai).connect() as conn:
        orders = orders_repo.list_orders(conn)
    assert len(orders) == 1
    assert orders[0].source_type == 'ai_text'
    assert orders[0].raw_text == 'Мыло 2 шт'


def test_from_text_ai_disabled(app):
    client = app.test_client()

    response = client.post('/order/from-text', data={
        'client_name': 'X',
        'raw_text': 'Мыло 2 шт',
    }, follow_redirects=True)

    body = response.get_data(as_text=True)
    assert 'Распознавание текста отключено' in body


def test_new_form_hides_text_without_ai(app):
    client = app.test_client()

    response = client.get('/order/new')

    assert response.status_code == 200
    assert 'Вставить текст сообщения' not in response.get_data(as_text=True)


def test_new_form_shows_text_with_ai(app_ai):
    client = app_ai.test_client()

    response = client.get('/order/new')

    assert response.status_code == 200
    assert 'Вставить текст сообщения' in response.get_data(as_text=True)


def test_order_stub_renders(app):
    from app.services.orders import create_order

    result = create_order('ООО Тест', [], engine=get_engine(app))
    client = app.test_client()

    response = client.get(f'/order/{result.order_id}')

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert result.number in body
    assert 'ООО Тест' in body

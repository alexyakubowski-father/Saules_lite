"""Блок 4. Экран доводки: рендер, баннер блокеров и split-view исходника."""
from pathlib import Path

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


def _archive_dir(app):
    return Path(app.config['UPLOAD_DIR']).parent / 'archive'


def test_draft_renders_with_blockers(app):
    result = _create(app, [_parsed()])
    client = app.test_client()

    response = client.get(f'/order/{result.order_id}')

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert 'Печать и экспорт заблокированы' in body
    assert 'Не указана дата отгрузки' in body
    assert 'Не указан адрес доставки' in body


def test_split_view_for_ai_image(app):
    archive = _archive_dir(app)
    archive.mkdir(parents=True, exist_ok=True)
    (archive / 'test.png').write_bytes(b'PNGDATA')
    result = _create(
        app, [_parsed()],
        source_type='ai_image', source_file='uploads/archive/test.png')
    client = app.test_client()

    response = client.get(f'/order/{result.order_id}')

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert 'id="source-panel"' in body
    assert 'source-image' in body
    assert f'/order/{result.order_id}/source' in body


def test_split_view_for_ai_pdf(app):
    archive = _archive_dir(app)
    archive.mkdir(parents=True, exist_ok=True)
    (archive / 'test.pdf').write_bytes(b'%PDF-1.4')
    result = _create(
        app, [_parsed()],
        source_type='ai_pdf', source_file='uploads/archive/test.pdf')
    client = app.test_client()

    response = client.get(f'/order/{result.order_id}')

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert 'id="source-panel"' in body
    assert 'source-pdf' in body


def test_split_view_for_ai_text(app):
    result = _create(
        app, [_parsed()], source_type='ai_text', raw_text='Мыло 2 шт')
    client = app.test_client()

    response = client.get(f'/order/{result.order_id}')

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert 'id="source-panel"' in body
    assert 'source-text' in body
    assert 'Мыло 2 шт' in body


def test_no_split_view_for_table(app):
    result = _create(app, [_parsed()], source_type='table')
    client = app.test_client()

    response = client.get(f'/order/{result.order_id}')

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert 'id="source-panel"' not in body


def test_source_serves_file(app):
    archive = _archive_dir(app)
    archive.mkdir(parents=True, exist_ok=True)
    (archive / 'test.png').write_bytes(b'PNGDATA')
    result = _create(
        app, [_parsed()],
        source_type='ai_image', source_file='uploads/archive/test.png')
    client = app.test_client()

    response = client.get(f'/order/{result.order_id}/source')

    assert response.status_code == 200
    assert response.data == b'PNGDATA'


def test_source_rejects_outside_uploads(app):
    secret = Path(app.config['UPLOAD_DIR']).parent.parent / 'secret.txt'
    secret.write_text('secret', encoding='utf-8')
    result = _create(
        app, [_parsed()],
        source_type='ai_image', source_file='../secret.txt')
    client = app.test_client()

    response = client.get(f'/order/{result.order_id}/source')

    assert response.status_code == 404


def test_source_not_available_for_ai_text(app):
    result = _create(
        app, [_parsed()], source_type='ai_text', raw_text='текст')
    client = app.test_client()

    response = client.get(f'/order/{result.order_id}/source')

    assert response.status_code == 404

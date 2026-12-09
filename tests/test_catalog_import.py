"""Тесты импорта каталога из xlsx."""
import pytest
from openpyxl import Workbook

from app import create_app
from app.data import products as products_repo
from app.data.db import get_engine
from app.services.catalog import import_catalog


@pytest.fixture()
def app(tmp_path):
    return create_app(overrides={
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'lite.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads'),
        'LOG_FILE': str(tmp_path / 'app.log'),
    })


def _make_catalog(path, rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Каталог'
    sheet.append([
        'Наименование', 'Штрих-код', 'Группа',
        'Подгруппа', 'Фасовка', 'Адрес',
    ])
    for row in rows:
        sheet.append(row)
    workbook.save(path)
    return path


def test_import_catalog(app, tmp_path):
    path = _make_catalog(tmp_path / 'catalog.xlsx', [
        ['Мыло 500 мл', '2000000000015', 'Бытовая химия', 'Мыло', '500 мл', 'A1'],
        ['Гель 1 л', '2000000000022', 'Бытовая химия', 'Гели', '1 л', ''],
    ])

    summary = import_catalog(path, engine=get_engine(app))

    assert summary == {'inserted': 2, 'updated': 0, 'total': 2}
    with get_engine(app).connect() as conn:
        rows = products_repo.list_with_locations(conn)
    assert len(rows) == 2
    by_barcode = {row.barcode: row for row in rows}
    assert by_barcode['2000000000015'].location_code == 'A1'
    assert by_barcode['2000000000022'].location_code is None


def test_reimport_updates(app, tmp_path):
    first = _make_catalog(tmp_path / 'catalog.xlsx', [
        ['Мыло 500 мл', '2000000000015', 'Бытовая химия', 'Мыло', '500 мл', ''],
    ])
    import_catalog(first, engine=get_engine(app))

    second = _make_catalog(tmp_path / 'catalog2.xlsx', [
        ['Мыло 500 мл новое', '2000000000015', 'Бытовая химия', 'Мыло', '500 мл', ''],
    ])
    summary = import_catalog(second, engine=get_engine(app))

    assert summary == {'inserted': 0, 'updated': 1, 'total': 1}
    with get_engine(app).connect() as conn:
        product = products_repo.get_by_barcode(conn, '2000000000015')
    assert product.name == 'Мыло 500 мл новое'


def test_upload_route(app, tmp_path):
    path = _make_catalog(tmp_path / 'catalog.xlsx', [
        ['Мыло 500 мл', '2000000000015', 'Бытовая химия', 'Мыло', '500 мл', ''],
    ])
    client = app.test_client()
    with path.open('rb') as file:
        response = client.post(
            '/admin/catalog/upload',
            data={'file': (file, 'catalog.xlsx')},
            content_type='multipart/form-data',
        )

    assert response.status_code == 302
    with get_engine(app).connect() as conn:
        assert products_repo.get_by_barcode(conn, '2000000000015') is not None

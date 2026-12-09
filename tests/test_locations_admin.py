"""Тесты экрана адресов: назначение, порядок зон, экспорт/импорт."""
import re
from io import BytesIO

import pytest
from openpyxl import Workbook, load_workbook

from app import create_app
from app.data import locations as locations_repo
from app.data import products as products_repo
from app.data.db import get_engine, transaction


@pytest.fixture()
def app(tmp_path):
    return create_app(overrides={
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'lite.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads'),
        'LOG_FILE': str(tmp_path / 'app.log'),
    })


def _seed_product(app, barcode='2000000000015', name='Мыло 500 мл'):
    with transaction(get_engine(app)) as conn:
        _, product_id = products_repo.insert_or_update(
            conn, barcode=barcode, name=name,
        )
    return product_id


def test_assign_location_json(app):
    product_id = _seed_product(app)
    client = app.test_client()

    response = client.post(
        '/admin/locations/assign',
        json={'product_id': product_id, 'code': 'a1'},
    )

    assert response.status_code == 200
    assert response.get_json()['code'] == 'A1'
    with get_engine(app).connect() as conn:
        product = products_repo.get_by_id(conn, product_id)
        location = locations_repo.get_by_id(conn, product.location_id)
    assert location.code == 'A1'


def test_assign_invalid_location(app):
    product_id = _seed_product(app)
    client = app.test_client()

    response = client.post(
        '/admin/locations/assign',
        json={'product_id': product_id, 'code': '1A'},
    )

    assert response.status_code == 400


def test_assign_bulk(app):
    first = _seed_product(app, '2000000000015', 'Мыло')
    second = _seed_product(app, '2000000000022', 'Гель')
    client = app.test_client()

    response = client.post(
        '/admin/locations/assign-bulk',
        data={'product_ids': [str(first), str(second)], 'code': 'B12'},
    )

    assert response.status_code == 302
    with get_engine(app).connect() as conn:
        for product_id in (first, second):
            product = products_repo.get_by_id(conn, product_id)
            location = locations_repo.get_by_id(conn, product.location_id)
            assert location.code == 'B12'


def test_zone_order(app):
    _seed_product(app)
    with transaction(get_engine(app)) as conn:
        locations_repo.get_or_create_location(conn, 'A1', zone='Зона А')
        locations_repo.get_or_create_location(conn, 'B1', zone='Зона Б')

    client = app.test_client()
    response = client.post(
        '/admin/locations/zones',
        data={'zone': ['Зона А', 'Зона Б'], 'order': ['2', '1']},
    )

    assert response.status_code == 302
    with get_engine(app).connect() as conn:
        zones = {
            row.zone: row.sort_order
            for row in locations_repo.list_zones(conn)
        }
    assert zones['Зона А'] == 2
    assert zones['Зона Б'] == 1


def test_export_xlsx(app):
    _seed_product(app)
    client = app.test_client()

    response = client.get('/admin/locations/export')

    assert response.status_code == 200
    workbook = load_workbook(BytesIO(response.data), read_only=True)
    sheet = workbook.active
    rows = list(sheet.iter_rows(values_only=True))
    workbook.close()
    assert rows[0][0] == 'Штрих-код'
    assert any(row[1] == 'Мыло 500 мл' for row in rows[1:])


def test_import_preview_and_apply(app, tmp_path):
    product_id = _seed_product(app)
    path = tmp_path / 'locations.xlsx'
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Адреса'
    sheet.append(['Штрих-код', 'Наименование', 'Адрес'])
    sheet.append(['2000000000015', 'Мыло 500 мл', 'C3'])
    workbook.save(path)

    client = app.test_client()
    with path.open('rb') as file:
        response = client.post(
            '/admin/locations/import',
            data={'file': (file, 'locations.xlsx')},
            content_type='multipart/form-data',
        )

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert 'C3' in body

    match = re.search(
        r'name="upload_id" value="([0-9a-f]{32})"', body)
    assert match is not None
    upload_id = match.group(1)

    response = client.post(
        '/admin/locations/import/apply',
        data={'upload_id': upload_id},
    )
    assert response.status_code == 302
    with get_engine(app).connect() as conn:
        product = products_repo.get_by_id(conn, product_id)
        location = locations_repo.get_by_id(conn, product.location_id)
    assert location.code == 'C3'

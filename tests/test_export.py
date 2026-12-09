"""Блок 5. Экспорт заявки в Excel: структура книги, имя файла и блокеры."""
from io import BytesIO
from urllib.parse import quote

import pytest
from openpyxl import load_workbook

from app import create_app
from app.data import order_items as order_items_repo
from app.data import products as products_repo
from app.data.db import get_engine, transaction
from app.services import export as export_service
from app.services.orders import create_order

XLSX_MIME = (
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
)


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


def _export(app, order_id):
    output, filename = export_service.export_order(
        order_id, engine=get_engine(app))
    assert isinstance(output, BytesIO)
    return load_workbook(output), filename


def _rows(workbook):
    return list(workbook['Заявка'].iter_rows(values_only=True))


def _find_row(rows, label):
    """Строка итогов по подписи в третьей колонке."""
    for row in rows:
        if label in row:
            return row
    raise AssertionError(f'Не найдена строка {label!r}')


def test_export_structure(app):
    _seed_product(app, '2000000000015', 'Мыло 500')
    _seed_product(app, '2000000000022', 'Гель для душа')

    result = _create(app, [
        _parsed(parse_row=1, barcode='2000000000015',
                final_name='Мыло 500', quantity=2),
        _parsed(parse_row=2, barcode='2000000000022',
                final_name='Гель для душа', quantity=3),
    ], note='примечание')

    workbook, filename = _export(app, result.order_id)
    rows = _rows(workbook)

    assert workbook.sheetnames == ['Заявка']
    assert filename == f'Заявка_{result.number}.xlsx'

    assert rows[0][:2] == ('Номер заявки', result.number)
    assert rows[1][:2] == ('Клиент', 'ООО Тест')
    assert rows[2][:2] == ('Дата отгрузки', '2026-12-10')
    assert rows[3][:2] == ('Адрес', 'ул. Мира, 1')
    assert rows[4][:2] == ('Примечание', 'примечание')
    assert not any(rows[5])

    assert rows[6] == ('№', 'Штрих-код', 'Наименование', 'Количество')
    assert rows[7] == (1, '2000000000015', 'Мыло 500', 2)
    assert rows[8] == (2, '2000000000022', 'Гель для душа', 3)
    assert not any(rows[9])

    assert _find_row(rows, 'Итого позиций:')[2:] == ('Итого позиций:', 2)
    assert _find_row(rows, 'Итого единиц:')[2:] == ('Итого единиц:', 5)


def test_removed_and_zero_items_not_exported(app):
    _seed_product(app, '2000000000015', 'Товар A2')
    _seed_product(app, '2000000000022', 'Удалённый')
    _seed_product(app, '2000000000039', 'Нулевой')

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

    workbook, _ = _export(app, result.order_id)
    rows = _rows(workbook)

    values = [value for row in rows for value in row if value is not None]
    assert 'Удалённый' not in values
    assert 'Нулевой' not in values
    assert _find_row(rows, 'Итого позиций:')[2:] == ('Итого позиций:', 1)
    assert _find_row(rows, 'Итого единиц:')[2:] == ('Итого единиц:', 2)


def test_export_blocked(app):
    result = create_order(
        'ООО Тест', [_parsed()], engine=get_engine(app))

    with pytest.raises(export_service.ExportBlocked) as exc:
        export_service.export_order(result.order_id, engine=get_engine(app))

    codes = [blocker['code'] for blocker in exc.value.blockers]
    assert 'no_shipment_date' in codes
    assert 'no_address' in codes


def test_not_found(app):
    with pytest.raises(export_service.ExportNotFound):
        export_service.export_order(999, engine=get_engine(app))


def test_route_blocked_redirects(app):
    result = create_order(
        'ООО Тест', [_parsed()], engine=get_engine(app))
    client = app.test_client()

    response = client.get(f'/order/{result.order_id}/export')

    assert response.status_code == 302
    assert response.headers['Location'].endswith(f'/order/{result.order_id}')


def test_route_downloads_xlsx(app):
    _seed_product(app, '2000000000015', 'Мыло 500')
    result = _create(app, [
        _parsed(parse_row=1, barcode='2000000000015',
                final_name='Мыло 500'),
    ])
    client = app.test_client()

    response = client.get(f'/order/{result.order_id}/export')

    assert response.status_code == 200
    assert response.mimetype == XLSX_MIME
    assert quote(f'Заявка_{result.number}.xlsx') in response.headers[
        'Content-Disposition']
    workbook = load_workbook(BytesIO(response.data))
    assert workbook.sheetnames == ['Заявка']

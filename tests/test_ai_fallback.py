"""Передача «парсер → ИИ → не могу обработать» и проверка названий.

Транспорт ИИ подменяется без реальной сети. Проверяются отказы ИИ,
сохранение полей формы, защита данных, сборка позиций и `ai_check`.
"""
import json
import re
from io import BytesIO
from pathlib import Path

import pytest
from openpyxl import Workbook
from sqlalchemy import select

from app import create_app
from app.ai import extractor as extractor_module
from app.ai.extractor import AIHttpError, AIResponseError, AITimeout
from app.core.file_preview import PreviewError
from app.data import order_items as order_items_repo
from app.data import orders as orders_repo
from app.data import products as products_repo
from app.data.db import get_engine, transaction
from app.data.models import order_counters
from app.services.ai_fallback import (
    extract_table_text,
    table_columns,
    table_preview,
)
from app.services.orders import _names_match, build_items_from_ai

VALID_BARCODE = '4813518000013'
VALID_BARCODE_2 = '4813518000020'


def _app(tmp_path, *, ai=False):
    overrides = {
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'lite.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads'),
        'LOG_FILE': str(tmp_path / 'app.log'),
    }
    if ai:
        overrides['AI_API_KEY'] = 'test-key'
    return create_app(overrides=overrides)


def _xlsx_bytes(rows):
    workbook = Workbook()
    sheet = workbook.worksheets[0]
    for row in rows:
        sheet.append(list(row))
    stream = BytesIO()
    workbook.save(stream)
    stream.seek(0)
    return stream


def _upload(client, content, filename, *,
            client_name='ООО Ромашка',
            shipment_date='2026-12-10',
            address='ул. Мира, 1',
            note='Тестовое примечание'):
    return client.post(
        '/order/upload',
        data={
            'client_name': client_name,
            'shipment_date': shipment_date,
            'address': address,
            'note': note,
            'file': (content, filename),
        },
        content_type='multipart/form-data',
    )


def _html(response):
    return response.get_data(as_text=True)


def _upload_id(html):
    match = re.search(r'name="upload_id"\s+value="([0-9a-f]{32})"', html)
    assert match, 'на странице нет upload_id'
    return match.group(1)


def _seed_product(app, barcode, name):
    with transaction(get_engine(app)) as conn:
        products_repo.insert_or_update(conn, barcode=barcode, name=name)


def _orders(app):
    with get_engine(app).connect() as conn:
        return orders_repo.list_orders(conn)


def _items(app, order_id):
    with get_engine(app).connect() as conn:
        return order_items_repo.list_items(conn, order_id)


def _counters(app):
    with get_engine(app).connect() as conn:
        return conn.execute(select(order_counters)).all()


def _envelope(rows):
    content = json.dumps({'rows': rows}, ensure_ascii=False)
    return {'choices': [{'message': {'content': content}}]}


def _mock_ai(monkeypatch, rows, captured=None):
    def fake_post(payload, *, engine=None):
        if captured is not None:
            captured['payload'] = payload
        return _envelope(rows)

    monkeypatch.setattr(extractor_module, '_post_json', fake_post)


def _ai_row(barcode, name, qty='1', unit='шт', suggested=None):
    return {
        'raw_barcode': barcode,
        'raw_name': name,
        'raw_qty': qty,
        'raw_unit': unit,
        'suggested_barcode': suggested,
        'ai_note': None,
    }


def _parser_refusal_upload(client, app, rows, monkeypatch, *,
                           note='Из файла'):
    """Загрузить xlsx и получить экран подтверждения после отказа парсера."""
    uploaded = _upload(
        client, _xlsx_bytes(rows), 'order.xlsx', note=note,
    )
    assert uploaded.status_code == 200
    upload_id = _upload_id(_html(uploaded))
    monkeypatch.setattr(
        'app.blueprints.orders_new.process_file_report',
        lambda *args, **kwargs: (
            [{'error': 'Не удалось найти обязательные колонки'}], [],
        ),
    )
    created = client.post('/order/create', json={
        'upload_id': upload_id,
        'client_name': 'ООО Ромашка',
        'header_row': 0,
        'force_cols': {'name': 1, 'qty': 3, 'barcode': 2},
        'shipment_date': '2026-12-10',
        'address': 'ул. Мира, 1',
        'note': note,
    })
    assert created.status_code == 200, created.get_data(as_text=True)
    screen = client.get(created.get_json()['redirect'])
    assert screen.status_code == 200
    return upload_id, screen


# --- отказы и сохранение полей формы ---------------------------------------

def test_ai_disabled_file_not_parsed_keeps_form_fields(tmp_path, monkeypatch):
    app = _app(tmp_path, ai=False)
    client = app.test_client()
    monkeypatch.setattr(
        'app.blueprints.orders_new.build_preview',
        lambda *args, **kwargs: (_ for _ in ()).throw(
            PreviewError('Ошибка превью')
        ),
    )

    response = _upload(
        client, _xlsx_bytes([
            ['Наименование', 'Количество'],
            ['Мыло жидкое', 2],
        ]), 'broken.xlsx', note='Важное примечание',
    )

    assert response.status_code == 200
    html = _html(response)
    assert 'не могу обработать' in html.lower()
    assert 'ООО Ромашка' in html
    assert 'value="2026-12-10"' in html
    assert 'value="ул. Мира, 1"' in html
    assert 'Важное примечание' in html
    assert _orders(app) == []
    assert _counters(app) == []


@pytest.mark.parametrize('ai_error', [
    AITimeout('ИИ-сервис не ответил вовремя'),
    AIHttpError('ИИ-сервис вернул ошибку 503'),
    AIResponseError('ИИ вернул битый JSON'),
])
def test_ai_enabled_ai_failure_keeps_form_fields(
    tmp_path, monkeypatch, ai_error,
):
    app = _app(tmp_path, ai=True)
    client = app.test_client()
    monkeypatch.setattr(
        'app.blueprints.orders_new.build_preview',
        lambda *args, **kwargs: (_ for _ in ()).throw(
            PreviewError('Ошибка превью')
        ),
    )

    def fail_post(payload, *, engine=None):
        raise ai_error

    monkeypatch.setattr(extractor_module, '_post_json', fail_post)

    response = _upload(
        client, _xlsx_bytes([
            ['Наименование', 'Количество'],
            ['Мыло жидкое', 2],
        ]), 'order.xlsx', note='Сохранить примечание',
    )

    assert response.status_code == 200
    html = _html(response)
    assert 'что уйдёт в ии' in html.lower()
    assert 'value="2026-12-10"' in html
    assert 'value="ул. Мира, 1"' in html
    assert 'Сохранить примечание' in html
    assert _orders(app) == []
    assert _counters(app) == []
    upload_id = _upload_id(html)

    sent = client.post('/order/ai-send', data={
        'upload_id': upload_id,
        'client_name': 'ООО Ромашка',
        'columns': ['0', '1'],
        'shipment_date': '2026-12-10',
        'address': 'ул. Мира, 1',
        'note': 'Сохранить примечание',
    })

    assert sent.status_code == 200
    html = _html(sent)
    assert 'не могу обработать' in html.lower()
    assert str(ai_error) in html
    assert 'value="2026-12-10"' in html
    assert 'value="ул. Мира, 1"' in html
    assert 'Сохранить примечание' in html
    assert _orders(app) == []
    assert _counters(app) == []


def test_ai_disabled_from_text_keeps_fields(tmp_path):
    app = _app(tmp_path, ai=False)
    client = app.test_client()

    response = client.post('/order/from-text', data={
        'client_name': 'ООО Ромашка',
        'shipment_date': '2026-12-10',
        'address': 'ул. Мира, 1',
        'note': 'Текст из чата',
        'raw_text': 'Мыло жидкое 2 шт',
    })

    assert response.status_code == 200
    html = _html(response)
    assert 'не могу обработать' in html.lower()
    assert 'Распознавание текста отключено' in html
    assert 'Мыло жидкое 2 шт' in html
    assert 'Текст из чата' in html
    assert 'value="2026-12-10"' in html
    assert 'value="ул. Мира, 1"' in html
    assert _orders(app) == []


def test_ai_enabled_from_text_failure_keeps_fields(tmp_path, monkeypatch):
    app = _app(tmp_path, ai=True)
    client = app.test_client()

    def fail_post(payload, *, engine=None):
        raise AITimeout('ИИ-сервис не ответил вовремя')

    monkeypatch.setattr(extractor_module, '_post_json', fail_post)

    response = client.post('/order/from-text', data={
        'client_name': 'ООО Ромашка',
        'shipment_date': '2026-12-10',
        'address': 'ул. Мира, 1',
        'note': 'Текст из чата',
        'raw_text': 'Мыло жидкое 2 шт',
    })

    assert response.status_code == 200
    html = _html(response)
    assert 'не могу обработать' in html.lower()
    assert 'не ответил вовремя' in html
    assert 'Мыло жидкое 2 шт' in html
    assert 'Текст из чата' in html
    assert _orders(app) == []
    assert _counters(app) == []


# --- успешные сценарии ИИ ---------------------------------------------------

def test_from_text_creates_ai_text_order(tmp_path, monkeypatch):
    app = _app(tmp_path, ai=True)
    client = app.test_client()
    _seed_product(app, VALID_BARCODE, 'Мыло жидкое')
    captured = {}
    _mock_ai(monkeypatch, [
        _ai_row(VALID_BARCODE, 'Мыло жидкое', qty='2'),
    ], captured)

    response = client.post('/order/from-text', data={
        'client_name': 'ООО Ромашка',
        'shipment_date': '2026-12-10',
        'address': 'ул. Мира, 1',
        'note': 'Из чата',
        'raw_text': 'Мыло жидкое 2 шт',
    })

    assert response.status_code == 302
    order = _orders(app)[0]
    assert order.source_type == 'ai_text'
    assert order.raw_text == 'Мыло жидкое 2 шт'
    items = _items(app, order.id)
    assert len(items) == 1
    assert items[0].ai_check == 'match'
    assert items[0].ai_confirmed == 0
    assert items[0].match_method == 'barcode'
    user_content = captured['payload']['messages'][1]['content']
    assert f'{VALID_BARCODE}\tМыло жидкое' in user_content


def test_text_file_fallback_sends_rows_without_header_and_prices(
    tmp_path, monkeypatch,
):
    app = _app(tmp_path, ai=True)
    client = app.test_client()
    _seed_product(app, VALID_BARCODE, 'Мыло жидкое')
    _seed_product(app, VALID_BARCODE_2, 'Гель для душа')

    upload_id, _ = _parser_refusal_upload(
        client, app,
        [
            ['Заказ клиента ООО Ромашка', '', '', '', ''],
            ['Наименование', 'Штрих-код', 'Количество', 'Цена', 'Сумма'],
            ['Мыло жидкое', VALID_BARCODE, 2, 100, 200],
            ['Гель для душа', VALID_BARCODE_2, 1, 150, 150],
        ],
        monkeypatch,
    )
    captured = {}
    _mock_ai(monkeypatch, [
        _ai_row(VALID_BARCODE, 'Мыло жидкое', qty='2'),
        _ai_row(VALID_BARCODE_2, 'Гель для душа', qty='1'),
    ], captured)

    sent = client.post('/order/ai-send', data={
        'upload_id': upload_id,
        'client_name': 'ООО Ромашка',
        'columns': ['0', '1', '2'],
        'shipment_date': '2026-12-10',
        'address': 'ул. Мира, 1',
        'note': 'Из файла',
    })
    assert sent.status_code == 302, sent.get_data(as_text=True)
    user_content = captured['payload']['messages'][1]['content']
    table_text = user_content.split('Текст сообщения:\n', 1)[1]
    assert 'Мыло жидкое' in table_text
    assert VALID_BARCODE in table_text
    assert 'Гель для душа' in table_text
    assert VALID_BARCODE_2 in table_text
    assert 'Наименование' not in table_text
    assert 'Количество' not in table_text
    assert 'Цена' not in table_text
    assert 'Сумма' not in table_text
    assert 'Заказ клиента' not in table_text
    assert '100' not in table_text
    assert '200' not in table_text
    assert '150' not in table_text

    order = _orders(app)[0]
    assert order.source_type == 'ai_text'
    assert order.source_file == f'uploads/archive/{order.number}.xlsx'
    items = _items(app, order.id)
    assert [item.ai_check for item in items] == ['match', 'match']
    assert all(item.ai_confirmed == 0 for item in items)


def test_upload_preview_error_ai_fallback_creates_order(
    tmp_path, monkeypatch,
):
    app = _app(tmp_path, ai=True)
    client = app.test_client()
    _seed_product(app, VALID_BARCODE, 'Мыло жидкое')
    monkeypatch.setattr(
        'app.blueprints.orders_new.build_preview',
        lambda *args, **kwargs: (_ for _ in ()).throw(
            PreviewError('Ошибка превью')
        ),
    )
    captured = {}
    _mock_ai(monkeypatch, [
        _ai_row(VALID_BARCODE, 'Мыло жидкое', qty='2'),
    ], captured)

    response = _upload(
        client, _xlsx_bytes([
            ['Наименование', 'Количество'],
            ['Мыло жидкое', 2],
        ]), 'order.xlsx',
    )

    assert response.status_code == 200
    html = _html(response)
    assert 'что уйдёт в ии' in html.lower()
    assert _orders(app) == []
    upload_id = _upload_id(html)

    sent = client.post('/order/ai-send', data={
        'upload_id': upload_id,
        'client_name': 'ООО Ромашка',
        'columns': ['0', '1'],
        'shipment_date': '2026-12-10',
        'address': 'ул. Мира, 1',
        'note': 'Тестовое примечание',
    })
    assert sent.status_code == 302, sent.get_data(as_text=True)
    order = _orders(app)[0]
    assert order.source_type == 'ai_text'
    item = _items(app, order.id)[0]
    assert item.ai_check == 'match'
    assert item.ai_confirmed == 0


def test_headers_not_determined_returns_cannot_process(
    tmp_path, monkeypatch,
):
    app = _app(tmp_path, ai=True)
    client = app.test_client()
    uploaded = _upload(
        client, _xlsx_bytes([
            ['Мыло жидкое', VALID_BARCODE, 2],
            ['Гель для душа', VALID_BARCODE_2, 1],
        ]), 'order.xlsx',
    )
    assert uploaded.status_code == 200
    upload_id = _upload_id(_html(uploaded))

    def fail_post(payload, *, engine=None):
        raise AssertionError('ИИ не должен вызываться без заголовков')

    monkeypatch.setattr(extractor_module, '_post_json', fail_post)

    created = client.post('/order/create', json={
        'upload_id': upload_id,
        'client_name': 'ООО Ромашка',
        'header_row': 0,
        'force_cols': {'name': None, 'qty': None, 'barcode': None},
        'shipment_date': '2026-12-10',
        'address': 'ул. Мира, 1',
    })

    assert created.status_code == 400
    error = created.get_json()['error']
    assert 'не могу обработать' in error.lower()
    assert 'заголовк' in error.lower()
    assert _orders(app) == []


def test_headers_not_determined_on_preview_error_keeps_fields(
    tmp_path, monkeypatch,
):
    app = _app(tmp_path, ai=True)
    client = app.test_client()
    monkeypatch.setattr(
        'app.blueprints.orders_new.build_preview',
        lambda *args, **kwargs: (_ for _ in ()).throw(
            PreviewError('Ошибка превью')
        ),
    )

    def fail_post(payload, *, engine=None):
        raise AssertionError('ИИ не должен вызываться без заголовков')

    monkeypatch.setattr(extractor_module, '_post_json', fail_post)

    response = _upload(
        client, _xlsx_bytes([
            ['Мыло жидкое', VALID_BARCODE, 2],
        ]), 'order.xlsx', note='Сохранить',
    )

    assert response.status_code == 200
    html = _html(response)
    assert 'не могу обработать' in html.lower()
    assert 'заголовк' in html.lower()
    assert 'Сохранить' in html
    assert _orders(app) == []


# --- сборка позиций и ai_check ----------------------------------------------

@pytest.mark.parametrize('raw_name, product_name, expected', [
    ('Масло лаванды 10 мл', 'Масло лаванда 10 мл', True),
    ('Масло сандал 10 мл', 'Масло лаванда 10 мл', False),
    ('Масло розы 10 мл', 'Масло лаванда 10 мл', False),
    ('Масло эфирное 10 мл', 'Масло лаванда 10 мл', False),
    ('Мыло лаванда 100 г', 'Масло лаванда 10 мл', False),
    ('Мыло жидкое', 'Мыло жидкое', True),
    ('Мыло жыдкое', 'Мыло жидкое', True),
    ('Мыло жидкое 2 шт', 'Мыло жидкое', True),
    ('Масло лаванда 5 мл', 'Масло лаванда 10 мл', False),
    ('', 'Мыло жидкое', False),
    ('Мыло жидкое', '', False),
])
def test_names_match_strict(raw_name, product_name, expected):
    assert _names_match(raw_name, product_name) is expected


def test_extract_table_text_stops_at_total_row(tmp_path):
    path = tmp_path / 'order.xlsx'
    path.write_bytes(_xlsx_bytes([
        ['Наименование', 'Штрих-код', 'Количество'],
        ['Мыло жидкое', VALID_BARCODE, 2],
        ['Итого:', '', 2],
        ['Директор Иванов И.И. тел. +7 900 000-00-00', '', ''],
        ['Адрес доставки: ул. Мира, 1', '', ''],
    ]).getvalue())

    text, count = extract_table_text(path)

    assert count == 1
    assert 'Мыло жидкое' in text
    assert VALID_BARCODE in text
    assert 'Итого' not in text
    assert 'Директор' not in text
    assert '+7 900' not in text
    assert 'Адрес доставки' not in text


def test_ai_check_all_four_values():
    products_dict = {
        VALID_BARCODE: {'name': 'Мыло жидкое', 'aliases': []},
        VALID_BARCODE_2: {'name': 'Гель для душа', 'aliases': []},
    }
    rows = [
        _ai_row(VALID_BARCODE, 'Мыло жидкое', qty='2'),
        _ai_row(VALID_BARCODE, 'Гель для душа', qty='1'),
        _ai_row(None, 'Мыло жидкое', qty='3'),
        _ai_row('9999999999999', 'Неизвестный товар', qty='1'),
    ]

    parsed = build_items_from_ai(None, rows, products_dict, {})

    assert [item['ai_check'] for item in parsed] == [
        'match', 'mismatch', 'name_candidate', 'none',
    ]
    assert parsed[0]['match_method'] == 'barcode'
    assert parsed[0]['barcode'] == VALID_BARCODE
    assert parsed[1]['match_method'] == 'barcode'
    assert parsed[1]['barcode'] == VALID_BARCODE
    assert parsed[1]['final_name'] == 'Мыло жидкое'
    assert parsed[2]['match_method'] == 'ai_hint'
    assert parsed[2]['barcode'] is None
    assert parsed[2]['candidate_barcode'] == VALID_BARCODE
    assert parsed[2]['candidate_name'] == 'Мыло жидкое'
    assert parsed[3]['match_method'] == 'barcode_unknown'
    assert parsed[3]['candidate_barcode'] is None
    assert all(item['ai_confirmed'] == 0 for item in parsed)


def test_from_text_saves_all_ai_check_values(tmp_path, monkeypatch):
    app = _app(tmp_path, ai=True)
    client = app.test_client()
    _seed_product(app, VALID_BARCODE, 'Мыло жидкое')
    _seed_product(app, VALID_BARCODE_2, 'Гель для душа')
    _mock_ai(monkeypatch, [
        _ai_row(VALID_BARCODE, 'Мыло жидкое', qty='2'),
        _ai_row(VALID_BARCODE, 'Гель для душа', qty='1'),
        _ai_row(None, 'Мыло жидкое', qty='3'),
        _ai_row('9999999999999', 'Неизвестный товар', qty='1'),
    ])

    response = client.post('/order/from-text', data={
        'client_name': 'ООО Ромашка',
        'raw_text': 'текст заказа',
    })

    assert response.status_code == 302
    order = _orders(app)[0]
    items = _items(app, order.id)
    assert [item.ai_check for item in items] == [
        'match', 'mismatch', 'name_candidate', 'none',
    ]
    assert all(item.ai_confirmed == 0 for item in items)
    assert items[2].candidate_barcode == VALID_BARCODE
    assert items[2].candidate_name == 'Мыло жидкое'
    assert items[2].match_method == 'ai_hint'
    assert items[2].product_id is None
    assert items[2].barcode_snapshot is None


# --- подтверждение колонок перед отправкой в ИИ ---------------------------

def test_ai_confirm_screen_lists_columns_and_disables_prices(
    tmp_path, monkeypatch,
):
    app = _app(tmp_path, ai=True)
    client = app.test_client()

    def fail_post(payload, *, engine=None):
        raise AssertionError('ИИ не должен вызываться до подтверждения')

    monkeypatch.setattr(extractor_module, '_post_json', fail_post)

    upload_id, screen = _parser_refusal_upload(
        client, app,
        [
            ['Заказ клиента', '', '', '', '', ''],
            ['Наименование', '', 'Количество', 'Цена', 'Сумма', 'Стоимость'],
            ['Мыло жидкое', VALID_BARCODE, 2, 100, 200, 200],
        ],
        monkeypatch,
    )
    html = _html(screen)
    assert 'что уйдёт в ии' in html.lower()
    assert 'Наименование' in html
    assert 'Колонка 2' in html
    assert 'Количество' in html
    assert 'Цена' in html
    assert 'Сумма' in html
    assert 'Стоимость' in html
    assert 'внешнему провайдеру' in html
    assert 'Итого' in html
    assert re.search(r'name="columns" value="0"[^>]*checked', html)
    assert re.search(r'name="columns" value="1"[^>]*checked', html)
    assert re.search(r'name="columns" value="2"[^>]*checked', html)
    assert not re.search(r'name="columns" value="3"[^>]*checked', html)
    assert not re.search(r'name="columns" value="4"[^>]*checked', html)
    assert not re.search(r'name="columns" value="5"[^>]*checked', html)
    assert upload_id in html
    assert _orders(app) == []


def test_ai_confirm_sends_only_enabled_columns(tmp_path, monkeypatch):
    app = _app(tmp_path, ai=True)
    client = app.test_client()
    _seed_product(app, VALID_BARCODE, 'Мыло жидкое')

    upload_id, _ = _parser_refusal_upload(
        client, app,
        [
            ['Наименование', 'Штрих-код', 'Количество', 'Цена', 'Сумма'],
            ['Мыло жидкое', VALID_BARCODE, 2, 100, 200],
            ['Итого:', '', 2, 100, 200],
            ['Директор Иванов', '', '', '', ''],
        ],
        monkeypatch,
    )
    captured = {}
    _mock_ai(monkeypatch, [
        _ai_row(VALID_BARCODE, 'Мыло жидкое', qty='2'),
    ], captured)

    sent = client.post('/order/ai-send', data={
        'upload_id': upload_id,
        'client_name': 'ООО Ромашка',
        'columns': ['0', '2'],
        'shipment_date': '2026-12-10',
        'address': 'ул. Мира, 1',
        'note': 'Из файла',
    })
    assert sent.status_code == 302, sent.get_data(as_text=True)
    user_content = captured['payload']['messages'][1]['content']
    table_text = user_content.split('Текст сообщения:\n', 1)[1]
    assert 'Мыло жидкое' in table_text
    assert '2' in table_text
    assert VALID_BARCODE not in table_text
    assert '100' not in table_text
    assert '200' not in table_text
    assert 'Наименование' not in table_text
    assert 'Цена' not in table_text
    assert 'Итого' not in table_text
    assert 'Директор' not in table_text
    assert _orders(app)[0].source_type == 'ai_text'


def test_ai_confirm_all_columns_disabled_returns_cannot_process(
    tmp_path, monkeypatch,
):
    app = _app(tmp_path, ai=True)
    client = app.test_client()

    upload_id, _ = _parser_refusal_upload(
        client, app,
        [
            ['Наименование', 'Количество'],
            ['Мыло жидкое', 2],
        ],
        monkeypatch,
        note='Важное примечание',
    )

    def fail_post(payload, *, engine=None):
        raise AssertionError('ИИ не должен вызываться без колонок')

    monkeypatch.setattr(extractor_module, '_post_json', fail_post)

    sent = client.post('/order/ai-send', data={
        'upload_id': upload_id,
        'client_name': 'ООО Ромашка',
        'shipment_date': '2026-12-10',
        'address': 'ул. Мира, 1',
        'note': 'Важное примечание',
    })
    assert sent.status_code == 400
    html = _html(sent)
    assert 'не могу обработать' in html.lower()
    assert 'колонк' in html.lower()
    assert 'value="2026-12-10"' in html
    assert 'value="ул. Мира, 1"' in html
    assert 'Важное примечание' in html
    assert _orders(app) == []


def test_ai_confirm_preserves_fields_and_cancel_returns_to_form(
    tmp_path, monkeypatch,
):
    app = _app(tmp_path, ai=True)
    client = app.test_client()

    _, screen = _parser_refusal_upload(
        client, app,
        [
            ['Наименование', 'Количество'],
            ['Мыло жидкое', 2],
        ],
        monkeypatch,
        note='Важное примечание',
    )
    html = _html(screen)
    assert 'value="2026-12-10"' in html
    assert 'value="ул. Мира, 1"' in html
    assert 'Важное примечание' in html
    match = re.search(r'<a class="btn" href="([^"]+)">Отмена</a>', html)
    assert match, 'на экране подтверждения нет ссылки «Отмена»'
    cancel_url = match.group(1).replace('&amp;', '&')
    form_page = client.get(cancel_url)
    assert form_page.status_code == 200
    form_html = _html(form_page)
    assert 'value="2026-12-10"' in form_html
    assert 'value="ул. Мира, 1"' in form_html
    assert 'Важное примечание' in form_html
    assert 'ООО Ромашка' in form_html


def test_table_columns_and_preview(tmp_path):
    path = tmp_path / 'order.xlsx'
    path.write_bytes(_xlsx_bytes([
        ['Наименование', '', 'Количество', 'Цена', 'Сумма'],
        ['Мыло жидкое', VALID_BARCODE, 2, 100, 200],
        ['Итого:', '', 2, 100, 200],
        ['Директор', '', '', '', ''],
    ]).getvalue())

    labels, price_indices = table_columns(path)
    assert labels == [
        'Наименование', 'Колонка 2', 'Количество', 'Цена', 'Сумма',
    ]
    assert price_indices == [3, 4]

    preview = table_preview(path)
    assert preview['rows_total'] == 1
    assert len(preview['rows']) == 1
    assert preview['rows'][0][0] == 'Мыло жидкое'
    assert preview['columns'][1]['label'] == 'Колонка 2'

    text, count = extract_table_text(path, columns=[0, 2])
    assert count == 1
    assert text == 'Мыло жидкое\t2'

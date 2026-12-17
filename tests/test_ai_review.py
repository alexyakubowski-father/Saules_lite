"""Пометки ИИ, подтверждение строк и блокеры печати/экспорта в черновике."""
import json
import re

import pytest

from app import create_app
from app.data import order_items as order_items_repo
from app.data import products as products_repo
from app.data.db import get_engine, transaction
from app.domain import validation
from app.services import export as export_service
from app.services import order_edit
from app.services import pick_sheet
from app.services.orders import create_order

VALID_BARCODE = '4813518000013'
VALID_BARCODE_2 = '4813518000020'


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
        'ai_check': None,
        'ai_confirmed': 0,
    }
    row.update(overrides)
    return row


def _create(app, parsed, **kwargs):
    params = {
        'shipment_date': '2026-12-10',
        'address': 'ул. Мира, 1',
    }
    params.update(kwargs)
    return create_order(
        params.pop('client_name', 'ООО Тест'), parsed,
        engine=get_engine(app), **params)


def _items(app, order_id):
    with get_engine(app).connect() as conn:
        return order_items_repo.list_items(conn, order_id)


def _state_from_html(html):
    match = re.search(
        r'<script id="draft-state" type="application/json">(.*?)</script>',
        html, re.S,
    )
    assert match, 'в HTML нет draft-state'
    return json.loads(match.group(1))


# --- пометки и фильтр -------------------------------------------------------

def test_ai_marks_and_checks_in_draft_state(app):
    checks = ['match', 'mismatch', 'name_candidate', 'none']
    parsed = []
    for index, check in enumerate(checks, start=1):
        parsed.append(_parsed(
            parse_row=index,
            raw_name=f'Строка {index}',
            final_name=f'Товар {index}',
            match_method=(
                'barcode' if check in ('match', 'mismatch') else 'unknown'
            ),
            barcode=(
                VALID_BARCODE if check == 'match'
                else VALID_BARCODE_2 if check == 'mismatch'
                else None
            ),
            ai_check=check,
            ai_confirmed=0,
        ))
    result = _create(app, parsed, source_type='ai_text', raw_text='текст')
    client = app.test_client()

    response = client.get(f'/order/{result.order_id}')
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    state = _state_from_html(html)

    assert state['order']['source_type'] == 'ai_text'
    assert state['problems']['ai_unconfirmed'] == 4
    assert [item['ai_check'] for item in state['items']] == checks
    assert all(item['is_ai'] is True for item in state['items'])
    assert all(item['ai_confirmed'] is False for item in state['items'])
    assert all(item['is_ai_unconfirmed'] is True for item in state['items'])
    assert [item['ai_check_label'] for item in state['items']] == [
        'Распознано ИИ: ШК и название совпадают',
        'Распознано ИИ: ШК и название расходятся',
        'Распознано ИИ: кандидат по названию',
        'Не распознано',
    ]

    assert 'распознано ИИ' in html
    assert 'Распознано ИИ: ШК и название совпадают' in html
    assert 'Распознано ИИ: ШК и название расходятся' in html
    assert 'Распознано ИИ: кандидат по названию' in html
    assert 'Не распознано' in html
    assert 'Показать только строки ИИ' in html
    assert 'Подтвердить все совпавшие' in html
    assert 'Подтвердить' in html
    assert 'data-is-ai="1"' in html
    assert 'data-ai-check="match"' in html
    assert 'data-ai-confirmed="0"' in html
    assert 'строка ИИ требует подтверждения' in html


def test_table_order_has_no_ai_marks_or_filter(app):
    result = _create(app, [_parsed(
        raw_name='Товар', final_name='Товар',
        match_method='barcode', barcode=VALID_BARCODE,
    )], source_type='table')
    client = app.test_client()

    html = client.get(f'/order/{result.order_id}').get_data(as_text=True)
    state = _state_from_html(html)

    assert state['order']['source_type'] == 'table'
    assert state['items'][0]['is_ai'] is False
    assert state['items'][0]['is_ai_unconfirmed'] is False
    assert state['problems']['ai_unconfirmed'] == 0
    assert 'Показать только строки ИИ' not in html
    assert 'Подтвердить все совпавшие' not in html
    assert 'data-is-ai="0"' in html


# --- подтверждение строк ----------------------------------------------------

def test_confirm_single_item(app):
    result = _create(app, [_parsed(
        raw_name='Мыло', final_name='Мыло',
        match_method='barcode', barcode=VALID_BARCODE,
        ai_check='match', ai_confirmed=0,
    )], source_type='ai_text')
    item = _items(app, result.order_id)[0]
    client = app.test_client()

    response = client.post(
        f'/order/{result.order_id}/items/{item.id}/ai-confirm', json={},
    )
    assert response.status_code == 200
    state = response.get_json()
    item_state = state['items'][0]
    assert item_state['ai_confirmed'] is True
    assert item_state['is_ai_unconfirmed'] is False
    assert state['problems']['ai_unconfirmed'] == 0
    assert _items(app, result.order_id)[0].ai_confirmed == 1

    # Повторное подтверждение безопасно.
    again = client.post(
        f'/order/{result.order_id}/items/{item.id}/ai-confirm', json={},
    )
    assert again.status_code == 200
    assert _items(app, result.order_id)[0].ai_confirmed == 1


def test_confirm_all_matched_only_match(app):
    checks = ['match', 'match', 'mismatch', 'name_candidate', 'none']
    parsed = []
    for index, check in enumerate(checks, start=1):
        parsed.append(_parsed(
            parse_row=index,
            raw_name=f'Строка {index}',
            final_name=f'Товар {index}',
            match_method=(
                'barcode' if check in ('match', 'mismatch') else 'unknown'
            ),
            barcode=(
                VALID_BARCODE if index == 1
                else VALID_BARCODE_2 if check in ('match', 'mismatch')
                else None
            ),
            ai_check=check,
            ai_confirmed=0,
        ))
    result = _create(app, parsed, source_type='ai_text')
    client = app.test_client()

    response = client.post(
        f'/order/{result.order_id}/ai-confirm-matched', json={},
    )
    assert response.status_code == 200
    state = response.get_json()
    assert [item['ai_confirmed'] for item in state['items']] == [
        True, True, False, False, False,
    ]
    assert state['problems']['ai_unconfirmed'] == 3
    assert [item.ai_confirmed for item in _items(app, result.order_id)] == [
        1, 1, 0, 0, 0,
    ]


def test_manual_product_selection_confirms_ai_item(app):
    product_id = _seed_product(app, VALID_BARCODE, 'Мыло жидкое')
    result = _create(app, [_parsed(
        raw_name='Мыло', final_name='Мыло',
        match_method='barcode_unknown', ai_check='none', ai_confirmed=0,
    )], source_type='ai_text')
    item = _items(app, result.order_id)[0]
    client = app.test_client()

    response = client.post(
        f'/order/{result.order_id}/items/{item.id}/product',
        json={'product_id': product_id},
    )
    assert response.status_code == 200
    state = response.get_json()
    assert state['items'][0]['ai_confirmed'] is True
    assert state['items'][0]['is_ai_unconfirmed'] is False
    stored = _items(app, result.order_id)[0]
    assert stored.product_id == product_id
    assert stored.match_method == 'manual'
    assert stored.ai_confirmed == 1


# --- блокер печати/экспорта -------------------------------------------------

def test_ai_unconfirmed_blocks_print_and_export_and_unblocks(app):
    result = _create(app, [_parsed(
        raw_name='Мыло', final_name='Мыло',
        match_method='barcode', barcode=VALID_BARCODE,
        ai_check='match', ai_confirmed=0,
    )], source_type='ai_text')
    item = _items(app, result.order_id)[0]
    client = app.test_client()

    with pytest.raises(pick_sheet.PickSheetBlocked) as exc:
        pick_sheet.build_pick_sheet(result.order_id, engine=get_engine(app))
    assert 'ai_unconfirmed' in [b['code'] for b in exc.value.blockers]

    with pytest.raises(export_service.ExportBlocked) as exc:
        export_service.export_order(result.order_id, engine=get_engine(app))
    assert 'ai_unconfirmed' in [b['code'] for b in exc.value.blockers]

    blocked_sheet = client.get(f'/order/{result.order_id}/pick-sheet')
    assert blocked_sheet.status_code == 302
    blocked_export = client.get(f'/order/{result.order_id}/export')
    assert blocked_export.status_code == 302

    order_edit.confirm_item(result.order_id, item.id, engine=get_engine(app))

    sheet = pick_sheet.build_pick_sheet(
        result.order_id, engine=get_engine(app))
    assert sheet['total_qty'] == 2
    output, filename = export_service.export_order(
        result.order_id, engine=get_engine(app))
    assert filename.endswith('.xlsx')
    assert output.getvalue()

    assert client.get(
        f'/order/{result.order_id}/pick-sheet').status_code == 200
    assert client.get(
        f'/order/{result.order_id}/export').status_code == 200


def test_removed_unconfirmed_ai_row_does_not_block(app):
    result = _create(app, [
        _parsed(
            parse_row=1, raw_name='Мыло', final_name='Мыло',
            match_method='barcode', barcode=VALID_BARCODE,
            ai_check='match', ai_confirmed=0,
        ),
        _parsed(
            parse_row=2, raw_name='Гель', final_name='Гель',
            match_method='barcode', barcode=VALID_BARCODE_2,
            ai_check='match', ai_confirmed=1,
        ),
    ], source_type='ai_text')
    items = _items(app, result.order_id)

    order_edit.set_item_removed(
        result.order_id, items[0].id, True, engine=get_engine(app))

    sheet = pick_sheet.build_pick_sheet(
        result.order_id, engine=get_engine(app))
    assert sheet['total_qty'] == 2
    output, _ = export_service.export_order(
        result.order_id, engine=get_engine(app))
    assert output.getvalue()


def test_validation_ai_unconfirmed_independent_of_ai_check():
    order = {
        'shipment_date': '2026-12-10',
        'address': 'ул. Мира, 1',
        'source_type': 'ai_text',
    }
    for check in ('match', 'mismatch', 'name_candidate', 'none'):
        item = {
            'id': 1,
            'line_no': 1,
            'raw_name': 'Товар',
            'product_name_snapshot': 'Товар',
            'barcode_snapshot': VALID_BARCODE,
            'ordered_qty': 2,
            'qty_note': None,
            'match_method': 'barcode',
            'ai_check': check,
            'ai_confirmed': 0,
            'is_removed': 0,
        }
        codes = [b['code'] for b in validation.blockers(order, [item])]
        assert 'ai_unconfirmed' in codes

        item['ai_confirmed'] = 1
        assert validation.blockers(order, [item]) == []

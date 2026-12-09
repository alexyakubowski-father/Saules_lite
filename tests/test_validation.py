"""T3.5. Проверки отправки черновика (SPEC §9 п.4–6, §11).

Тесты чистые: только словари и объекты, без приложения и БД.
"""
import copy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.domain.validation import (
    MAX_QTY,
    NO_NAME,
    blockers,
    warnings,
)


def _order(**overrides):
    data = {'shipment_date': '2026-12-10', 'address': 'ул. Мира, 1'}
    data.update(overrides)
    return data


def _item(**overrides):
    data = {
        'id': 1,
        'line_no': 1,
        'raw_name': 'Товар',
        'product_name_snapshot': 'Товар',
        'barcode_snapshot': '4600000000001',
        'ordered_qty': 3,
        'qty_note': None,
        'match_method': 'barcode',
        'is_removed': 0,
    }
    data.update(overrides)
    return data


def _codes(result):
    return [issue['code'] for issue in result]


# --- шапка -----------------------------------------------------------------

def test_missing_shipment_date():
    for value in (None, '', '   '):
        result = blockers(_order(shipment_date=value), [_item()])
        assert _codes(result) == ['no_shipment_date']


def test_missing_address():
    for value in (None, '', '   '):
        result = blockers(_order(address=value), [_item()])
        assert _codes(result) == ['no_address']


# --- распознавание ---------------------------------------------------------

@pytest.mark.parametrize(
    'method', ['unknown', 'barcode_unknown', 'fuzzy_hint'],
)
def test_unrecognized_method(method):
    result = blockers(_order(), [_item(match_method=method)])
    assert _codes(result) == ['unrecognized']
    assert method in result[0]['text']


@pytest.mark.parametrize('method', ['barcode', 'name_exact', 'manual'])
def test_trusted_method(method):
    assert blockers(_order(), [_item(match_method=method)]) == []


def test_trusted_method_without_product_fields_is_not_checked():
    item = _item(
        match_method='manual', product_id=None, barcode_snapshot=None,
    )
    assert blockers(_order(), [item]) == []


def test_nameless_snapshot_is_blocker():
    item = _item(
        product_name_snapshot=NO_NAME, raw_name=NO_NAME,
        match_method='unknown',
    )
    assert _codes(blockers(_order(), [item])) == ['no_name']


def test_nameless_raw_when_snapshot_empty_is_blocker():
    item = _item(
        product_name_snapshot='', raw_name=NO_NAME, match_method='unknown',
    )
    assert _codes(blockers(_order(), [item])) == ['no_name']


def test_no_name_has_priority_over_unrecognized():
    item = _item(
        product_name_snapshot=NO_NAME, raw_name=NO_NAME,
        match_method='fuzzy_hint',
    )
    assert _codes(blockers(_order(), [item])) == ['no_name']


def test_manual_selection_clears_nameless():
    item = _item(
        product_name_snapshot='Выбранный товар', raw_name=NO_NAME,
        match_method='manual',
    )
    assert blockers(_order(), [item]) == []


# --- дубликаты -------------------------------------------------------------

def test_duplicate_barcode_is_one_blocker_per_group():
    items = [
        _item(id=1, line_no=1, barcode_snapshot='111'),
        _item(id=2, line_no=2, barcode_snapshot='111'),
        _item(id=3, line_no=3, barcode_snapshot='222'),
    ]
    result = blockers(_order(), items)
    assert _codes(result) == ['duplicate_barcode']
    assert result[0]['line_nos'] == [1, 2]
    assert result[0]['item_ids'] == [1, 2]
    assert result[0]['barcode'] == '111'


def test_duplicate_three_lines_single_blocker():
    items = [
        _item(id=1, line_no=1, barcode_snapshot='111'),
        _item(id=2, line_no=2, barcode_snapshot='111'),
        _item(id=3, line_no=3, barcode_snapshot='111'),
    ]
    result = blockers(_order(), items)
    assert _codes(result) == ['duplicate_barcode']
    assert result[0]['line_nos'] == [1, 2, 3]


def test_removed_duplicate_not_counted():
    items = [
        _item(id=1, line_no=1, barcode_snapshot='111'),
        _item(id=2, line_no=2, barcode_snapshot='111', is_removed=1),
    ]
    assert blockers(_order(), items) == []


def test_empty_barcodes_are_not_duplicates():
    items = [
        _item(id=1, line_no=1, barcode_snapshot=''),
        _item(id=2, line_no=2, barcode_snapshot=None),
    ]
    assert blockers(_order(), items) == []


# --- пустая заявка ---------------------------------------------------------

def test_empty_order_without_items():
    assert _codes(blockers(_order(), [])) == ['empty_order']


def test_empty_order_when_all_items_removed():
    items = [_item(is_removed=1)]
    assert _codes(blockers(_order(), items)) == ['empty_order']


def test_removed_problem_items_are_ignored():
    items = [
        _item(id=1, line_no=1, barcode_snapshot='111'),
        _item(
            id=2, line_no=2, barcode_snapshot='111', is_removed=1,
            match_method='unknown', ordered_qty=0,
            product_name_snapshot=NO_NAME, raw_name=NO_NAME,
        ),
    ]
    assert blockers(_order(), items) == []


# --- количество ------------------------------------------------------------

def test_zero_without_note_is_blocker():
    item = _item(ordered_qty=0, qty_note=None)
    assert _codes(blockers(_order(), [item])) == ['zero_qty']


def test_zero_with_note_is_blocker_by_note():
    item = _item(ordered_qty=0, qty_note='клиент указал 0')
    result = blockers(_order(), [item])
    assert _codes(result) == ['qty_note']
    assert 'клиент указал 0' in result[0]['text']


def test_nonzero_with_note_is_blocker_by_note():
    item = _item(ordered_qty=3, qty_note='неоднозначное количество')
    assert _codes(blockers(_order(), [item])) == ['qty_note']


def test_negative_quantity_is_blocker():
    item = _item(ordered_qty=-5, qty_note=None)
    result = blockers(_order(), [item])
    assert _codes(result) == ['invalid_qty']
    assert '-5' in result[0]['text']


def test_negative_quantity_with_note_has_two_blockers():
    item = _item(ordered_qty=-5, qty_note='ошибка')
    assert _codes(blockers(_order(), [item])) == ['invalid_qty', 'qty_note']


# --- предупреждения --------------------------------------------------------

def test_suspicious_quantity_is_warning_only():
    item = _item(ordered_qty=MAX_QTY + 1, qty_note=None)
    assert blockers(_order(), [item]) == []
    result = warnings(_order(), [item])
    assert _codes(result) == ['suspicious_qty']
    assert str(MAX_QTY + 1) in result[0]['text']


def test_max_quantity_is_not_suspicious():
    item = _item(ordered_qty=MAX_QTY, qty_note=None)
    assert warnings(_order(), [item]) == []


def test_suspicious_with_note_is_blocker_not_warning():
    item = _item(ordered_qty=MAX_QTY + 1, qty_note='подозрительно')
    assert _codes(blockers(_order(), [item])) == ['qty_note']
    assert warnings(_order(), [item]) == []


def test_removed_suspicious_item_is_ignored():
    item = _item(ordered_qty=MAX_QTY + 1, is_removed=1)
    assert warnings(_order(), [item]) == []


def test_valid_order_has_no_blockers_or_warnings():
    items = [
        _item(id=1, line_no=1, barcode_snapshot='111'),
        _item(id=2, line_no=2, barcode_snapshot='222'),
    ]
    assert blockers(_order(), items) == []
    assert warnings(_order(), items) == []


# --- форма входа и порядок -------------------------------------------------

def test_deterministic_order():
    order = _order(shipment_date='', address='')
    items = [
        _item(
            id=1, line_no=1, barcode_snapshot='111',
            match_method='unknown',
        ),
        _item(id=2, line_no=2, barcode_snapshot='111', ordered_qty=0),
    ]
    assert _codes(blockers(order, items)) == [
        'no_shipment_date',
        'no_address',
        'unrecognized',
        'zero_qty',
        'duplicate_barcode',
    ]


def test_objects_and_mappings_give_same_result():
    order = _order()
    items = [
        _item(id=1, line_no=1, barcode_snapshot='111'),
        _item(id=2, line_no=2, barcode_snapshot='111', ordered_qty=0),
    ]
    obj_order = SimpleNamespace(**order)
    obj_items = [SimpleNamespace(**item) for item in items]
    assert blockers(obj_order, obj_items) == blockers(order, items)


def test_missing_line_no_falls_back_to_position():
    item = _item(match_method='unknown')
    del item['line_no']
    result = blockers(_order(), [item])
    assert result[0]['line_nos'] == [1]


def test_inputs_are_not_mutated():
    order = _order(shipment_date='')
    items = [
        _item(id=1, line_no=1, barcode_snapshot='111'),
        _item(id=2, line_no=2, barcode_snapshot='111', ordered_qty=0),
    ]
    expected = copy.deepcopy((order, items))
    blockers(order, items)
    warnings(order, items)
    assert (order, items) == expected

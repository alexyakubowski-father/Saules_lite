"""T1.4. Регрессия парсера на файлах (SPEC §9, «Правила парсера»).

Синтетические xlsx строятся `openpyxl` в `tmp_path`. Каталог передаётся
явно (`FAKE_PRODUCTS`), поэтому `data/products.json` не читается.
Известные расхождения со SPEC помечены `xfail(strict=False)` с причиной,
как в `tests/test_quantity.py`. Исправление ядра — T2.8; блокер дубликата
по ШК — при отправке (T3.5), не в парсере.
"""
import pandas as pd
import pytest
from openpyxl import Workbook
from app.core.header_detector import detect_headers
from app.core.parser_core import (
    NO_NAME,
    _clean_column_labels,
    find_table_start,
    process_file_report,
)


def _ean13(prefix12: str) -> str:
    """Вымышленный EAN-13 с корректной контрольной цифрой."""
    assert len(prefix12) == 12
    digits = [int(c) for c in prefix12]
    total = sum(d * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits))
    return prefix12 + str((10 - total % 10) % 10)


FAKE_EAN = _ean13('200000000001')
FAKE_EAN_2 = _ean13('200000000002')
FAKE_PRODUCTS = {
    FAKE_EAN: {'name': 'Тестовый товар А'},
    FAKE_EAN_2: {'name': 'Тестовый товар Б'},
}


def _write_xlsx(tmp_path, filename, rows, merges=()):
    """Создаёт xlsx в tmp_path. merges — [(r1, c1, r2, c2)] (1-based)."""
    wb = Workbook()
    ws = wb.worksheets[0]
    ws.title = 'Лист1'
    for row in rows:
        ws.append(list(row))
    for r1, c1, r2, c2 in merges:
        ws.merge_cells(start_row=r1, start_column=c1, end_row=r2, end_column=c2)
    path = tmp_path / filename
    wb.save(path)
    return path


def _parse(path):
    return process_file_report(str(path), products=FAKE_PRODUCTS, matches={})


def _mapping(path):
    """Роли колонок, которые парсер видит на выбранной им строке шапки."""
    df = pd.read_excel(path, header=None)
    start = find_table_start(df)
    labels = _clean_column_labels(df.iloc[start])
    return detect_headers(labels), labels


def _ok(positions):
    assert positions, 'парсер вернул пустой список'
    assert 'error' not in positions[0], positions[0]
    return positions


def _error_text(positions):
    assert positions and 'error' in positions[0], positions
    return positions[0]['error']


# --- обязательные сценарии SPEC §9 ---

def test_total_at_end(tmp_path):
    path = _write_xlsx(tmp_path, 'total_end.xlsx', [
        ['Наименование', 'Штрих-код', 'Количество'],
        ['Тестовый товар А', FAKE_EAN, 3],
        ['Тестовый товар Б', FAKE_EAN_2, 2],
        ['Итого:', '', 5],
    ])
    positions, warnings = _parse(path)
    _ok(positions)
    assert [p['quantity'] for p in positions] == [3, 2]
    assert not any('НЕ загружены' in w for w in warnings)


def test_total_inside_name_is_not_end(tmp_path):
    path = _write_xlsx(tmp_path, 'total_inside_name.xlsx', [
        ['Наименование', 'Количество'],
        ['Гель для всего тела 250 мл', 2],
        ['Итоговый набор подарочный', 1],
        ['Всё для всего 100 мл', 4],
        ['Итого:', 7],
    ])
    positions, _ = _parse(path)
    _ok(positions)
    assert [p['raw_name'] for p in positions] == [
        'Гель для всего тела 250 мл',
        'Итоговый набор подарочный',
        'Всё для всего 100 мл',
    ]


def test_empty_rows_inside_are_skipped(tmp_path):
    path = _write_xlsx(tmp_path, 'empty_rows_inside.xlsx', [
        ['Наименование', 'Количество'],
        ['Тестовый товар А', 2],
        [None, None],
        ['Тестовый товар Б', 1],
        ['', ''],
        ['Итого:', 3],
    ])
    positions, _ = _parse(path)
    _ok(positions)
    assert [p['raw_name'] for p in positions] == [
        'Тестовый товар А',
        'Тестовый товар Б',
    ]
    assert [p['parse_row'] for p in positions] == [2, 4]


def test_nameless_row_with_quantity(tmp_path):
    path = _write_xlsx(tmp_path, 'nameless_quantity.xlsx', [
        ['Наименование', 'Штрих-код', 'Количество'],
        ['Тестовый товар А', FAKE_EAN, 2],
        [None, None, 5],
        ['Итого:', '', 7],
    ])
    positions, warnings = _parse(path)
    _ok(positions)
    assert len(positions) == 2

    nameless = positions[1]
    # Признак для блокера отправки (T3.5): строка осталась без названия.
    assert nameless['raw_name'] == NO_NAME
    assert nameless['final_name'] == NO_NAME
    assert nameless['quantity'] == 5
    assert any(NO_NAME in w for w in warnings)


def test_nameless_row_with_known_barcode_is_not_silently_named(tmp_path):
    path = _write_xlsx(tmp_path, 'nameless_known_barcode.xlsx', [
        ['Наименование', 'Штрих-код', 'Количество'],
        [None, FAKE_EAN, 5],
        ['Итого:', '', 5],
    ])
    positions, warnings = _parse(path)
    _ok(positions)
    assert len(positions) == 1

    position = positions[0]
    assert position['raw_name'] == NO_NAME
    assert position['final_name'] == NO_NAME
    assert any(NO_NAME in w for w in warnings)


def test_repeated_header_is_skipped(tmp_path):
    path = _write_xlsx(tmp_path, 'repeated_header.xlsx', [
        ['Наименование', 'Количество'],
        ['Тестовый товар А', 2],
        ['Наименование', 'Количество'],
        ['Тестовый товар Б', 1],
        ['Итого:', 3],
    ])
    positions, _ = _parse(path)
    _ok(positions)
    assert [p['raw_name'] for p in positions] == [
        'Тестовый товар А',
        'Тестовый товар Б',
    ]


def test_repeated_header_with_extended_label_is_skipped(tmp_path):
    path = _write_xlsx(tmp_path, 'repeated_header_extended.xlsx', [
        ['Наименование', 'Количество'],
        ['Тестовый товар А', 2],
        ['Наименование товара', 'Количество'],
        ['Тестовый товар Б', 1],
        ['Итого:', 3],
    ])
    positions, _ = _parse(path)
    _ok(positions)
    assert [p['raw_name'] for p in positions] == [
        'Тестовый товар А',
        'Тестовый товар Б',
    ]


def test_products_after_total_are_warned(tmp_path):
    path = _write_xlsx(tmp_path, 'products_after_total.xlsx', [
        ['Наименование', 'Количество'],
        ['Тестовый товар А', 2],
        ['Итого:', 2],
        ['Тестовый товар Б', 1],
        ['Тестовый товар В', 3],
    ])
    positions, warnings = _parse(path)
    _ok(positions)
    assert len(positions) == 1

    warning = next(w for w in warnings if 'НЕ загружены' in w)
    assert '4' in warning
    assert '5' in warning


def test_duplicate_barcode_rows_are_kept(tmp_path):
    # SPEC §9 п.6: парсер загружает обе строки без изменений.
    # Блокер дубликата — при отправке (T3.5), не в парсере.
    path = _write_xlsx(tmp_path, 'duplicate_barcode.xlsx', [
        ['Наименование', 'Штрих-код', 'Количество'],
        ['Тестовый товар А', FAKE_EAN, 2],
        ['Тестовый товар А', FAKE_EAN, 3],
        ['Итого:', '', 5],
    ])
    positions, _ = _parse(path)
    _ok(positions)
    assert len(positions) == 2
    assert [p['quantity'] for p in positions] == [2, 3]
    assert all(p['raw_barcode'] == FAKE_EAN for p in positions)


# --- усложнения шапки ---

@pytest.mark.parametrize('garbage', [
    pytest.param('Кол-во в коробке', id='кол-во-в-коробке'),
    pytest.param('Ед. изм.', id='ед-изм'),
    pytest.param('Ед. изм. (шт)', id='ед-изм-шт'),
    pytest.param('Фасовка', id='фасовка'),
    pytest.param('Упаковка', id='упаковка'),
    pytest.param('Цена', id='цена'),
    pytest.param('Сумма', id='сумма'),
    pytest.param('№', id='номер-строки'),
])
def test_garbage_columns_do_not_replace_quantity(tmp_path, garbage):
    path = _write_xlsx(tmp_path, 'garbage_column.xlsx', [
        ['Наименование', garbage, 'Количество'],
        ['Тестовый товар А', 'x', 2],
        ['Итого:', '', 2],
    ])
    mapping, _ = _mapping(path)
    positions, _ = _parse(path)
    _ok(positions)
    assert mapping.get('quantity') == 'Количество'
    assert positions[0]['quantity'] == 2


def test_unit_column_alone_is_not_quantity(tmp_path):
    path = _write_xlsx(tmp_path, 'unit_column_only.xlsx', [
        ['Наименование', 'Ед. изм. (шт)'],
        ['Тестовый товар А', 'шт'],
        ['Итого:', ''],
    ])
    mapping, _ = _mapping(path)
    assert 'quantity' not in mapping

    positions, _ = _parse(path)
    _error_text(positions)


def test_packaging_quantity_column_is_worse(tmp_path):
    path = _write_xlsx(tmp_path, 'packaging_quantity.xlsx', [
        ['Наименование', 'Количество (кор)', 'Количество (шт)'],
        ['Тестовый товар А', 2, 24],
        ['Итого:', 2, 24],
    ])
    mapping, _ = _mapping(path)
    positions, warnings = _parse(path)
    _ok(positions)
    assert mapping.get('quantity') == 'Количество (шт)'
    assert positions[0]['quantity'] == 24
    assert any('несколько колонок количества' in w.lower() for w in warnings)


def test_multiple_quantity_columns_warn(tmp_path):
    path = _write_xlsx(tmp_path, 'multiple_quantity.xlsx', [
        ['Наименование', 'Кол-во', 'Количество'],
        ['Тестовый товар А', 2, 24],
        ['Итого:', 2, 24],
    ])
    mapping, _ = _mapping(path)
    positions, warnings = _parse(path)
    _ok(positions)
    assert mapping.get('quantity') in {'Кол-во', 'Количество'}
    assert positions[0]['quantity'] in (2, 24)
    assert any('несколько колонок количества' in w.lower() for w in warnings)


@pytest.mark.parametrize('raw_qty, expected_qty', [
    pytest.param('3 шт', 3, id='шт'),
    pytest.param('2 кор', 0, id='кор'),
    pytest.param('2 коробки', 0, id='коробки'),
    pytest.param('2 пач', 0, id='пач'),
])
def test_units_in_quantity_cell(tmp_path, raw_qty, expected_qty):
    path = _write_xlsx(tmp_path, 'units_in_quantity.xlsx', [
        ['Наименование', 'Количество'],
        ['Тестовый товар А', raw_qty],
        ['Итого:', ''],
    ])
    positions, _ = _parse(path)
    _ok(positions)
    assert positions[0]['quantity'] == expected_qty
    if expected_qty == 0:
        assert positions[0]['qty_note']


def test_two_row_header_continuation_is_not_a_position(tmp_path):
    path = _write_xlsx(tmp_path, 'two_row_header.xlsx', [
        ['', 'Наименование', 'Количество'],
        ['№', 'товара', 'шт'],
        [1, 'Тестовый товар А', 2],
        ['', 'Итого:', 2],
    ])
    positions, warnings = _parse(path)
    _ok(positions)

    bogus = [p for p in positions if p['raw_name'] in ('товара', 'Наименование')]
    assert not bogus or any(
        'шапк' in w.lower() or 'продолж' in w.lower() for w in warnings
    ), 'строка-продолжение шапки стала позицией без предупреждения'


def test_merged_two_row_header_keeps_names(tmp_path):
    path = _write_xlsx(
        tmp_path,
        'merged_header.xlsx',
        [
            ['Наименование', None, 'Количество'],
            [None, 'Товар', 'Штук'],
            [None, 'Тестовый товар А', 2],
            [None, 'Итого:', 2],
        ],
        merges=[(1, 1, 1, 2)],
    )
    positions, _ = _parse(path)
    _ok(positions)
    assert len(positions) == 1
    assert positions[0]['raw_name'] == 'Тестовый товар А'
    assert positions[0]['quantity'] == 2


def test_title_row_above_header_is_not_header(tmp_path):
    path = _write_xlsx(tmp_path, 'title_row.xlsx', [
        ['Заказ товаров, количество позиций', '', ''],
        ['Наименование', 'Штрих-код', 'Количество'],
        ['Тестовый товар А', FAKE_EAN, 2],
        ['Итого:', '', 2],
    ])
    mapping, _ = _mapping(path)
    assert mapping.get('quantity') == 'Количество'

    positions, _ = _parse(path)
    _ok(positions)
    assert len(positions) == 1
    assert positions[0]['raw_name'] == 'Тестовый товар А'


def test_empty_rows_before_header(tmp_path):
    path = _write_xlsx(tmp_path, 'empty_rows_before_header.xlsx', [
        ['', '', ''],
        [None, None, None],
        ['Наименование', 'Штрих-код', 'Количество'],
        ['Тестовый товар А', FAKE_EAN, 2],
        ['Итого:', '', 2],
    ])
    mapping, _ = _mapping(path)
    assert mapping.get('quantity') == 'Количество'

    positions, _ = _parse(path)
    _ok(positions)
    assert len(positions) == 1
    assert positions[0]['parse_row'] == 4


def test_nonstandard_column_order(tmp_path):
    path = _write_xlsx(tmp_path, 'nonstandard_order.xlsx', [
        ['Количество', 'Цена', 'Штрих-код', 'Наименование'],
        [2, 100, FAKE_EAN, 'Тестовый товар А'],
        [2, '', '', 'Итого:'],
    ])
    mapping, _ = _mapping(path)
    assert mapping.get('quantity') == 'Количество'

    positions, _ = _parse(path)
    _ok(positions)
    assert positions[0]['raw_name'] == 'Тестовый товар А'
    assert positions[0]['quantity'] == 2


# --- реальный обезличенный образец (read-only) ---

def test_sample_order_smoke(sample_order_path):
    positions, _ = _parse(sample_order_path)
    _ok(positions)
    assert len(positions) == 25
    assert all(isinstance(p['quantity'], int) for p in positions)


def test_sample_order_second_total_is_not_product(sample_order_path):
    positions, warnings = _parse(sample_order_path)
    _ok(positions)
    assert not any('НЕ загружены' in w for w in warnings)

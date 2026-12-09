"""Создание заявки: единый вход для всех форматов и атомарная запись.

`create_order` создаёт заявку одной транзакцией: номер из `order_counters`,
строка `orders` и позиции `order_items`. При сбое откатывается всё, номер
не расходуется. SQL — только в `app.data`; разбор файла и идентификация —
в `app.core`.

`build_items_from_ai` превращает строки AI-адаптера в формат ядра, а
`archive_upload` копирует исходный файл в архив заявок.
"""
import shutil
from dataclasses import dataclass
from pathlib import Path

from flask import current_app, has_app_context

from app import paths
from app.clock import now
from app.core.identifier import identify_product
from app.core.parser_core import NO_NAME, parse_quantity
from app.data import counters
from app.data import order_items as order_items_data
from app.data import orders as orders_data
from app.data import products as products_data
from app.data.db import get_engine, transaction

# Методы, при которых товар известен и ШК/название взяты из каталога.
# Fuzzy- и AI-кандидат товаром не являются (SPEC §2 п.3) и сюда не входят.
_RESOLVED_METHODS = frozenset({'barcode', 'name_exact', 'manual'})

# Единицы, которые считаются штуками и не мешают разбору количества.
_PIECE_UNITS = frozenset({'шт', 'штук', 'штука', 'штуки'})


@dataclass(frozen=True)
class OrderCreated:
    """Результат создания заявки: id и номер."""

    order_id: int
    number: str


def _upload_dir():
    """Каталог временных загрузок: конфиг приложения или путь по умолчанию."""
    if has_app_context():
        value = current_app.config.get('UPLOAD_DIR')
        if value:
            return Path(value)
    return paths.UPLOAD_DIR


def _archive_dir():
    """Каталог архива: рядом с временными загрузками или путь по умолчанию."""
    if has_app_context():
        value = current_app.config.get('UPLOAD_DIR')
        if value:
            return Path(value).parent / 'archive'
    return paths.ARCHIVE_DIR


def _build_item(conn, parsed, fallback_line_no):
    """Преобразовать позицию ядра в строку `order_items` (SPEC §2 п.3).

    Снимок названия — `final_name`, снимок ШК — сопоставленный `barcode`
    только для методов `barcode`/`name_exact`/`manual`; иначе `None`,
    исходный ШК остаётся в `raw_barcode`. Кандидат хранится отдельно и
    ничего не подменяет.
    """
    match_method = parsed.get('match_method') or 'unknown'
    barcode = parsed.get('barcode')

    line_no = parsed.get('parse_row')
    if line_no is None:
        line_no = fallback_line_no

    product_id = None
    barcode_snapshot = None
    if match_method in _RESOLVED_METHODS and barcode:
        barcode_snapshot = barcode
        product = products_data.get_by_barcode(conn, barcode)
        if product is not None:
            product_id = product.id

    return {
        'line_no': line_no,
        'raw_barcode': parsed.get('raw_barcode'),
        'raw_name': parsed.get('raw_name'),
        'raw_qty': parsed.get('raw_quantity'),
        'raw_unit': parsed.get('raw_unit'),
        'product_id': product_id,
        'product_name_snapshot': parsed.get('final_name'),
        'barcode_snapshot': barcode_snapshot,
        'ordered_qty': parsed.get('quantity') or 0,
        'qty_note': parsed.get('qty_note'),
        'match_method': match_method,
        'candidate_barcode': parsed.get('candidate_barcode'),
        'candidate_name': parsed.get('candidate_name'),
        'is_removed': 0,
    }


def create_order(client_name, parsed_rows, *, source_type='table',
                 source_file=None, raw_text=None, shipment_date=None,
                 address=None, note=None, engine=None):
    """Создать заявку одной транзакцией (SPEC §3).

    Номер `ггммдд-NNNN` выдаётся в той же транзакции; при сбое
    откатывается всё, номер не расходуется. Пустой `parsed_rows` допустим.
    Возвращает `OrderCreated`.
    """
    parsed_rows = list(parsed_rows or [])
    engine = engine or get_engine()
    created_at = now()

    with transaction(engine) as conn:
        number = counters.next_order_number(conn, created_at)
        order_id = orders_data.insert_order(
            conn,
            number=number,
            client_name=client_name,
            shipment_date=shipment_date,
            address=address,
            note=note,
            source_type=source_type,
            source_file=source_file,
            raw_text=raw_text,
            created_at=created_at,
        )
        items = [
            _build_item(conn, parsed, index + 1)
            for index, parsed in enumerate(parsed_rows)
        ]
        order_items_data.insert_items(conn, order_id, items)

    return OrderCreated(order_id, number)


def set_source_file(order_id, source_file, *, engine=None):
    """Привязать архивный файл к уже созданной заявке."""
    engine = engine or get_engine()
    with transaction(engine) as conn:
        return orders_data.update_order(
            conn, order_id, source_file=source_file)


def build_items_from_ai(conn, ai_rows, products, matches):
    """Превратить строки AI-адаптера в позиции формата ядра.

    `products` — `{barcode: {'name', 'aliases'}}`, `matches` —
    `{normalized_name: barcode}`. Решение по ШК/точному названию принимает
    `identify_product`; если решения нет, а `suggested_barcode` есть в
    каталоге, он сохраняется кандидатом с методом `ai_hint`.
    """
    products = products or {}
    matches = matches or {}
    result = []

    for index, row in enumerate(ai_rows or [], start=1):
        raw_name = (row.get('raw_name') or '').strip()
        raw_barcode = row.get('raw_barcode')
        raw_qty = row.get('raw_qty')
        raw_unit = (row.get('raw_unit') or '').strip() or None

        identification = identify_product(
            raw_name, raw_barcode, products, matches)
        method = identification['match_method']
        candidate_barcode = identification['candidate_barcode']
        candidate_name = identification['candidate_name']

        if method not in _RESOLVED_METHODS:
            suggested = row.get('suggested_barcode')
            if suggested and suggested in products:
                method = 'ai_hint'
                candidate_barcode = suggested
                candidate_name = products[suggested]['name']

        # Упаковочные единицы («кор», «уп») ядро не пересчитывает: оно
        # поставит 0 и пометку. Штуки не добавляем, чтобы не мешать разбору.
        qty_text = raw_qty
        if raw_unit and raw_unit.lower() not in _PIECE_UNITS:
            qty_text = f'{raw_qty} {raw_unit}' if raw_qty else raw_unit
        quantity, qty_note = parse_quantity(qty_text)

        display_name = raw_name or NO_NAME
        final_name = identification['product_name'] or display_name
        if not raw_name:
            final_name = NO_NAME

        result.append({
            'parse_row': index,
            'raw_name': display_name,
            'raw_quantity': raw_qty,
            'raw_unit': raw_unit,
            'quantity': quantity,
            'qty_note': qty_note,
            'barcode': identification['barcode'],
            'final_name': final_name,
            'match_method': method,
            'candidate_barcode': candidate_barcode,
            'candidate_name': candidate_name,
            'confidence': identification['confidence'],
            'raw_barcode': identification['raw_barcode'],
        })

    return result


def archive_upload(upload_id, number, extension, *, upload_dir=None,
                   archive_dir=None):
    """Скопировать загруженный файл в архив заявок.

    Источник — `<upload_id><extension>` во временном каталоге, приёмник —
    `<number><extension>` в архиве. Возвращает относительный путь для
    `orders.source_file` (например, `uploads/archive/261209-0001.xlsx`).
    """
    upload_dir = Path(upload_dir) if upload_dir is not None else _upload_dir()
    archive_dir = (
        Path(archive_dir) if archive_dir is not None else _archive_dir()
    )
    archive_dir.mkdir(parents=True, exist_ok=True)

    source = upload_dir / f'{upload_id}{extension}'
    target = archive_dir / f'{number}{extension}'
    shutil.copy2(source, target)
    return f'uploads/archive/{number}{extension}'

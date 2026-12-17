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
from difflib import SequenceMatcher
from pathlib import Path

from flask import current_app, has_app_context

from app import paths
from app.clock import now
from app.core.identifier import (
    NEAR_TOKEN_RATIO,
    extract_volumes,
    get_significant_words,
    identify_product,
    normalize_barcode,
)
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
        'ai_check': parsed.get('ai_check'),
        'ai_confirmed': parsed.get('ai_confirmed', 0),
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


def _volumes_compatible(volumes1, volumes2):
    """True, если объёмы не противоречат: нет общей единицы с разным значением."""
    if not volumes1 or not volumes2:
        return True
    common_units = {u for _, u in volumes1} & {u for _, u in volumes2}
    if not common_units:
        return True
    return any(
        v1 == v2
        for v1, u1 in volumes1
        for v2, u2 in volumes2
        if u1 == u2
    )


def _names_match(raw_name, product_name):
    """Совпадает ли название из ИИ с названием товара каталога.

    Строгий критерий: каждое значимое слово каталожного названия должно
    найтись в названии ИИ точно или близко (`NEAR_TOKEN_RATIO`), каждое
    слово-кандидат используется не более одного раза. Лишние слова в
    названии ИИ сами по себе не мешают.
    """
    if not raw_name or not product_name:
        return False
    if not _volumes_compatible(
        extract_volumes(raw_name), extract_volumes(product_name),
    ):
        return False

    catalog_words = get_significant_words(product_name)
    ai_words = get_significant_words(raw_name)
    if not catalog_words or not ai_words:
        return False

    exact = catalog_words & ai_words
    used = set(exact)
    remaining = catalog_words - exact
    for token in remaining:
        best_other = None
        best_ratio = 0.0
        for other in ai_words - used:
            ratio = SequenceMatcher(None, token, other).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_other = other
        if best_other is None or best_ratio < NEAR_TOKEN_RATIO:
            return False
        used.add(best_other)
    return True


def _find_name_candidate(raw_name, products, matches, suggested_barcode=None):
    """Найти товар каталога по названию для строки ИИ.

    Возвращает `(barcode, name)` кандидата или `(None, None)`. Решение
    принимает детерминированный `identify_product`, модель лишь может
    предложить `suggested_barcode`, который тоже проверяется по названию.
    """
    if not raw_name:
        return None, None

    identification = identify_product(raw_name, None, products, matches)
    if (
        identification['match_method'] == 'name_exact'
        and identification['barcode'] in products
    ):
        barcode = identification['barcode']
        return barcode, products[barcode]['name']
    if (
        identification['match_method'] == 'fuzzy_hint'
        and identification['candidate_barcode'] in products
    ):
        barcode = identification['candidate_barcode']
        return barcode, products[barcode]['name']

    if suggested_barcode and suggested_barcode in products:
        product = products[suggested_barcode]
        if _names_match(raw_name, product['name']):
            return suggested_barcode, product['name']
    return None, None


def build_items_from_ai(*args, **kwargs):
    """Превратить строки AI-адаптера в позиции формата ядра.

    Поддерживает вызов `(ai_rows, products, matches)` и совместимый с
    прототипом `(conn, ai_rows, products, matches)`; `conn` не нужен,
    потому что сопоставление идёт по переданному словарю каталога.

    Штрих-код модели никогда не записывается в позицию напрямую:
    решение по ШК/названию принимает `identify_product`. Пометка
    `ai_check` вычисляется кодом.
    """
    if len(args) == 4:
        _conn, ai_rows, products, matches = args
    elif len(args) == 3:
        ai_rows, products, matches = args
    elif len(args) == 2:
        ai_rows, products = args
        matches = kwargs.get('matches')
    elif len(args) == 1:
        ai_rows = args[0]
        products = kwargs.get('products')
        matches = kwargs.get('matches')
    else:
        ai_rows = kwargs.get('ai_rows')
        products = kwargs.get('products')
        matches = kwargs.get('matches')

    products = products or {}
    matches = matches or {}
    result = []

    for index, row in enumerate(ai_rows or [], start=1):
        if not isinstance(row, dict):
            row = {}
        raw_name = (row.get('raw_name') or '').strip()
        raw_barcode = row.get('raw_barcode')
        raw_qty = row.get('raw_qty')
        raw_unit = (row.get('raw_unit') or '').strip() or None
        suggested = row.get('suggested_barcode')
        if suggested is not None:
            suggested = normalize_barcode(suggested) or suggested

        identification = identify_product(
            raw_name, raw_barcode, products, matches,
        )
        normalized_bc = normalize_barcode(raw_barcode)
        barcode_in_catalog = bool(
            normalized_bc and normalized_bc in products
        )

        method = identification['match_method']
        candidate_barcode = identification['candidate_barcode']
        candidate_name = identification['candidate_name']

        if barcode_in_catalog:
            product = products[normalized_bc]
            method = 'barcode'
            ai_check = (
                'match' if _names_match(raw_name, product['name'])
                else 'mismatch'
            )
            candidate_barcode = None
            candidate_name = None
            final_name = product['name']
            barcode = normalized_bc
        else:
            cand_bc, cand_name = _find_name_candidate(
                raw_name, products, matches, suggested,
            )
            if cand_bc:
                ai_check = 'name_candidate'
                method = 'ai_hint'
                candidate_barcode = cand_bc
                candidate_name = cand_name
            else:
                ai_check = 'none'
                if normalized_bc:
                    method = 'barcode_unknown'
                elif method in ('name_exact', 'fuzzy_hint', 'barcode'):
                    method = 'unknown'
                else:
                    method = method or 'unknown'
                candidate_barcode = None
                candidate_name = None
            final_name = raw_name or NO_NAME
            barcode = None

        # Упаковочные единицы («кор», «уп») ядро не пересчитывает: оно
        # поставит 0 и пометку. Штуки не добавляем, чтобы не мешать разбору.
        qty_text = raw_qty
        if raw_unit and raw_unit.lower() not in _PIECE_UNITS:
            qty_text = f'{raw_qty} {raw_unit}' if raw_qty else raw_unit
        quantity, qty_note = parse_quantity(qty_text)

        result.append({
            'parse_row': index,
            'raw_name': raw_name or NO_NAME,
            'raw_quantity': raw_qty,
            'raw_unit': raw_unit,
            'quantity': quantity,
            'qty_note': qty_note,
            'barcode': barcode,
            'final_name': final_name,
            'match_method': method,
            'candidate_barcode': candidate_barcode,
            'candidate_name': candidate_name,
            'confidence': identification['confidence'],
            'raw_barcode': identification['raw_barcode'],
            'ai_check': ai_check,
            'ai_confirmed': 0,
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

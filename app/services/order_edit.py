"""Правка заявки на экране доводки (SPEC §2 п.5–6).

Сервис не содержит SQL: чтение и запись — через `app.data/`. Каждое
изменяющее действие идёт в одной транзакции `BEGIN IMMEDIATE`: заявка
перечитывается, затем запись. Ролей, статусов, остатков и резервов в
lite нет, поэтому проверок прав здесь тоже нет.

`_state` собирает состояние для страницы и JSON-ответов: шапку, позиции
с флагами проблем, счётчики, блокеры и предупреждения домена.
"""
from app.clock import now
from app.data import name_matches as name_matches_data
from app.data import order_items as order_items_data
from app.data import orders as orders_data
from app.data import products as products_data
from app.data.db import get_engine, transaction
from app.domain import validation
from app.domain.text import normalize_name


class OrderEditError(Exception):
    """Базовая ошибка правки заявки."""


class OrderNotFound(OrderEditError):
    """Заявка не найдена."""


class ItemNotFound(OrderEditError):
    """Позиция не найдена в этой заявке."""


class InvalidQuantity(OrderEditError):
    """Количество не целое или отрицательное."""


class ProductNotFound(OrderEditError):
    """Товар не найден в каталоге."""


# Методы, при которых товар определён и строка не считается проблемной.
_TRUSTED_METHODS = frozenset({'barcode', 'name_exact', 'manual'})

MATCH_LABELS = {
    'barcode': 'по ШК',
    'name_exact': 'по названию (точно)',
    'barcode_unknown': 'ШК не найден',
    'fuzzy_hint': 'подсказка',
    'ai_hint': 'подсказка AI',
    'unknown': 'не распознано',
    'manual': 'выбрано вручную',
}

AI_CHECK_LABELS = {
    'match': 'Распознано ИИ: ШК и название совпадают',
    'mismatch': 'Распознано ИИ: ШК и название расходятся',
    'name_candidate': 'Распознано ИИ: кандидат по названию',
    'none': 'Не распознано',
}


def _clean(value):
    """Строка без пробелов по краям; пустая -> None."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _load_order(conn, order_id):
    order = orders_data.get_order(conn, order_id)
    if order is None:
        raise OrderNotFound(f'Заявка {order_id} не найдена')
    return order


def _load_item(conn, order_id, item_id):
    item = order_items_data.get_item(conn, item_id)
    if item is None or item.order_id != order_id:
        raise ItemNotFound(f'Позиция {item_id} не найдена в заявке {order_id}')
    return item


def _decorate(items, is_ai_order=False):
    """Флаги проблем по активным позициям (SPEC §2 п.5).

    Удалённые позиции в проверках не участвуют. Дубликаты считаются по
    `barcode_snapshot`; fuzzy- и AI-кандидат товаром не являются. Для
    заявок из ИИ-источника неподтверждённая активная строка — проблема.
    """
    active = [item for item in items if not item.is_removed]
    barcode_counts = {}
    for item in active:
        barcode = item.barcode_snapshot
        if barcode:
            barcode_counts[barcode] = barcode_counts.get(barcode, 0) + 1

    decorated = []
    for item in items:
        flags = {
            'is_problem': False,
            'is_duplicate': False,
            'is_zero_qty': False,
            'is_qty_note': False,
            'is_unrecognized': False,
            'is_barcode_unknown': False,
            'is_suspicious': False,
            'is_ai': bool(is_ai_order),
            'is_ai_unconfirmed': False,
        }
        if not item.is_removed:
            quantity = item.ordered_qty or 0
            note = item.qty_note or ''
            if quantity == 0:
                flags['is_problem'] = True
                flags['is_zero_qty'] = True
            if note:
                flags['is_problem'] = True
                flags['is_qty_note'] = True
                if 'подозрительно' in note:
                    flags['is_suspicious'] = True
            if item.match_method not in _TRUSTED_METHODS:
                flags['is_problem'] = True
                flags['is_unrecognized'] = True
            if item.match_method == 'barcode_unknown':
                flags['is_barcode_unknown'] = True
            if is_ai_order and not item.ai_confirmed:
                flags['is_problem'] = True
                flags['is_ai_unconfirmed'] = True
            barcode = item.barcode_snapshot
            if barcode and barcode_counts.get(barcode, 0) > 1:
                flags['is_problem'] = True
                flags['is_duplicate'] = True
        decorated.append((item, flags))
    return decorated


def _item_state(item, flags):
    """Поля позиции для страницы и JSON."""
    ai_check = item.ai_check or ''
    ai_check_label = AI_CHECK_LABELS.get(
        ai_check, 'Не распознано' if flags.get('is_ai') else '',
    )
    return {
        'id': item.id,
        'line_no': item.line_no,
        'raw_name': item.raw_name or '',
        'raw_qty': item.raw_qty or '',
        'raw_barcode': item.raw_barcode or '',
        'product_id': item.product_id,
        'product_name': item.product_name_snapshot or '',
        'barcode': item.barcode_snapshot or '',
        'ordered_qty': item.ordered_qty or 0,
        'match_method': item.match_method or 'unknown',
        'match_label': MATCH_LABELS.get(
            item.match_method, item.match_method or '',
        ),
        'candidate_barcode': item.candidate_barcode or '',
        'candidate_name': item.candidate_name or '',
        'qty_note': item.qty_note or '',
        'ai_check': ai_check,
        'ai_check_label': ai_check_label,
        'ai_confirmed': bool(item.ai_confirmed),
        'is_removed': bool(item.is_removed),
        **flags,
    }


def _state(conn, order, items):
    """Состояние заявки для страницы и JSON-ответов."""
    is_ai_order = (order.source_type or 'table') != 'table'
    decorated = _decorate(items, is_ai_order=is_ai_order)
    item_states = [_item_state(item, flags) for item, flags in decorated]
    active = [state for state in item_states if not state['is_removed']]

    problems = {
        'unrecognized': sum(1 for s in active if s['is_unrecognized']),
        'barcode_unknown': sum(1 for s in active if s['is_barcode_unknown']),
        'duplicates': sum(1 for s in active if s['is_duplicate']),
        'suspicious': sum(1 for s in active if s['is_suspicious']),
        'zeros': sum(1 for s in active if s['is_zero_qty']),
        'qty_notes': sum(1 for s in active if s['is_qty_note']),
        'ai_unconfirmed': sum(1 for s in active if s['is_ai_unconfirmed']),
    }
    problems['total'] = sum(1 for s in active if s['is_problem'])

    order_state = {
        'id': order.id,
        'number': order.number,
        'client_name': order.client_name or '',
        'address': order.address or '',
        'shipment_date': order.shipment_date or '',
        'note': order.note or '',
        'source_type': order.source_type or 'table',
        'source_file': order.source_file or '',
    }
    if order.source_type == 'ai_text':
        order_state['raw_text'] = order.raw_text or ''

    return {
        'order': order_state,
        'items': item_states,
        'problems': problems,
        'totals': {
            'positions': sum(1 for s in active if s['ordered_qty'] > 0),
            'units': sum(s['ordered_qty'] for s in active),
        },
        'blockers': validation.blockers(order, items),
        'warnings': validation.warnings(order, items),
    }


def get_draft(order_id, engine=None):
    """Состояние заявки для страницы доводки."""
    engine = engine or get_engine()
    with engine.connect() as conn:
        order = _load_order(conn, order_id)
        items = order_items_data.list_items(conn, order_id)
        return _state(conn, order, items)


def set_item_quantity(order_id, item_id, quantity, engine=None):
    """Изменить заказанное количество. Ручная правка очищает `qty_note`."""
    try:
        quantity = int(quantity)
    except (TypeError, ValueError):
        raise InvalidQuantity('Количество должно быть целым числом')
    if quantity < 0:
        raise InvalidQuantity('Количество не может быть отрицательным')

    engine = engine or get_engine()
    with transaction(engine) as conn:
        order = _load_order(conn, order_id)
        _load_item(conn, order_id, item_id)
        order_items_data.update_item(
            conn, item_id, ordered_qty=quantity, qty_note=None,
        )
        items = order_items_data.list_items(conn, order_id)
        return _state(conn, order, items)


def _remember_match(conn, item, product):
    """Сохранить соответствие `normalize_name(raw_name) -> product_id`.

    Если по названию уже есть соответствие к другому товару, оно не
    перезаписывается: возвращается пометка о конфликте.
    """
    raw_name = (item.raw_name or '').strip()
    normalized = normalize_name(raw_name)
    if not normalized:
        return {
            'status': 'skipped',
            'message': 'Нет исходного названия для запоминания',
        }

    existing = name_matches_data.get_match(conn, normalized)
    if existing is None:
        name_matches_data.insert_match(
            conn,
            raw_name=raw_name,
            normalized_name=normalized,
            product_id=product.id,
            created_at=now(),
        )
        return {'status': 'saved', 'message': 'Соответствие сохранено'}
    if existing.product_id == product.id:
        return {'status': 'exists', 'message': 'Соответствие уже сохранено'}
    return {
        'status': 'conflict',
        'message': 'Название уже привязано к другому товару',
    }


def set_item_product(order_id, item_id, product_id, remember=False,
                     engine=None):
    """Выбрать товар вручную: `product_id`, снимки, метод `manual`.

    `qty_note` не трогается. При `remember=True` и непустом `raw_name`
    записывается соответствие названия; конфликт не перезаписывается.
    """
    try:
        product_id = int(product_id)
    except (TypeError, ValueError):
        raise ProductNotFound('Товар не выбран')

    engine = engine or get_engine()
    with transaction(engine) as conn:
        order = _load_order(conn, order_id)
        item = _load_item(conn, order_id, item_id)
        product = products_data.get_by_id(conn, product_id)
        if product is None:
            raise ProductNotFound(f'Товар {product_id} не найден')

        order_items_data.update_item(
            conn, item_id,
            product_id=product.id,
            product_name_snapshot=product.name,
            barcode_snapshot=product.barcode,
            match_method='manual',
            ai_confirmed=1,
        )

        remember_result = None
        if remember:
            remember_result = _remember_match(conn, item, product)

        items = order_items_data.list_items(conn, order_id)
        state = _state(conn, order, items)
        if remember_result is not None:
            state['remember'] = remember_result
        return state


def confirm_candidate(order_id, item_id, engine=None):
    """Принять кандидата: найти товар по `candidate_barcode` и назначить.

    Снимки и метод `manual` записываются как при ручном выборе, поля
    `candidate_*` очищаются.
    """
    engine = engine or get_engine()
    with transaction(engine) as conn:
        order = _load_order(conn, order_id)
        item = _load_item(conn, order_id, item_id)
        barcode = (item.candidate_barcode or '').strip()
        if not barcode:
            raise ProductNotFound('У позиции нет кандидата')
        product = products_data.get_by_barcode(conn, barcode)
        if product is None:
            raise ProductNotFound(f'Товар с ШК {barcode} не найден')

        order_items_data.update_item(
            conn, item_id,
            product_id=product.id,
            product_name_snapshot=product.name,
            barcode_snapshot=product.barcode,
            match_method='manual',
            candidate_barcode=None,
            candidate_name=None,
            ai_confirmed=1,
        )
        items = order_items_data.list_items(conn, order_id)
        return _state(conn, order, items)


def confirm_item(order_id, item_id, engine=None):
    """Подтвердить строку ИИ: `ai_confirmed=1`."""
    engine = engine or get_engine()
    with transaction(engine) as conn:
        order = _load_order(conn, order_id)
        item = _load_item(conn, order_id, item_id)
        if not item.ai_confirmed:
            order_items_data.update_item_ai_confirmed(conn, item_id, 1)
        items = order_items_data.list_items(conn, order_id)
        return _state(conn, order, items)


def confirm_all_matched(order_id, engine=None):
    """Подтвердить все активные строки ИИ с `ai_check='match'`.

    Строки с `mismatch`, `name_candidate` и `none` не подтверждаются:
    они требуют ручной проверки.
    """
    engine = engine or get_engine()
    with transaction(engine) as conn:
        order = _load_order(conn, order_id)
        order_items_data.confirm_ai_matched(conn, order_id)
        items = order_items_data.list_items(conn, order_id)
        return _state(conn, order, items)


def set_item_removed(order_id, item_id, removed, engine=None):
    """Мягко удалить (`is_removed=1`) или вернуть (`0`) позицию."""
    engine = engine or get_engine()
    with transaction(engine) as conn:
        order = _load_order(conn, order_id)
        _load_item(conn, order_id, item_id)
        order_items_data.update_item(
            conn, item_id, is_removed=1 if removed else 0,
        )
        items = order_items_data.list_items(conn, order_id)
        return _state(conn, order, items)


def update_header(order_id, *, client_name, address, shipment_date, note,
                  engine=None):
    """Обновить шапку заявки: клиент, адрес, дата отгрузки, примечание."""
    engine = engine or get_engine()
    with transaction(engine) as conn:
        _load_order(conn, order_id)
        orders_data.update_order(
            conn, order_id,
            client_name=_clean(client_name),
            address=_clean(address),
            shipment_date=_clean(shipment_date),
            note=_clean(note),
            updated_at=now(),
        )
        order = _load_order(conn, order_id)
        items = order_items_data.list_items(conn, order_id)
        return _state(conn, order, items)


def search_products(query, limit=20, engine=None):
    """Поиск товаров по ШК/названию для ручного выбора.

    Сравнение в Python: SQLite `LIKE` не понижает регистр кириллицы.
    Возвращает список `{'id', 'barcode', 'name'}`.
    """
    engine = engine or get_engine()
    with engine.connect() as conn:
        rows = products_data.list_all(conn)

    text = (query or '').strip().casefold()
    result = []
    for row in rows:
        if not row.is_active:
            continue
        if text and (
            text not in (row.name or '').casefold()
            and text not in (row.barcode or '').casefold()
        ):
            continue
        result.append({
            'id': row.id,
            'barcode': row.barcode or '',
            'name': row.name or '',
        })
        if len(result) >= limit:
            break
    return result

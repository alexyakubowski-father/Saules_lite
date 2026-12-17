# wms/domain/validation.py
"""Проверки отправки черновика заявки (T3.5, SPEC §9 п.4–6, §11).

Модуль чистый: без SQL, БД и побочных эффектов. Принимает заявку и
позиции как словари или объекты с атрибутами (например, строки
SQLAlchemy Row). Удалённые позиции (`is_removed`) в проверках не
участвуют. Автосуммирования нет: дубликаты по ШК всегда блокируют
отправку, количества не складываются.

`blockers` возвращает то, что мешает переводу `draft → sent`.
`warnings` возвращает только доменные предупреждения; предупреждения
парсера остаются в слое данных и сюда не подмешиваются.
"""
from collections.abc import Mapping

NO_NAME = '(без названия)'
TRUSTED_METHODS = frozenset({'barcode', 'name_exact', 'manual'})
MAX_QTY = 10000


def _get(obj, key, default=None):
    """Поле из словаря, SQLAlchemy Row (`_mapping`) или объекта."""
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    mapping = getattr(obj, '_mapping', None)
    if isinstance(mapping, Mapping):
        return mapping.get(key, default)
    return getattr(obj, key, default)


def _text(value):
    return '' if value is None else str(value).strip()


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _is_removed(item):
    return bool(_int(_get(item, 'is_removed', 0)))


def _line_no(item, fallback):
    value = _get(item, 'line_no', None)
    return fallback if value is None else value


def _item_id(item):
    return _get(item, 'id', None)


def _issue(code, text, *, item_ids=(), line_nos=(), barcode=None):
    return {
        'code': code,
        'text': text,
        'item_ids': list(item_ids),
        'line_nos': list(line_nos),
        'barcode': barcode,
    }


def _ids(item):
    item_id = _item_id(item)
    return [] if item_id is None else [item_id]


def _active(items):
    return [item for item in (items or ()) if not _is_removed(item)]


def _is_ai_order(order):
    """True, если заявка создана из ИИ-источника."""
    return _text(_get(order, 'source_type', 'table')) not in ('', 'table')


def blockers(order, items):
    """Список блокеров отправки: `{'code', 'text', ...}`.

    Порядок детерминированный: шапка, пустая заявка, затем позиции по
    порядку следования. Для одной позиции `no_name` важнее
    `unrecognized`; нулевое количество без пометки даёт `zero_qty`, с
    пометкой — `qty_note`.
    """
    active = _active(items)
    result = []

    if not _text(_get(order, 'shipment_date')):
        result.append(_issue('no_shipment_date', 'Не указана дата отгрузки'))
    if not _text(_get(order, 'address')):
        result.append(_issue('no_address', 'Не указан адрес доставки'))
    if not active:
        result.append(_issue('empty_order', 'В заявке нет активных позиций'))
        return result

    for index, item in enumerate(active, start=1):
        line_no = _line_no(item, index)
        item_ids = _ids(item)
        snapshot = _text(_get(item, 'product_name_snapshot'))
        raw_name = _text(_get(item, 'raw_name'))
        method = _text(_get(item, 'match_method')) or 'unknown'
        quantity = _int(_get(item, 'ordered_qty', 0))
        note = _text(_get(item, 'qty_note'))

        nameless = snapshot == NO_NAME or (not snapshot and raw_name == NO_NAME)
        if nameless:
            result.append(_issue(
                'no_name',
                f'Строка {line_no}: не указано название товара',
                item_ids=item_ids, line_nos=[line_no],
            ))
        elif method not in TRUSTED_METHODS:
            result.append(_issue(
                'unrecognized',
                f'Строка {line_no}: позиция не распознана '
                f'(метод: {method})',
                item_ids=item_ids, line_nos=[line_no],
            ))

        # Любая активная строка ИИ-источника требует подтверждения
        # человеком, даже при совпадении ШК и названия.
        if _is_ai_order(order) and not _int(_get(item, 'ai_confirmed', 0)):
            result.append(_issue(
                'ai_unconfirmed',
                f'Строка {line_no}: строка ИИ требует подтверждения',
                item_ids=item_ids, line_nos=[line_no],
            ))

        if quantity < 0:
            result.append(_issue(
                'invalid_qty',
                f'Строка {line_no}: отрицательное количество ({quantity})',
                item_ids=item_ids, line_nos=[line_no],
            ))
        elif quantity == 0 and not note:
            result.append(_issue(
                'zero_qty',
                f'Строка {line_no}: нулевое количество без пометки',
                item_ids=item_ids, line_nos=[line_no],
            ))

        if note:
            result.append(_issue(
                'qty_note',
                f'Строка {line_no}: количество требует подтверждения — '
                f'{note}',
                item_ids=item_ids, line_nos=[line_no],
            ))

    groups = {}
    for index, item in enumerate(active, start=1):
        barcode = _text(_get(item, 'barcode_snapshot'))
        if barcode:
            groups.setdefault(barcode, []).append((index, item))

    for barcode, group in groups.items():
        if len(group) < 2:
            continue
        line_nos = [_line_no(item, index) for index, item in group]
        item_ids = []
        for _, item in group:
            item_ids.extend(_ids(item))
        lines = ', '.join(str(value) for value in line_nos)
        result.append(_issue(
            'duplicate_barcode',
            f'ШК {barcode} встречается в строках {lines} — дубликат',
            item_ids=item_ids, line_nos=line_nos, barcode=barcode,
        ))

    return result


def warnings(order, items):
    """Доменные предупреждения, не мешающие отправке.

    `suspicious_qty` — ручная правка больше `MAX_QTY` без пометки
    (парсер в таком случае сам ставит пометку и количество 0).
    """
    result = []
    for index, item in enumerate(_active(items), start=1):
        quantity = _int(_get(item, 'ordered_qty', 0))
        note = _text(_get(item, 'qty_note'))
        if quantity > MAX_QTY and not note:
            line_no = _line_no(item, index)
            result.append(_issue(
                'suspicious_qty',
                f'Строка {line_no}: подозрительно большое количество '
                f'({quantity} > {MAX_QTY})',
                item_ids=_ids(item), line_nos=[line_no],
            ))
    return result

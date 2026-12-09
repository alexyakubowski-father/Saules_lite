"""Лист отбора для печати (SPEC §2 п.5, п.7).

Сервис не содержит SQL: чтение — через `app.data/`. Лист строится только
для заявки без блокеров: пока в активных строках есть подсветки, печать
запрещена. Порядок обхода — `locations.list_locations_ordered` (ручной
порядок зон, затем буква и число), внутри адреса — `line_no`, затем `id`.
Печатаются только не удалённые позиции с `ordered_qty > 0`.
"""
from app.data import locations as locations_data
from app.data import order_items as order_items_data
from app.data import orders as orders_data
from app.data import products as products_data
from app.data.db import get_engine
from app.domain import validation

DASH = '—'


class PickSheetError(Exception):
    """Базовая ошибка листа отбора."""


class PickSheetNotFound(PickSheetError):
    """Заявка не найдена."""


class PickSheetBlocked(PickSheetError):
    """В заявке есть блокеры печати."""

    def __init__(self, blockers):
        self.blockers = list(blockers)
        super().__init__('Печать листа отбора заблокирована')


def _order_state(order):
    """Шапка листа отбора."""
    return {
        'id': order.id,
        'number': order.number,
        'client_name': order.client_name or '',
        'address': order.address or '',
        'shipment_date': order.shipment_date or '',
        'note': order.note or '',
    }


def _item_row(item, location):
    """Строка листа отбора: адрес, ШК, название и количество."""
    return {
        'address': location.code if location is not None else DASH,
        'barcode': item.barcode_snapshot or item.raw_barcode or DASH,
        'name': item.product_name_snapshot or item.raw_name or DASH,
        'qty': item.ordered_qty or 0,
    }


def build_pick_sheet(order_id, engine=None):
    """Собрать данные листа отбора.

    Возвращает `{'order', 'groups', 'unassigned', 'total_qty'}`. Заявки
    нет — `PickSheetNotFound`; есть блокеры — `PickSheetBlocked`.
    """
    engine = engine or get_engine()

    with engine.connect() as conn:
        order = orders_data.get_order(conn, order_id)
        if order is None:
            raise PickSheetNotFound(f'Заявка {order_id} не найдена')

        items = order_items_data.list_items(conn, order_id)
        blockers = validation.blockers(order, items)
        if blockers:
            raise PickSheetBlocked(blockers)

        locations = locations_data.list_locations_ordered(conn)
        position = {row.id: index for index, row in enumerate(locations)}
        by_id = {row.id: row for row in locations}

        assigned = []
        unassigned = []
        for item in items:
            if item.is_removed or (item.ordered_qty or 0) <= 0:
                continue
            product = (
                products_data.get_by_id(conn, item.product_id)
                if item.product_id is not None
                else None
            )
            location = (
                by_id.get(product.location_id)
                if product is not None and product.location_id is not None
                else None
            )
            row = _item_row(item, location)
            if location is None:
                unassigned.append(row)
            else:
                assigned.append(
                    (position.get(location.id, 0), item.line_no, item.id,
                     row, location)
                )

    assigned.sort(key=lambda entry: (entry[0], entry[1], entry[2]))

    grouped = {}
    for _pos, _line, _id, row, location in assigned:
        label = location.zone or location.code[0]
        grouped.setdefault(label, []).append(row)

    total_qty = sum(row['qty'] for row in unassigned)
    total_qty += sum(row['qty'] for rows in grouped.values() for row in rows)

    return {
        'order': _order_state(order),
        'groups': [
            {'label': label, 'items': rows}
            for label, rows in grouped.items()
        ],
        'unassigned': unassigned,
        'total_qty': total_qty,
    }

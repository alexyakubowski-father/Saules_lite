"""Экспорт заявки в Excel (SPEC §2 п.5, п.7).

Сервис не содержит SQL: чтение — через `app.data/`. Экспорт разрешён
только для заявки без блокеров. Формат: лист «Заявка», шапка, пустая
строка, заголовки таблицы, активные позиции по порядку строк, пустая
строка и итоги. Печатаются только не удалённые позиции с
`ordered_qty > 0`.
"""
from io import BytesIO

from openpyxl import Workbook

from app.data import order_items as order_items_data
from app.data import orders as orders_data
from app.data.db import get_engine
from app.domain import validation

SHEET_NAME = 'Заявка'
TABLE_HEADERS = ('№', 'Штрих-код', 'Наименование', 'Количество')


class ExportError(Exception):
    """Базовая ошибка экспорта заявки."""


class ExportNotFound(ExportError):
    """Заявка не найдена."""


class ExportBlocked(ExportError):
    """В заявке есть блокеры экспорта."""

    def __init__(self, blockers):
        self.blockers = list(blockers)
        super().__init__('Экспорт заявки заблокирован')


def _text(value):
    """Значение шапки: пустое приводится к прочерку."""
    return value if value not in (None, '') else '—'


def _active_items(items):
    """Не удалённые позиции с `ordered_qty > 0`."""
    return [
        item for item in items
        if not item.is_removed and (item.ordered_qty or 0) > 0
    ]


def export_order(order_id, engine=None):
    """Собрать Excel заявки. Возвращает `(BytesIO, имя файла)`.

    Заявки нет — `ExportNotFound`; есть блокеры — `ExportBlocked`.
    """
    engine = engine or get_engine()

    with engine.connect() as conn:
        order = orders_data.get_order(conn, order_id)
        if order is None:
            raise ExportNotFound(f'Заявка {order_id} не найдена')

        items = order_items_data.list_items(conn, order_id)
        blockers = validation.blockers(order, items)
        if blockers:
            raise ExportBlocked(blockers)

    active_items = _active_items(items)

    workbook = Workbook()
    sheet = workbook.worksheets[0]
    sheet.title = SHEET_NAME

    sheet.append(['Номер заявки', order.number])
    sheet.append(['Клиент', _text(order.client_name)])
    sheet.append(['Дата отгрузки', _text(order.shipment_date)])
    sheet.append(['Адрес', _text(order.address)])
    sheet.append(['Примечание', _text(order.note)])
    sheet.append([])

    sheet.append(list(TABLE_HEADERS))
    for index, item in enumerate(active_items, 1):
        sheet.append([
            index,
            item.barcode_snapshot or item.raw_barcode or '',
            item.product_name_snapshot or item.raw_name or '',
            item.ordered_qty,
        ])
    sheet.append([])
    sheet.append(['', '', 'Итого позиций:', len(active_items)])
    sheet.append([
        '', '', 'Итого единиц:',
        sum(item.ordered_qty for item in active_items),
    ])

    output = BytesIO()
    workbook.save(output)
    output.seek(0)

    return output, f'Заявка_{order.number}.xlsx'

"""Назначение адресов, порядок зон и импорт/экспорт адресов в Excel.

Нормализация и проверка адреса — только через `app.domain.location`.
SQL — только в `app.data`; сервис открывает транзакции.
"""
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook, load_workbook

from app.core.identifier import normalize_barcode
from app.data import locations as locations_repo
from app.data import products as products_repo
from app.data.db import get_engine, transaction
from app.domain.location import InvalidLocation, normalize, validate

SHEET_NAME = 'Адреса'
EXPORT_HEADERS = [
    'Штрих-код', 'Наименование', 'Группа', 'Подгруппа', 'Адрес', 'Зона',
]


class LocationsError(Exception):
    """Ошибка выгрузки или загрузки адресов."""


@dataclass(frozen=True)
class ImportChange:
    """Одно изменение адреса из файла."""

    row_number: int
    barcode: str
    name: str
    old_code: str
    new_code: str


@dataclass(frozen=True)
class ImportRowError:
    """Ошибка в строке файла; строка не применяется."""

    row_number: int
    barcode: str
    message: str


@dataclass
class ImportPreview:
    """Результат разбора файла: изменения, ошибки и валидные строки."""

    changes: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    rows: list = field(default_factory=list)

    def counts(self):
        return {'changes': len(self.changes), 'errors': len(self.errors)}


def assign_location(product_id, code, *, engine=None):
    """Назначить или очистить адрес товара. Вернуть нормализованный код."""
    code = normalize(code)
    if code:
        validate(code)
    engine = engine or get_engine()
    with transaction(engine) as conn:
        location_id = (
            locations_repo.get_or_create_location(conn, code) if code else None
        )
        products_repo.set_location(conn, product_id, location_id)
    return code


def assign_bulk(product_ids, code, *, engine=None):
    """Групповое назначение адреса. Вернуть число изменённых товаров."""
    code = normalize(code)
    if code:
        validate(code)
    engine = engine or get_engine()
    with transaction(engine) as conn:
        location_id = (
            locations_repo.get_or_create_location(conn, code) if code else None
        )
        count = products_repo.set_location_bulk(conn, product_ids, location_id)
    return count


def save_zone_order(zone_orders, *, engine=None):
    """Сохранить порядок зон. `zone_orders` — пары (зона, порядок|None)."""
    engine = engine or get_engine()
    updated = 0
    with transaction(engine) as conn:
        for zone, sort_order in zone_orders:
            zone = (zone or '').strip()
            if not zone:
                continue
            updated += locations_repo.set_zone_order(conn, zone, sort_order)
    return updated


def export_locations(conn):
    """Собрать xlsx с каталогом и адресами. Вернуть bytes."""
    rows = products_repo.list_with_locations(conn)
    workbook = Workbook()
    sheet = workbook.active
    if sheet is None:
        raise LocationsError('В книге нет активного листа')
    sheet.title = SHEET_NAME
    sheet.append(EXPORT_HEADERS)
    for row in rows:
        sheet.append([
            row.barcode or '',
            row.name,
            row.group_name or '',
            row.subgroup_name or '',
            row.location_code or '',
            row.location_zone or '',
        ])
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _cell_text(value):
    """Текст ячейки без лишних пробелов; пустое — пустая строка."""
    if value is None:
        return ''
    return str(value).strip()


def _find_column(header, keyword):
    """Индекс колонки, в заголовке которой есть ключевое слово."""
    for index, name in enumerate(header):
        if keyword in str(name or '').strip().lower():
            return index
    return None


def _cell(row, index):
    """Значение ячейки по индексу или None, если колонки нет в строке."""
    if index is None or index >= len(row):
        return None
    return row[index]


def read_import(path, conn):
    """Прочитать xlsx и сравнить адреса с текущими. БД не меняется.

    Возвращает `ImportPreview`: изменения, ошибки по строкам и валидные
    строки для применения.
    """
    path = Path(path)
    if not path.is_file():
        raise LocationsError(f'Не найден файл: {path}')
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise LocationsError(
            'Не удалось прочитать xlsx: файл повреждён или не является Excel'
        ) from exc

    try:
        sheet = (
            workbook[SHEET_NAME]
            if SHEET_NAME in workbook.sheetnames
            else workbook.active
        )
        if sheet is None:
            raise LocationsError('В книге нет активного листа')
        rows_iter = sheet.iter_rows(values_only=True)
        try:
            header = next(rows_iter)
        except StopIteration:
            raise LocationsError('Файл пуст') from None

        barcode_col = _find_column(header, 'штрих')
        address_col = _find_column(header, 'адрес')
        if barcode_col is None or address_col is None:
            raise LocationsError(
                'Не найдены колонки «Штрих-код» и «Адрес». '
                f'Есть: {[str(h) for h in header if h is not None]}'
            )

        products_by_barcode = {
            row.barcode: row
            for row in products_repo.list_all(conn)
            if row.barcode
        }
        location_codes = {
            row.id: row.code for row in locations_repo.list_locations(conn)
        }

        preview = ImportPreview()
        for row_number, row in enumerate(rows_iter, start=2):
            barcode = normalize_barcode(_cell(row, barcode_col)) or ''
            raw_address = _cell(row, address_col)
            address_text = _cell_text(raw_address)
            if not barcode and not address_text:
                continue

            product = products_by_barcode.get(barcode)
            if product is None:
                preview.errors.append(ImportRowError(
                    row_number, barcode,
                    'Штрих-код не найден в каталоге',
                ))
                continue

            code = normalize(raw_address)
            if code:
                try:
                    validate(code)
                except InvalidLocation as exc:
                    preview.errors.append(ImportRowError(
                        row_number, barcode, str(exc)))
                    continue

            old_code = (
                location_codes.get(product.location_id, '')
                if product.location_id is not None else ''
            )
            if code == old_code:
                continue

            preview.changes.append(ImportChange(
                row_number=row_number,
                barcode=barcode,
                name=product.name,
                old_code=old_code,
                new_code=code,
            ))
            preview.rows.append({'barcode': barcode, 'code': code})
        return preview
    finally:
        workbook.close()


def apply_import(rows, *, engine=None):
    """Применить валидные строки одной транзакцией.

    `rows` — список словарей `{'barcode', 'code'}` из `ImportPreview.rows`.
    Пустой `code` очищает адрес. Возвращает `(назначено, очищено)`.
    """
    engine = engine or get_engine()
    assigned = cleared = 0
    with transaction(engine) as conn:
        for row in rows:
            product = products_repo.get_by_barcode(conn, row['barcode'])
            if product is None:
                continue
            code = row['code']
            location_id = (
                locations_repo.get_or_create_location(conn, code)
                if code else None
            )
            products_repo.set_location(conn, product.id, location_id)
            if location_id is None:
                cleared += 1
            else:
                assigned += 1
    return assigned, cleared

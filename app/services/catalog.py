"""Импорт каталога из xlsx: чтение, разбор колонок и upsert товаров.

Колонки определяются по заголовкам: ШК/Штрих-код/barcode,
Наименование/Название/name, Группа, Подгруппа, Фасовка, Адрес (опционален).
SQL — только в `app.data`; сервис открывает одну транзакцию.
"""
import re

from openpyxl import load_workbook

from app.core.identifier import normalize_barcode
from app.data import locations as locations_repo
from app.data import products as products_repo
from app.data.db import get_engine, transaction
from app.domain.location import InvalidLocation, normalize, validate

SOURCE_SHEET = 'Каталог'

# Порядок важен: «подгруппа» проверяется раньше «группа».
COLUMN_ALIASES = (
    ('barcode', ('шк', 'штрих', 'barcode', 'штрих-код', 'штрихкод')),
    ('name', ('наименование', 'название', 'name')),
    ('subgroup', ('подгруппа',)),
    ('group', ('группа',)),
    ('packing', ('фасовка',)),
    ('address', ('адрес',)),
)

HEADER_SCAN_ROWS = 10


class CatalogImportError(Exception):
    """Ошибка чтения или применения каталога."""


def _norm(value):
    """Сжать пробелы и обрезать; пустое значение — пустая строка."""
    if value is None:
        return ''
    return re.sub(r'\s+', ' ', str(value)).strip()


def _cell(row, index):
    """Текст ячейки по индексу или None, если колонки/значения нет."""
    if index is None or index >= len(row):
        return None
    return _norm(row[index]) or None


def _find_column(header, aliases, used):
    """Индекс ещё не занятой колонки, в заголовке которой есть псевдоним."""
    for index, cell in enumerate(header):
        if index in used:
            continue
        text = _norm(cell).lower()
        if not text:
            continue
        for alias in aliases:
            if alias in text:
                return index
    return None


def _detect_columns(header):
    """Найти индексы колонок каталога по строке заголовков.

    «Подгруппа» проверяется раньше «Группы», поэтому колонка подгруппы
    не будет ошибочно принята за группу.
    """
    used = set()
    columns = {}
    for key, aliases in COLUMN_ALIASES:
        index = _find_column(header, aliases, used)
        if index is not None:
            columns[key] = index
            used.add(index)
    return columns


def _find_header(rows):
    """Найти строку заголовков и колонки; обязательны ШК и наименование."""
    for row_index, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        columns = _detect_columns(row)
        if 'barcode' in columns and 'name' in columns:
            return row_index, columns
    raise CatalogImportError(
        'Не найдены обязательные колонки «ШК» и «Наименование». '
        'Ожидаются заголовки: ШК/Штрих-код, Наименование/Название.'
    )


def _read_rows(source):
    """Прочитать все строки листа «Каталог» (или активного листа)."""
    try:
        workbook = load_workbook(source, read_only=True, data_only=True)
    except Exception as exc:
        raise CatalogImportError(
            'Не удалось прочитать xlsx: файл повреждён или не является Excel'
        ) from exc
    try:
        sheet = (
            workbook[SOURCE_SHEET]
            if SOURCE_SHEET in workbook.sheetnames
            else workbook.active
        )
        if sheet is None:
            raise CatalogImportError('В книге нет активного листа')
        return [tuple(row) for row in sheet.iter_rows(values_only=True)]
    finally:
        workbook.close()


def import_catalog(source, *, engine=None):
    """Импортировать каталог из xlsx одной транзакцией.

    `source` — путь к файлу или файловый объект. Возвращает сводку
    `{'inserted', 'updated', 'total'}`. Строки без названия или с
    некорректным ШК пропускаются; повторный ШК в файле берётся один раз.
    """
    rows = _read_rows(source)
    if not rows:
        raise CatalogImportError('Файл пуст')

    header_index, columns = _find_header(rows)
    engine = engine or get_engine()
    inserted = updated = 0
    seen = set()

    with transaction(engine) as conn:
        for row in rows[header_index + 1:]:
            name = _cell(row, columns['name'])
            if not name:
                continue

            barcode = normalize_barcode(_cell(row, columns['barcode']))
            if not barcode or barcode in seen:
                continue
            seen.add(barcode)

            location_id = None
            address = _cell(row, columns.get('address'))
            if address:
                code = normalize(address)
                try:
                    validate(code)
                except InvalidLocation:
                    # Некорректный адрес не блокирует импорт каталога.
                    code = ''
                if code:
                    location_id = locations_repo.get_or_create_location(
                        conn, code)

            created, _ = products_repo.insert_or_update(
                conn,
                barcode=barcode,
                name=name,
                group_name=_cell(row, columns.get('group')),
                subgroup_name=_cell(row, columns.get('subgroup')),
                packing=_cell(row, columns.get('packing')),
                location_id=location_id,
            )
            if created:
                inserted += 1
            else:
                updated += 1

    return {'inserted': inserted, 'updated': updated, 'total': inserted + updated}

"""Подготовка строк табличного файла для ИИ.

Файлы с текстовым слоем не отправляются модели как файл: модели уходят
только строки таблицы в виде текста. Шапка документа и строка заголовков
не передаются, колонки с ценами и суммами по умолчанию удаляются по
заголовкам. Менеджер может подтвердить и изменить набор колонок на экране
«Что уйдёт в ИИ». Если строку заголовков определить не удалось, безопасно
вырезать колонки нельзя — файл должен разобрать человек.
"""
import pandas as pd

from app.core.parser_core import (
    _count_header_cells,
    _find_header_row,
    _is_total_row,
)
from app.core.table_reader import TableReadError, read_table

PRICE_MARKERS = ('цена', 'сумма', 'стоимость')
PREVIEW_ROWS = 5


class AIFallbackError(Exception):
    """Не удалось безопасно подготовить строки таблицы для ИИ."""


def _cell_filled(value) -> bool:
    """True, если ячейка содержит непустое значение."""
    if value is None:
        return False
    try:
        if pd.isna(value):
            return False
    except (TypeError, ValueError):
        pass
    return str(value).strip().lower() not in ('', 'nan')


def _cell_text(value) -> str:
    """Текст ячейки без артефактов вроде 3.0 или nan."""
    if value is None or pd.isna(value):
        return ''
    if isinstance(value, float) and float(value).is_integer():
        return str(int(value))
    return str(value).strip()


def _header_row(df):
    """Найти строку заголовков таблицы или вернуть `(None, None)`.

    `_find_header_row` возвращает `(0, None)` и когда шапка в первой
    строке, и когда шапки нет. Различаем по числу header-слов в строке 0.
    """
    idx, continuation = _find_header_row(df)
    if (
        idx == 0 and continuation is None
        and _count_header_cells(df.iloc[0]) < 2
    ):
        return None, None
    return idx, continuation


def _header_labels(df, idx, continuation):
    """Метки колонок шапки; для двухстрочной шапки склеиваем обе строки."""
    labels = []
    for col in range(len(df.columns)):
        parts = []
        if continuation is not None and idx > 0:
            prev = df.iloc[idx - 1, col]
            if _cell_filled(prev):
                parts.append(_cell_text(prev))
        current = df.iloc[idx, col]
        if _cell_filled(current):
            parts.append(_cell_text(current))
        labels.append(' '.join(parts).strip())
    return labels


def _is_price_column(label) -> bool:
    """Колонка с ценой или суммой определяется по заголовку."""
    text = (label or '').lower().replace('ё', 'е')
    return any(marker in text for marker in PRICE_MARKERS)


def _display_label(label, index):
    """Подпись колонки для менеджера; безымянная — «Колонка N»."""
    return label if label else f'Колонка {index + 1}'


def _load_table(path):
    """Прочитать таблицу и найти строку заголовков.

    Возвращает `(df, header_idx, labels)` либо поднимает `AIFallbackError`.
    """
    try:
        df = read_table(path)
    except TableReadError as exc:
        raise AIFallbackError(
            f'Не удалось прочитать таблицу: {exc}'
        ) from exc

    if df.empty:
        raise AIFallbackError('Файл пуст')

    header_idx, continuation = _header_row(df)
    if header_idx is None:
        raise AIFallbackError(
            'Не удалось определить строку заголовков таблицы — '
            'файл должен разобрать человек.'
        )

    labels = _header_labels(df, header_idx, continuation)
    return df, header_idx, labels


def table_columns(path):
    """Вернуть `(метки колонок, индексы колонок-цен)`.

    Метки пригодны для показа менеджеру: у безымянных колонок подпись
    «Колонка N». Индексы колонок-цен определены по заголовкам.
    """
    _, _, labels = _load_table(path)
    display = [
        _display_label(label, index)
        for index, label in enumerate(labels)
    ]
    price_indices = [
        index for index, label in enumerate(labels)
        if _is_price_column(label)
    ]
    return display, price_indices


def table_preview(path, limit=PREVIEW_ROWS):
    """Вернуть колонки и первые строки таблицы для экрана подтверждения.

    Строки выше шапки, сама шапка и подвал после строки итогов не входят.
    Если строк с товарами нет, поднимается `AIFallbackError`.
    """
    df, header_idx, labels = _load_table(path)
    columns = [
        {
            'index': index,
            'label': _display_label(label, index),
            'is_price': _is_price_column(label),
        }
        for index, label in enumerate(labels)
    ]

    rows = []
    total = 0
    for idx in range(header_idx + 1, len(df)):
        row = df.iloc[idx]
        if _is_total_row(row):
            break
        cells = [
            _cell_text(row.iloc[col])
            for col in range(len(labels))
        ]
        if not any(cells):
            continue
        total += 1
        if len(rows) < limit:
            rows.append(cells)

    if total == 0:
        raise AIFallbackError(
            'В таблице нет строк с товарами для распознавания.'
        )
    return {
        'columns': columns,
        'rows': rows,
        'rows_total': total,
    }


def extract_table_text(path, columns=None):
    """Вернуть `(текст строк, число строк)` для отправки модели.

    Строки выше шапки и сама строка заголовков не попадают в текст.
    Если `columns` не задан, колонки с ценами и суммами вырезаются по
    заголовкам. Если передан список индексов, уходят только эти колонки.
    Конец таблицы — строка итогов: подвал после неё модели не отправляется.
    При любой неопределённости поднимается `AIFallbackError`.
    """
    df, header_idx, labels = _load_table(path)

    if columns is None:
        keep_cols = [
            index for index, label in enumerate(labels)
            if not _is_price_column(label)
        ]
        if not keep_cols:
            raise AIFallbackError(
                'В таблице не осталось колонок для распознавания — '
                'файл должен разобрать человек.'
            )
    else:
        keep_cols = []
        seen = set()
        for raw in columns:
            try:
                index = int(raw)
            except (TypeError, ValueError):
                continue
            if 0 <= index < len(labels) and index not in seen:
                seen.add(index)
                keep_cols.append(index)
        keep_cols.sort()
        if not keep_cols:
            raise AIFallbackError(
                'Не выбрано ни одной колонки для распознавания — '
                'файл должен разобрать человек.'
            )

    lines = []
    for idx in range(header_idx + 1, len(df)):
        row = df.iloc[idx]
        if _is_total_row(row):
            break
        cells = [_cell_text(row.iloc[col]) for col in keep_cols]
        if not any(cells):
            continue
        lines.append('\t'.join(cells))

    if not lines:
        raise AIFallbackError(
            'В таблице нет строк с товарами для распознавания.'
        )
    return '\n'.join(lines), len(lines)

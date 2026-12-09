# wms/domain/location.py
"""Адреса товаров (SPEC §6).

Единый модуль правил адреса: нормализация, проверка формата и ключ
сортировки обхода — чтобы позже заменить адресную систему без правки
экранов. Формат: латинская буква A–Z + число, без ведущих нулей
(одиночный ноль разрешён: A0).
"""
import re

# Кириллические двойники латинских букв (верхний регистр;
# нижний покрывается upper() в normalize).
_CYRILLIC_TO_LATIN = str.maketrans({
    'А': 'A', 'В': 'B', 'Е': 'E', 'К': 'K', 'М': 'M', 'Н': 'H',
    'О': 'O', 'Р': 'P', 'С': 'C', 'Т': 'T', 'У': 'Y', 'Х': 'X',
})

# Буква + число; ведущие нули запрещены, одиночный 0 разрешён.
_CODE_RE = re.compile(r'^[A-Z](0|[1-9][0-9]*)$')


class LocationError(Exception):
    """Базовая ошибка адресов."""


class InvalidLocation(LocationError):
    """Адрес не соответствует формату SPEC §6."""


def normalize(raw) -> str:
    """Нормализовать ввод: убрать пробелы, верхний регистр, кириллица → латиница."""
    if raw is None:
        return ''
    text = re.sub(r'\s+', '', str(raw))
    return text.upper().translate(_CYRILLIC_TO_LATIN)


def validate(code) -> None:
    """Проверить нормализованный код, иначе InvalidLocation."""
    if not isinstance(code, str) or not _CODE_RE.match(code):
        raise InvalidLocation(
            f'Некорректный адрес: {code!r}. '
            'Ожидается буква A–Z и число без ведущих нулей, например A1, B12.'
        )


def sort_key(code):
    """Ключ обхода: буква по алфавиту, затем число по значению (A2 < A10 < B1)."""
    validate(code)
    return code[0], int(code[1:])

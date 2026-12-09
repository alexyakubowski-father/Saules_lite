# app/ai/ean.py
"""Проверка и нормализация штрих-кодов EAN-13.

Модуль не ходит в каталог и не принимает решений: он лишь отвечает,
является ли строка корректным EAN-13. Подсказка модели проверяется здесь,
чтобы невалидный кандидат не выглядел как готовый ШК.
"""
import re

# Длина EAN-13 фиксирована.
EAN13_LENGTH = 13


def normalize_barcode(value) -> str | None:
    """Убрать пробелы и дефисы, вернуть строку цифр или None.

    Понимает значения из Excel (число) и текст с разделителями:
    `481 3518 000013` и `481-3518-000013` → `4813518000013`.
    Если после удаления разделителей остались нецифровые символы — None.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    digits = re.sub(r'[\s\-]', '', text)
    # isascii() отсекает Unicode-цифры, которые недопустимы в EAN-13.
    if not digits or not (digits.isascii() and digits.isdigit()):
        return None
    return digits


def is_valid_ean13(value) -> bool:
    """Проверить контрольную цифру EAN-13 (ровно 13 цифр).

    Веса: нечётные позиции (с нуля) — 1, чётные — 3. Контрольная цифра
    дополняет сумму до ближайшего десятка.
    """
    digits = normalize_barcode(value)
    if digits is None or len(digits) != EAN13_LENGTH:
        return False
    total = sum(
        int(digit) * (3 if index % 2 else 1)
        for index, digit in enumerate(digits[:12])
    )
    check_digit = (10 - total % 10) % 10
    return check_digit == int(digits[12])

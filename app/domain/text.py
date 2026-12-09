# wms/domain/text.py
"""Нормализация названий (SPEC §9 п.2).

Правило: strip, нижний регистр, ё→е, сжатие пробелов.
Это нормализация написания, не fuzzy. Используется при точном
сопоставлении названий и позже в ядре идентификатора (T2.8).
"""
import re


def normalize_name(value) -> str:
    """Вернуть нормализованное название."""
    if value is None:
        return ''
    text = str(value).strip().lower().replace('ё', 'е')
    return re.sub(r'\s+', ' ', text)

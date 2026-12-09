# app/ai/__init__.py
"""Публичный интерфейс AI-экстрактора (Блок 2).

Модуль stateless: читает файл или текст и возвращает сырые строки заявки.
Сопоставление с каталогом и запись в БД — задача других слоёв.
"""
from app.ai.extractor import (
    AIDisabled,
    AIError,
    AIHttpError,
    AIResponseError,
    AITimeout,
    extract_from_image,
    extract_from_pdf,
    extract_from_text,
    is_ai_enabled,
)

__all__ = [
    'AIDisabled',
    'AIError',
    'AIHttpError',
    'AIResponseError',
    'AITimeout',
    'extract_from_image',
    'extract_from_pdf',
    'extract_from_text',
    'is_ai_enabled',
]

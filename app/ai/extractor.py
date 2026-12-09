# app/ai/extractor.py
"""Stateless-извлечение строк заявки через OpenRouter.

Модуль только читает вход (картинка, PDF или текст) и возвращает «сырые»
строки. Никакого сопоставления с каталогом и записи в БД здесь нет:
`suggested_barcode` — лишь гипотеза модели, решение принимает человек.

Один запрос — один `POST {AI_BASE_URL}/chat/completions`. Транспорт вынесен
в `_post_json`, чтобы тесты могли подменить его без реальной сети.
"""
import base64
import json

import httpx
from flask import current_app, has_app_context

from app.ai.ean import is_valid_ean13, normalize_barcode
from app.ai.images import prepare_image
from app.ai.pdf import DEFAULT_MAX_PAGES, count_pdf_pages, render_pdf_pages
from app.ai.prompt import ROW_KEYS, SYSTEM_PROMPT

DEFAULT_BASE_URL = 'https://openrouter.ai/api/v1'
DEFAULT_MODEL = 'google/gemini-2.5-flash'
DEFAULT_TIMEOUT = 45

# Каталог передаём компактно и не целиком: 600 позиций достаточно для
# подсказки, а гигантский промпт только раздувает запрос.
CATALOG_LIMIT = 600

EAN_NOTE = 'кандидат не прошёл проверку EAN-13'


class AIError(Exception):
    """Базовая ошибка AI-экстрактора."""


class AIDisabled(AIError):
    """AI-экстрактор выключен: не задан `AI_API_KEY`."""


class AITimeout(AIError):
    """AI-сервис не ответил за отведённое время."""


class AIResponseError(AIError):
    """Ответ модели битый или не соответствует схеме."""


class AIHttpError(AIError):
    """HTTP-ошибка AI-сервиса (429, 5xx и прочее)."""


def _config(key, default=None):
    """Значение из конфига приложения либо значение по умолчанию."""
    if has_app_context():
        value = current_app.config.get(key)
        if value is not None:
            return value
    return default


def is_ai_enabled() -> bool:
    """True, если задан непустой `AI_API_KEY`. Вне контекста — False."""
    if not has_app_context():
        return False
    return bool(str(current_app.config.get('AI_API_KEY') or '').strip())


def _require_enabled():
    if not is_ai_enabled():
        raise AIDisabled('AI-экстрактор выключен: не задан AI_API_KEY')


def _post_json(payload, *, engine=None):
    """Отправить payload в `chat/completions` и вернуть разобранный JSON.

    `engine` — необязательный транспорт для тестов:
    `engine(url, headers, payload, timeout) -> dict`.
    """
    base_url = str(_config('AI_BASE_URL', DEFAULT_BASE_URL)).rstrip('/')
    url = f'{base_url}/chat/completions'
    api_key = str(_config('AI_API_KEY', '') or '').strip()
    timeout = _config('AI_TIMEOUT', DEFAULT_TIMEOUT)
    headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json',
    }

    if engine is not None:
        return engine(url, headers, payload, timeout)

    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.post(url, headers=headers, json=payload)
    except httpx.TimeoutException as exc:
        raise AITimeout('AI-сервис не ответил вовремя') from exc
    except httpx.HTTPError as exc:
        raise AIHttpError(f'Ошибка сети при обращении к AI: {exc}') from exc

    if response.status_code == 429:
        raise AIHttpError('AI-сервис ограничил частоту запросов (429)')
    if response.status_code >= 500:
        raise AIHttpError(f'AI-сервис вернул ошибку {response.status_code}')
    if response.status_code >= 400:
        raise AIHttpError(f'AI-сервис отклонил запрос ({response.status_code})')

    try:
        return response.json()
    except ValueError as exc:
        raise AIResponseError('AI вернул не-JSON ответ') from exc


def _loads_json(content):
    """Разобрать JSON из ответа модели, сняв возможные markdown-обёртки."""
    text = content.strip()
    if text.startswith('```'):
        text = text[3:]
        if text.lstrip().startswith('json'):
            text = text.lstrip()[4:]
        if text.rstrip().endswith('```'):
            text = text.rstrip()[:-3]
        text = text.strip()
    try:
        return json.loads(text)
    except (ValueError, TypeError) as exc:
        raise AIResponseError('AI вернул битый JSON') from exc


def _parse_response(response):
    """Достать список `rows` из ответа chat/completions."""
    if not isinstance(response, dict):
        raise AIResponseError('AI вернул ответ неожиданного формата')
    choices = response.get('choices')
    if not isinstance(choices, list) or not choices:
        raise AIResponseError('AI вернул пустой список choices')
    first = choices[0]
    message = first.get('message') if isinstance(first, dict) else None
    if not isinstance(message, dict):
        raise AIResponseError('AI вернул ответ без message')

    content = message.get('content')
    if isinstance(content, list):
        # Некоторые провайдеры отдают content списком частей.
        content = ''.join(
            part.get('text', '')
            for part in content
            if isinstance(part, dict) and part.get('type') == 'text'
        )
    if not isinstance(content, str) or not content.strip():
        raise AIResponseError('AI вернул пустой ответ')

    data = _loads_json(content)
    if not isinstance(data, dict) or not isinstance(data.get('rows'), list):
        raise AIResponseError('AI вернул JSON без списка rows')
    return data['rows']


def _call_model(messages, *, engine=None):
    """Собрать payload, отправить запрос и вернуть список сырых строк."""
    payload = {
        'model': str(_config('AI_MODEL', DEFAULT_MODEL)),
        'messages': messages,
        'response_format': {'type': 'json_object'},
        'temperature': 0,
    }
    response = _post_json(payload, engine=engine)
    return _parse_response(response)


def _format_catalog(catalog):
    """Каталог в компактном виде: по одной строке `barcode<TAB>name`."""
    lines = []
    for item in list(catalog or [])[:CATALOG_LIMIT]:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        barcode = '' if item[0] is None else str(item[0]).strip()
        name = '' if item[1] is None else str(item[1]).strip()
        if not barcode and not name:
            continue
        lines.append(f'{barcode}\t{name}')
    return '\n'.join(lines)


def _build_messages(catalog, *, text=None, images=None):
    """Собрать сообщения для chat/completions."""
    parts = []
    catalog_text = _format_catalog(catalog)
    if catalog_text:
        parts.append('Каталог (barcode<TAB>название):\n' + catalog_text)
    if text is not None:
        parts.append('Текст сообщения:\n' + text)
    else:
        parts.append('Извлеки строки заявки с приложенных изображений.')
    user_text = '\n\n'.join(parts)

    if not images:
        return [
            {'role': 'system', 'content': SYSTEM_PROMPT},
            {'role': 'user', 'content': user_text},
        ]

    content: list[dict] = [{'type': 'text', 'text': user_text}]
    for image_bytes in images:
        encoded = base64.b64encode(image_bytes).decode('ascii')
        content.append({
            'type': 'image_url',
            'image_url': {'url': f'data:image/jpeg;base64,{encoded}'},
        })
    return [
        {'role': 'system', 'content': SYSTEM_PROMPT},
        {'role': 'user', 'content': content},
    ]


def _clean_text(value):
    """Привести значение поля к строке или None."""
    if value is None:
        return None
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    return text or None


def _append_note(note, extra):
    """Добавить пометку, не дублируя её."""
    if not note:
        return extra
    if extra in note:
        return note
    return f'{note}; {extra}'


def _check_suggested(value, note):
    """Проверить `suggested_barcode` по EAN-13 и при необходимости пометить."""
    if value is None:
        return None, note
    normalized = normalize_barcode(value)
    if normalized is not None and is_valid_ean13(normalized):
        return normalized, note
    # Невалидный кандидат не выбрасываем: человек должен увидеть, что
    # предложила модель, но с явной пометкой.
    candidate = normalized if normalized is not None else value
    return candidate, _append_note(note, EAN_NOTE)


def _normalize_row(row):
    """Привести строку модели к контракту: лишнее отбросить, пустое — None."""
    if not isinstance(row, dict):
        row = {}
    result = {key: _clean_text(row.get(key)) for key in ROW_KEYS}
    result['suggested_barcode'], result['ai_note'] = _check_suggested(
        result['suggested_barcode'], result['ai_note']
    )
    return result


def extract_from_text(text, catalog, *, engine=None):
    """Извлечь строки из текста сообщения."""
    _require_enabled()
    text = '' if text is None else str(text).strip()
    if not text:
        return []
    messages = _build_messages(catalog, text=text)
    rows = _call_model(messages, engine=engine)
    return [_normalize_row(row) for row in rows]


def extract_from_image(path, catalog, *, engine=None):
    """Извлечь строки из изображения (фото/скан)."""
    _require_enabled()
    image_bytes = prepare_image(path)
    messages = _build_messages(catalog, images=[image_bytes])
    rows = _call_model(messages, engine=engine)
    return [_normalize_row(row) for row in rows]


def extract_from_pdf(path, catalog, *, engine=None):
    """Извлечь строки из PDF: первые `AI_MAX_PAGES` страниц."""
    _require_enabled()
    max_pages = int(_config('AI_MAX_PAGES', DEFAULT_MAX_PAGES))
    pages = render_pdf_pages(path, max_pages)
    if not pages:
        return []

    total = count_pdf_pages(path)
    messages = _build_messages(catalog, images=pages)
    rows = _call_model(messages, engine=engine)
    result = [_normalize_row(row) for row in rows]

    # Пометка об усечении документная, поэтому вешаем её на первую строку.
    if total > len(pages) and result:
        note = f'обработаны первые {len(pages)} страниц'
        result[0]['ai_note'] = _append_note(result[0]['ai_note'], note)
    return result

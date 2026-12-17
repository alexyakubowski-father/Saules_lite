"""Настройки ИИ-модуля: БД с fallback на окружение.

В Lite нет пользователей, прав и журнала событий. Ключ хранится в таблице
`settings` и показывается в интерфейсе только маской. Включатель не зависит
от наличия ключа: ключ может быть сохранён при выключенном модуле.
"""
import httpx
from flask import current_app, has_app_context

from app.clock import now
from app.data import settings as settings_data
from app.data.db import get_engine, transaction

AI_ENABLED_KEY = 'ai_enabled'
AI_API_KEY_KEY = 'ai_api_key'
AI_BASE_URL_KEY = 'ai_base_url'
AI_MODEL_KEY = 'ai_model'
AI_TIMEOUT_KEY = 'ai_timeout'
AI_MAX_PAGES_KEY = 'ai_max_pages'

DEFAULT_ENABLED = False
DEFAULT_API_KEY = ''
DEFAULT_BASE_URL = 'https://openrouter.ai/api/v1'
DEFAULT_MODEL = 'google/gemini-3.8-flash'
DEFAULT_TIMEOUT = 45
DEFAULT_MAX_PAGES = 10

MAX_TEST_TIMEOUT = 15

_FIELD_KEYS = {
    'enabled': AI_ENABLED_KEY,
    'api_key': AI_API_KEY_KEY,
    'base_url': AI_BASE_URL_KEY,
    'model': AI_MODEL_KEY,
    'timeout': AI_TIMEOUT_KEY,
    'max_pages': AI_MAX_PAGES_KEY,
}


def _config(key, default=None):
    """Значение из конфига приложения либо значение по умолчанию."""
    if has_app_context():
        value = current_app.config.get(key)
        if value is not None:
            return value
    return default


def _as_int(value, default):
    """Целое >= 1 из строки/числа, иначе значение по умолчанию."""
    if value is None or value == '' or isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number >= 1 else default


def _validate_positive_int(value, label):
    """Проверить целое >= 1; вернуть int или поднять ValueError."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError(f'{label} должен быть целым числом не меньше 1')
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f'{label} должен быть целым числом не меньше 1')
        try:
            number = int(text)
        except ValueError:
            raise ValueError(
                f'{label} должен быть целым числом не меньше 1'
            ) from None
    else:
        number = value
    if number < 1:
        raise ValueError(f'{label} должен быть целым числом не меньше 1')
    return number


def _validate_api_key(value):
    """Ключ API: пустой или только ASCII без пробелов."""
    text = str(value).strip()
    if not text:
        return ''
    if any(ord(ch) < 33 or ord(ch) > 126 for ch in text):
        raise ValueError(
            'Ключ API должен состоять из латинских букв, цифр и знаков '
            'без пробелов'
        )
    return text


def _validate_non_empty(value, label):
    """Непустая строка без крайних пробелов или ValueError."""
    text = str(value).strip()
    if not text:
        raise ValueError(f'{label} не может быть пустым')
    return text


def _read_settings(conn):
    """Прочитать настройки ИИ: БД, затем конфиг приложения, затем умолчание."""
    enabled_raw = settings_data.get_setting(conn, AI_ENABLED_KEY)
    if enabled_raw is not None:
        enabled = enabled_raw == '1'
    else:
        enabled = bool(str(_config('AI_API_KEY', '') or '').strip())

    api_key = settings_data.get_setting(conn, AI_API_KEY_KEY)
    if api_key is None:
        api_key = str(_config('AI_API_KEY', '') or '').strip()
    else:
        api_key = str(api_key).strip()

    base_url = settings_data.get_setting(conn, AI_BASE_URL_KEY)
    base_url = str(base_url).strip() if base_url is not None else ''
    if not base_url:
        base_url = str(
            _config('AI_BASE_URL', DEFAULT_BASE_URL) or DEFAULT_BASE_URL
        ).strip()

    model = settings_data.get_setting(conn, AI_MODEL_KEY)
    model = str(model).strip() if model is not None else ''
    if not model:
        model = str(
            _config('AI_MODEL', DEFAULT_MODEL) or DEFAULT_MODEL
        ).strip()

    timeout = _as_int(
        settings_data.get_setting(conn, AI_TIMEOUT_KEY), None,
    )
    if timeout is None:
        timeout = _as_int(
            _config('AI_TIMEOUT', DEFAULT_TIMEOUT), DEFAULT_TIMEOUT,
        )

    max_pages = _as_int(
        settings_data.get_setting(conn, AI_MAX_PAGES_KEY), None,
    )
    if max_pages is None:
        max_pages = _as_int(
            _config('AI_MAX_PAGES', DEFAULT_MAX_PAGES), DEFAULT_MAX_PAGES,
        )

    return {
        'enabled': enabled,
        'api_key': api_key,
        'base_url': base_url,
        'model': model,
        'timeout': timeout,
        'max_pages': max_pages,
    }


def ai_enabled(engine=None):
    """Включён ли ИИ-модуль.

    Если в БД есть `ai_enabled` — по нему, иначе по наличию ключа в
    окружении (`AI_API_KEY` из конфига приложения).
    """
    engine = engine or get_engine()
    with engine.connect() as conn:
        stored = settings_data.get_setting(conn, AI_ENABLED_KEY)
    if stored is not None:
        return stored == '1'
    return bool(str(_config('AI_API_KEY', '') or '').strip())


def get_ai_settings(engine=None):
    """Текущие настройки ИИ с fallback на конфиг и умолчания."""
    engine = engine or get_engine()
    with engine.connect() as conn:
        return _read_settings(conn)


def set_ai_settings(*, enabled=None, api_key=None, model=None,
                    base_url=None, timeout=None, max_pages=None, engine=None):
    """Изменить настройки ИИ одной транзакцией.

    `None` означает «не менять», `api_key=''` — очистить ключ. Пишутся
    только изменившиеся ключи.
    """
    updates = {}
    if enabled is not None:
        updates['enabled'] = bool(enabled)
    if api_key is not None:
        updates['api_key'] = _validate_api_key(api_key)
    if model is not None:
        updates['model'] = _validate_non_empty(model, 'Модель')
    if base_url is not None:
        updates['base_url'] = _validate_non_empty(base_url, 'Базовый адрес')
    if timeout is not None:
        updates['timeout'] = _validate_positive_int(timeout, 'Таймаут')
    if max_pages is not None:
        updates['max_pages'] = _validate_positive_int(max_pages, 'Лимит страниц')

    engine = engine or get_engine()
    with transaction(engine) as conn:
        current = _read_settings(conn)
        changed_fields = []
        for field in (
            'enabled', 'api_key', 'model', 'base_url', 'timeout', 'max_pages',
        ):
            if field not in updates:
                continue
            new_value = updates[field]
            if new_value == current[field]:
                continue
            changed_fields.append(field)
            if field == 'enabled':
                stored = '1' if new_value else '0'
            else:
                stored = str(new_value)
            settings_data.set_setting(
                conn, _FIELD_KEYS[field], stored, now(),
            )

        result_settings = dict(current)
        result_settings.update(updates)

    return {
        'changed': bool(changed_fields),
        'fields': changed_fields,
        'settings': result_settings,
    }


def mask_key(key):
    """Маска ключа для показа: последние 4 символа, если длина >= 8."""
    key = '' if key is None else str(key).strip()
    if len(key) >= 8:
        return '••••' + key[-4:]
    return '••••'


def _default_transport(url, headers, payload, timeout):
    """Реальный POST через httpx: (status_code, json_dict) или исключение."""
    with httpx.Client(timeout=timeout) as client:
        response = client.post(url, headers=headers, json=payload)
    status = response.status_code
    if status >= 400:
        return status, None
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError('non-json') from exc
    return status, data


def test_connection(settings=None, *, transport=None):
    """Проверить связь с ИИ-сервисом. Вернуть (ok, сообщение).

    `transport` — необязательная функция для тестов:
    `transport(url, headers, payload, timeout) -> (status_code, json_dict)`
    или исключение.
    """
    if settings is None:
        settings = get_ai_settings()

    api_key = str(settings.get('api_key') or '').strip()
    if not api_key:
        return False, 'Ключ не задан'
    if any(ord(ch) < 33 or ord(ch) > 126 for ch in api_key):
        return False, (
            'Ключ API содержит недопустимые символы: вставьте сам ключ, '
            'а не текст ошибки'
        )

    base_url = str(
        settings.get('base_url') or DEFAULT_BASE_URL
    ).strip().rstrip('/')
    model = str(settings.get('model') or DEFAULT_MODEL).strip()
    timeout = _as_int(settings.get('timeout'), DEFAULT_TIMEOUT)
    timeout = max(1, min(timeout, MAX_TEST_TIMEOUT))

    url = f'{base_url}/chat/completions'
    headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json',
    }
    payload = {
        'model': model,
        'messages': [{'role': 'user', 'content': 'ping'}],
        'max_tokens': 1,
    }

    send = transport or _default_transport
    try:
        status, data = send(url, headers, payload, timeout)
    except (httpx.TimeoutException, TimeoutError):
        return False, 'Истекло время ожидания ответа ИИ-сервиса'
    except httpx.HTTPError as exc:
        return False, f'Ошибка сети при обращении к ИИ-сервису: {exc}'
    except ValueError:
        return False, 'ИИ-сервис вернул не-JSON ответ'
    except Exception as exc:
        return False, f'Ошибка связи с ИИ-сервисом: {exc}'

    if status in (401, 403):
        return False, f'Ошибка авторизации: проверьте ключ ({status})'
    if status == 404:
        return False, (
            'Модель не найдена или недоступна (404): проверьте название модели'
        )
    if status == 429:
        return False, 'ИИ-сервис ограничил частоту запросов (429)'
    if status >= 500:
        return False, f'ИИ-сервис вернул ошибку {status}'
    if status >= 400:
        return False, f'ИИ-сервис отклонил запрос ({status})'
    if data is None:
        return False, 'ИИ-сервис вернул не-JSON ответ'
    if not isinstance(data, dict):
        return False, 'ИИ-сервис вернул ответ неожиданного формата'
    return True, 'Связь есть'

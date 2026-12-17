"""Конфигурация приложения из окружения."""
import os
from pathlib import Path

from app import paths

DEFAULT_PORT = 9120
DEFAULT_MAX_CONTENT_LENGTH = 20 * 1024 * 1024  # 20 МБ
DEFAULT_LOG_LEVEL = 'INFO'
LOG_LEVELS = ('DEBUG', 'INFO', 'WARNING', 'ERROR')
DEFAULT_LOG_FILE = paths.BASE_DIR / 'logs' / 'app.log'

DEFAULT_AI_BASE_URL = 'https://openrouter.ai/api/v1'
DEFAULT_AI_MODEL = 'google/gemini-3.8-flash'
DEFAULT_AI_TIMEOUT = 45
DEFAULT_AI_MAX_PAGES = 10


class ConfigError(RuntimeError):
    """Ошибка конфигурации с понятным пользователю сообщением."""


def _as_path(value, default):
    if value is None or (isinstance(value, str) and not value.strip()):
        return Path(default)
    return Path(value)


def _as_int(value, default, name, minimum=1):
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise ConfigError(
            f'{name} должен быть целым числом, получено: {value!r}.'
        ) from None
    if result < minimum:
        raise ConfigError(
            f'{name} должен быть не меньше {minimum}: {result}.'
        )
    return result


def _as_log_level(value, default):
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    level = str(value).strip().upper()
    if level not in LOG_LEVELS:
        raise ConfigError(
            f'LOG_LEVEL должен быть одним из {", ".join(LOG_LEVELS)}, '
            f'получено: {value!r}.'
        )
    return level


def _as_str(value, default=''):
    if value is None:
        return default
    text = str(value).strip()
    return text or default


def load_config(environ=None, overrides=None):
    """Собрать и проверить конфигурацию."""
    if environ is None:
        environ = os.environ
    overrides = overrides or {}

    def raw(key):
        if key in overrides:
            return overrides[key]
        return environ.get(key)

    secret_key = str(raw('SECRET_KEY') or '').strip()
    if not secret_key:
        raise ConfigError(
            'SECRET_KEY не задан в окружении. Укажите его в переменных '
            'окружения процесса. Без секрета приложение не стартует.'
        )

    port_value = raw('PORT')
    if port_value is None or (isinstance(port_value, str) and not port_value.strip()):
        port = DEFAULT_PORT
    else:
        try:
            port = int(port_value)
        except (TypeError, ValueError):
            raise ConfigError(
                f'PORT должен быть целым числом, получено: {port_value!r}.'
            ) from None
        if not 1 <= port <= 65535:
            raise ConfigError(
                f'PORT вне допустимого диапазона 1..65535: {port}.'
            )

    return {
        'SECRET_KEY': secret_key,
        'DB_PATH': _as_path(raw('DB_PATH'), paths.DB_PATH),
        'UPLOAD_DIR': _as_path(raw('UPLOAD_DIR'), paths.UPLOAD_DIR),
        'PORT': port,
        'MAX_CONTENT_LENGTH': _as_int(
            raw('MAX_CONTENT_LENGTH'), DEFAULT_MAX_CONTENT_LENGTH,
            'MAX_CONTENT_LENGTH',
        ),
        'LOG_LEVEL': _as_log_level(raw('LOG_LEVEL'), DEFAULT_LOG_LEVEL),
        'LOG_FILE': _as_path(raw('LOG_FILE'), DEFAULT_LOG_FILE),
        'AI_API_KEY': _as_str(raw('AI_API_KEY'), ''),
        'AI_BASE_URL': _as_str(raw('AI_BASE_URL'), DEFAULT_AI_BASE_URL),
        'AI_MODEL': _as_str(raw('AI_MODEL'), DEFAULT_AI_MODEL),
        'AI_TIMEOUT': _as_int(
            raw('AI_TIMEOUT'), DEFAULT_AI_TIMEOUT, 'AI_TIMEOUT',
        ),
        'AI_MAX_PAGES': _as_int(
            raw('AI_MAX_PAGES'), DEFAULT_AI_MAX_PAGES, 'AI_MAX_PAGES',
        ),
    }

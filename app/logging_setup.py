# wms/logging_setup.py
"""Логирование приложения: файл с ротацией, консоль и обработчик 500.

Файл пишется в `LOG_FILE` (по умолчанию `logs/wms.log` в корне проекта),
ротация — 5 МБ, 5 резервных копий, UTF-8. Дополнительно сообщения идут в
stdout, который под systemd забирает journald. Уровень берётся из `LOG_LEVEL`
(проверяется в `wms/config.py`).

Тела запросов, пароли и токены не логируются: обработчик 500 пишет только
исключение и короткий `error_id`.
"""
import logging
import sys
import uuid
from logging.handlers import RotatingFileHandler
from pathlib import Path

from flask import current_app, has_request_context, jsonify, request

from app import paths

LOG_FORMAT = '%(asctime)s %(levelname)s %(name)s %(message)s'
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 5
INTERNAL_ERROR_MESSAGE = 'Внутренняя ошибка'


def _make_formatter():
    """Единый формат: время, уровень, логгер, сообщение."""
    return logging.Formatter(LOG_FORMAT)


def _reset_handlers(logger):
    """Сбросить обработчики логгера приложения перед настройкой."""
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


def _build_file_handler(path, level, formatter):
    """Файловый обработчик с ротацией; каталог создаётся при необходимости."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        path,
        maxBytes=LOG_MAX_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding='utf-8',
    )
    handler.setLevel(level)
    handler.setFormatter(formatter)
    return handler


def _build_console_handler(level, formatter):
    """Консольный обработчик: journald ловит stdout."""
    handler = logging.StreamHandler(stream=sys.stdout)
    handler.setLevel(level)
    handler.setFormatter(formatter)
    return handler


def _wants_json():
    """Запрос ожидает JSON-ответ (Content-Type или Accept)."""
    if not has_request_context():
        return False
    if request.is_json:
        return True
    return request.accept_mimetypes.best == 'application/json'


def _internal_error_page(error_id):
    """Простая страница ошибки без трейсбека."""
    return (
        '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
        '<title>Внутренняя ошибка</title></head><body>'
        f'<h1>{INTERNAL_ERROR_MESSAGE}</h1>'
        f'<p>Код ошибки: {error_id}</p>'
        '<p>Сообщите код администратору.</p>'
        '</body></html>'
    )


def handle_internal_error(error):
    """Обработчик 500: короткий id, запись в лог, безопасный ответ."""
    error_id = uuid.uuid4().hex[:8]
    logger = current_app.logger
    original = getattr(error, 'original_exception', None)
    if original is not None:
        logger.exception('%s error_id=%s', INTERNAL_ERROR_MESSAGE, error_id)
    else:
        logger.error('%s error_id=%s', INTERNAL_ERROR_MESSAGE, error_id)

    if _wants_json():
        return (
            jsonify({
                'error': INTERNAL_ERROR_MESSAGE,
                'error_id': error_id,
            }),
            500,
        )
    return (
        _internal_error_page(error_id),
        500,
        {'Content-Type': 'text/html; charset=utf-8'},
    )


def setup_logging(app):
    """Настроить логирование приложения и зарегистрировать обработчик 500."""
    level_name = str(app.config.get('LOG_LEVEL', 'INFO')).upper()
    level = getattr(logging, level_name, logging.INFO)
    log_file = app.config.get('LOG_FILE') or (paths.BASE_DIR / 'logs' / 'app.log')

    logger = app.logger
    _reset_handlers(logger)
    logger.disabled = False
    logger.setLevel(level)
    logger.propagate = False

    formatter = _make_formatter()
    logger.addHandler(_build_file_handler(log_file, level, formatter))
    logger.addHandler(_build_console_handler(level, formatter))

    app.register_error_handler(500, handle_internal_error)
    return logger

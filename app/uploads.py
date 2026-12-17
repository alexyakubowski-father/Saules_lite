# wms/uploads.py
"""Временные загруженные файлы (T2.9, SPEC §10).

Файл лежит в `UPLOAD_DIR` под именем `<upload_id><ext>`, где
`upload_id = uuid4().hex`. Метаданные (автор, время, оригинальное имя,
размер) хранятся в JSON-сайдкаре `<upload_id>.json` рядом с файлом:
SPEC §10 не задаёт таблицу uploads, а временный файл живёт до создания
заявки. Привязка «загрузка → заявка» делается позже через `upload_id`
(в `orders.source_file`).

Время — из `wms.clock.now()`. SQL здесь не используется.
"""
import json
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from flask import current_app, has_app_context
from app.clock import now as clock_now, TIME_FORMAT

ALLOWED_EXTENSIONS = frozenset({
    '.xlsx', '.xls', '.csv', '.docx', '.pdf',
    '.jpg', '.jpeg', '.png', '.webp',
})
DEFAULT_MAX_BYTES = 20 * 1024 * 1024  # 20 МБ
DEFAULT_TTL_HOURS = 24
CHUNK_SIZE = 1024 * 1024

_UPLOAD_ID_RE = re.compile(r'^[0-9a-f]{32}$')


class UploadError(Exception):
    """Базовая ошибка временных файлов."""


class UnsupportedFileType(UploadError):
    """Расширение файла не разрешено."""


class FileTooLarge(UploadError):
    """Файл больше допустимого размера."""


class UploadNotFound(UploadError):
    """Файл не найден или недоступен текущему пользователю.

    Одно исключение и для отсутствующего, и для чужого файла, чтобы не
    раскрывать существование чужой загрузки.
    """


@dataclass(frozen=True)
class UploadMeta:
    """Метаданные загруженного файла."""

    upload_id: str
    user_id: int
    original_name: str
    stored_name: str
    size: int
    created_at: str

    def to_dict(self):
        return {
            'upload_id': self.upload_id,
            'user_id': self.user_id,
            'original_name': self.original_name,
            'stored_name': self.stored_name,
            'size': self.size,
            'created_at': self.created_at,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            upload_id=str(data['upload_id']),
            user_id=int(data['user_id']),
            original_name=str(data['original_name']),
            stored_name=str(data['stored_name']),
            size=int(data['size']),
            created_at=str(data['created_at']),
        )


def _config_value(key, default):
    """Значение из конфига приложения либо значение по умолчанию."""
    if has_app_context():
        value = current_app.config.get(key)
        if value is not None:
            return value
    return default


def _resolve_upload_dir(upload_dir=None):
    """Каталог загрузок: аргумент, иначе `UPLOAD_DIR` из конфига."""
    if upload_dir is None:
        if not has_app_context():
            raise UploadError('Каталог загрузок не задан')
        upload_dir = current_app.config['UPLOAD_DIR']
    path = Path(upload_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _max_bytes(max_bytes=None):
    """Лимит размера: аргумент, иначе `MAX_CONTENT_LENGTH`, иначе 20 МБ."""
    if max_bytes is not None:
        return int(max_bytes)
    return int(_config_value('MAX_CONTENT_LENGTH', DEFAULT_MAX_BYTES))


def _too_large_message(limit):
    megabytes = limit / (1024 * 1024)
    if megabytes >= 1:
        size_text = f'{megabytes:g} МБ'
    else:
        size_text = f'{limit} байт'
    return f'Файл больше допустимого размера ({size_text})'


def _split_name(filename):
    """Вернуть (basename, расширение в нижнем регистре)."""
    name = (filename or '').strip().replace('\\', '/').rsplit('/', 1)[-1]
    return name, Path(name).suffix.lower()


def _validate_upload_id(upload_id):
    """Проверить формат upload_id до любых операций с путём."""
    if not isinstance(upload_id, str) or not _UPLOAD_ID_RE.match(upload_id):
        raise UploadNotFound('Файл не найден')
    return upload_id


def _write_sidecar(directory, meta):
    """Атомарно записать сайдкар (temp + os.replace)."""
    sidecar = directory / f'{meta.upload_id}.json'
    tmp = directory / f'.{meta.upload_id}.json.tmp'
    payload = json.dumps(meta.to_dict(), ensure_ascii=False, indent=2)
    try:
        tmp.write_text(payload, encoding='utf-8')
        os.replace(tmp, sidecar)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _read_sidecar(directory, upload_id):
    """Прочитать сайдкар. None, если файла нет или он битый."""
    sidecar = directory / f'{upload_id}.json'
    try:
        raw = sidecar.read_text(encoding='utf-8')
    except (FileNotFoundError, OSError):
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    try:
        return UploadMeta.from_dict(data)
    except (KeyError, TypeError, ValueError):
        return None


def save_upload(file_storage, user_id, *, upload_dir=None, max_bytes=None):
    """Сохранить файл с uuid-именем и метаданными. Вернуть `UploadMeta`.

    Размер проверяется по `content_length` (ранний отказ) и по фактически
    записанным байтам. При любой ошибке частичный файл удаляется.
    """
    directory = _resolve_upload_dir(upload_dir)
    limit = _max_bytes(max_bytes)

    original_name, extension = _split_name(getattr(file_storage, 'filename', ''))
    if not original_name:
        raise UploadError('Файл не выбран')
    if extension not in ALLOWED_EXTENSIONS:
        allowed = ', '.join(sorted(ALLOWED_EXTENSIONS))
        shown = extension or 'без расширения'
        raise UnsupportedFileType(
            f'Недопустимый тип файла: {shown}. Разрешены: {allowed}'
        )

    declared = getattr(file_storage, 'content_length', None)
    if declared is not None and declared > limit:
        raise FileTooLarge(_too_large_message(limit))

    upload_id = uuid.uuid4().hex
    stored_name = f'{upload_id}{extension}'
    target = directory / stored_name
    size = 0
    try:
        with target.open('wb') as out:
            while True:
                chunk = file_storage.stream.read(CHUNK_SIZE)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise FileTooLarge(_too_large_message(limit))
                out.write(chunk)

        meta = UploadMeta(
            upload_id=upload_id,
            user_id=int(user_id),
            original_name=original_name,
            stored_name=stored_name,
            size=size,
            created_at=clock_now(),
        )
        _write_sidecar(directory, meta)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return meta


def get_upload(upload_id, user_id, *, upload_dir=None):
    """Вернуть метаданные файла, если он существует и принадлежит автору.

    Иначе — `UploadNotFound` (и для чужого, и для отсутствующего файла).
    """
    directory = _resolve_upload_dir(upload_dir)
    upload_id = _validate_upload_id(upload_id)
    meta = _read_sidecar(directory, upload_id)
    if meta is None or meta.upload_id != upload_id:
        raise UploadNotFound('Файл не найден')
    if meta.user_id != int(user_id):
        raise UploadNotFound('Файл не найден')
    # Защита от подмены stored_name в сайдкаре.
    if Path(meta.stored_name).name != meta.stored_name:
        raise UploadNotFound('Файл не найден')
    if not meta.stored_name.startswith(upload_id):
        raise UploadNotFound('Файл не найден')
    if not (directory / meta.stored_name).is_file():
        raise UploadNotFound('Файл не найден')
    return meta


def upload_path(upload_id, user_id, *, upload_dir=None):
    """Путь к файлу после проверки автора (для чтения/скачивания)."""
    directory = _resolve_upload_dir(upload_dir)
    meta = get_upload(upload_id, user_id, upload_dir=directory)
    return directory / meta.stored_name


def _is_old(path, cutoff_timestamp):
    """Файл старше порога по mtime."""
    try:
        return path.stat().st_mtime <= cutoff_timestamp
    except OSError:
        return False


def cleanup_uploads(*, upload_dir=None, ttl_hours=None, now=None):
    """Удалить брошенные файлы старше `ttl_hours`. Вернуть число удалённых.

    Удаляются: загрузки с `created_at` старше порога (файл + сайдкар),
    битые сайдкары и «сироты» — файлы без сайдкара, старше порога по mtime.
    Свежие файлы не трогаются, поэтому незавершённая загрузка безопасна.
    """
    directory = _resolve_upload_dir(upload_dir)
    if ttl_hours is None:
        ttl_hours = _config_value('UPLOAD_TTL_HOURS', DEFAULT_TTL_HOURS)
    ttl_hours = float(ttl_hours)

    now_text = now or clock_now()
    cutoff = datetime.strptime(now_text, TIME_FORMAT) - timedelta(hours=ttl_hours)
    cutoff_timestamp = cutoff.timestamp()

    removed = 0
    referenced = set()

    for sidecar in directory.glob('*.json'):
        upload_id = sidecar.stem
        if not _UPLOAD_ID_RE.match(upload_id):
            continue
        meta = _read_sidecar(directory, upload_id)
        if meta is None:
            # Битый сайдкар: убираем, если он сам старый.
            if _is_old(sidecar, cutoff_timestamp):
                sidecar.unlink(missing_ok=True)
                removed += 1
            continue

        referenced.add(meta.stored_name)
        try:
            created = datetime.strptime(meta.created_at, TIME_FORMAT)
        except (TypeError, ValueError):
            created = None
        if created is not None and created <= cutoff:
            (directory / meta.stored_name).unlink(missing_ok=True)
            sidecar.unlink(missing_ok=True)
            removed += 1

    # Сироты: файлы без сайдкара, старше порога по mtime.
    for path in directory.iterdir():
        if not path.is_file():
            continue
        if path.suffix == '.json' or path.name.startswith('.'):
            continue
        if path.name in referenced:
            continue
        if _is_old(path, cutoff_timestamp):
            path.unlink(missing_ok=True)
            removed += 1

    return removed

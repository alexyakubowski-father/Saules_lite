"""T2.9. Временные загруженные файлы (SPEC §10).

Тесты работают только на временных каталогах `tmp_path`, не на `data/`
и `uploads/` проекта.
"""
import json
import os
import sys
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path

import pytest
from werkzeug.datastructures import FileStorage

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import cli as uploads_cli, create_app
from app.uploads import (
    FileTooLarge,
    UnsupportedFileType,
    UploadNotFound,
    cleanup_uploads,
    get_upload,
    save_upload,
    upload_path,
)


def make_file(name, content=b'data', content_length=None):
    return FileStorage(
        stream=BytesIO(content), filename=name, content_length=content_length,
    )


def age_upload(upload_dir, meta, created_at):
    """Переписать created_at в сайдкаре (для проверки уборки)."""
    sidecar = upload_dir / f'{meta.upload_id}.json'
    data = json.loads(sidecar.read_text(encoding='utf-8'))
    data['created_at'] = created_at
    sidecar.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')


@pytest.fixture()
def app(tmp_path):
    return create_app(overrides={
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'app.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads'),
    })


@pytest.fixture()
def upload_dir(tmp_path):
    return tmp_path / 'uploads'


# --- сохранение и метаданные ----------------------------------------------

def test_save_upload_writes_file_and_metadata(upload_dir):
    meta = save_upload(
        make_file('Заявка.xlsx', b'abc'), user_id=7, upload_dir=upload_dir,
    )

    assert len(meta.upload_id) == 32
    assert meta.stored_name == f'{meta.upload_id}.xlsx'
    assert (upload_dir / meta.stored_name).read_bytes() == b'abc'
    assert (upload_dir / f'{meta.upload_id}.json').is_file()

    assert meta.user_id == 7
    assert meta.original_name == 'Заявка.xlsx'
    assert meta.size == 3
    # Время из clock.now(): формат YYYY-MM-DD HH:MM:SS.
    datetime.strptime(meta.created_at, '%Y-%m-%d %H:%M:%S')


def test_original_name_is_basename(upload_dir):
    meta = save_upload(
        make_file('C:\\tmp\\dir\\order.csv', b'x'), user_id=1,
        upload_dir=upload_dir,
    )
    assert meta.original_name == 'order.csv'
    assert meta.stored_name.endswith('.csv')


# --- отказ по расширению и размеру ----------------------------------------

@pytest.mark.parametrize('name', ['scan.doc', 'virus.exe', 'noext'])
def test_reject_extension(upload_dir, name):
    with pytest.raises(UnsupportedFileType):
        save_upload(make_file(name, b'x'), user_id=1, upload_dir=upload_dir)
    assert list(upload_dir.glob('*')) == []


def test_reject_size_by_written_bytes(upload_dir):
    with pytest.raises(FileTooLarge):
        save_upload(
            make_file('big.xlsx', b'0123456789'), user_id=1,
            upload_dir=upload_dir, max_bytes=5,
        )
    # Частичный файл удалён.
    assert list(upload_dir.glob('*')) == []


def test_reject_size_by_content_length(upload_dir):
    with pytest.raises(FileTooLarge):
        save_upload(
            make_file('big.xlsx', b'x', content_length=100), user_id=1,
            upload_dir=upload_dir, max_bytes=10,
        )
    assert list(upload_dir.glob('*')) == []


# --- доступ только автора --------------------------------------------------

def test_get_upload_author_only(upload_dir):
    meta = save_upload(
        make_file('order.xlsx', b'abc'), user_id=1, upload_dir=upload_dir,
    )

    assert get_upload(meta.upload_id, 1, upload_dir=upload_dir).upload_id == meta.upload_id
    assert upload_path(meta.upload_id, 1, upload_dir=upload_dir).is_file()

    # Чужой пользователь.
    with pytest.raises(UploadNotFound):
        get_upload(meta.upload_id, 2, upload_dir=upload_dir)
    with pytest.raises(UploadNotFound):
        upload_path(meta.upload_id, 2, upload_dir=upload_dir)


def test_get_upload_missing_and_traversal(upload_dir):
    with pytest.raises(UploadNotFound):
        get_upload('0' * 32, 1, upload_dir=upload_dir)
    with pytest.raises(UploadNotFound):
        get_upload('../etc/passwd', 1, upload_dir=upload_dir)
    with pytest.raises(UploadNotFound):
        get_upload('A' * 32, 1, upload_dir=upload_dir)  # не hex в нижнем регистре


# --- уборка ----------------------------------------------------------------

def test_cleanup_removes_old_keeps_fresh(upload_dir):
    old = save_upload(
        make_file('old.xlsx', b'old'), user_id=1, upload_dir=upload_dir,
    )
    fresh = save_upload(
        make_file('fresh.xlsx', b'fresh'), user_id=1, upload_dir=upload_dir,
    )
    age_upload(upload_dir, old, '2020-01-01 00:00:00')

    removed = cleanup_uploads(upload_dir=upload_dir, ttl_hours=24)

    assert removed >= 1
    assert not (upload_dir / old.stored_name).exists()
    assert not (upload_dir / f'{old.upload_id}.json').exists()
    assert (upload_dir / fresh.stored_name).exists()
    assert (upload_dir / f'{fresh.upload_id}.json').exists()


def test_cleanup_removes_old_orphan_keeps_fresh(upload_dir):
    upload_dir.mkdir(parents=True, exist_ok=True)
    old_orphan = upload_dir / ('a' * 32 + '.xlsx')
    fresh_orphan = upload_dir / ('b' * 32 + '.xlsx')
    old_orphan.write_bytes(b'x')
    fresh_orphan.write_bytes(b'x')

    old_ts = (datetime.now() - timedelta(hours=48)).timestamp()
    os.utime(old_orphan, (old_ts, old_ts))

    removed = cleanup_uploads(upload_dir=upload_dir, ttl_hours=24)

    assert removed == 1
    assert not old_orphan.exists()
    assert fresh_orphan.exists()


# --- CLI -------------------------------------------------------------------

def test_cli_cleanup_uploads(app):
    upload_dir = Path(app.config['UPLOAD_DIR'])
    old = save_upload(
        make_file('old.xlsx', b'old'), user_id=1, upload_dir=upload_dir,
    )
    fresh = save_upload(
        make_file('fresh.xlsx', b'fresh'), user_id=1, upload_dir=upload_dir,
    )
    age_upload(upload_dir, old, '2020-01-01 00:00:00')

    runner = app.test_cli_runner()
    result = runner.invoke(uploads_cli.cleanup_uploads_command, ['--hours', '1'])

    assert result.exit_code == 0, result.output
    assert not (upload_dir / old.stored_name).exists()
    assert (upload_dir / fresh.stored_name).exists()

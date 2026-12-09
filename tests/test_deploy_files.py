"""Статические проверки файлов поставки (Блок 6).

systemd и Caddy не запускаются: проверяется содержимое файлов и синтаксис
`backup.sh`. Функциональные тесты `backup.sh` работают только с временными
каталогами и не трогают рабочие `data/` и `uploads/`.
"""
import os
import re
import shutil
import sqlite3
import subprocess
import tarfile
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEPLOY_DIR = PROJECT_ROOT / 'deploy'

REQUIRED_DEPLOY_FILES = [
    'saules.service',
    'Caddyfile.example',
    'backup.sh',
    'backup.service',
    'backup.timer',
    'README.md',
    'UPDATE.md',
]

# Ключи, которые обязаны быть в .env.example (см. app/config.py).
ENV_KEYS = [
    'SECRET_KEY',
    'PORT',
    'DB_PATH',
    'UPLOAD_DIR',
    'LOG_LEVEL',
    'MAX_CONTENT_LENGTH',
    'AI_API_KEY',
    'AI_BASE_URL',
    'AI_MODEL',
    'AI_TIMEOUT',
    'AI_MAX_PAGES',
]


def _read(path):
    return path.read_text(encoding='utf-8')


@pytest.mark.parametrize('name', REQUIRED_DEPLOY_FILES)
def test_deploy_file_exists(name):
    assert (DEPLOY_DIR / name).is_file(), f'нет файла deploy/{name}'


def test_env_example_exists():
    assert (PROJECT_ROOT / '.env.example').is_file()


def test_root_readme_exists():
    assert (PROJECT_ROOT / 'README.md').is_file()


def test_service_unit():
    text = _read(DEPLOY_DIR / 'saules.service')
    assert 'gunicorn' in text
    assert '--workers 1' in text
    assert 'app:create_app()' in text
    assert 'EnvironmentFile' in text
    assert '127.0.0.1:9120' in text
    assert 'Restart=on-failure' in text
    assert 'RestartSec=3' in text


def test_caddyfile():
    text = _read(DEPLOY_DIR / 'Caddyfile.example')
    assert 'basic_auth' in text
    assert 'reverse_proxy 127.0.0.1:9120' in text
    assert 'Strict-Transport-Security' in text
    assert 'X-Content-Type-Options' in text
    assert 'X-Frame-Options' in text
    assert 'Referrer-Policy' in text


def test_backup_script_markers():
    text = _read(DEPLOY_DIR / 'backup.sh')
    assert 'set -euo pipefail' in text
    assert 'sqlite3' in text
    assert 'KEEP' in text
    assert 'umask 077' in text
    assert 'backup.log' in text


def test_env_example_keys():
    text = _read(PROJECT_ROOT / '.env.example')
    for key in ENV_KEYS:
        assert re.search(rf'^{re.escape(key)}=', text, re.MULTILINE), (
            f'в .env.example нет ключа {key}'
        )


def test_backup_script_syntax():
    bash = shutil.which('bash')
    if bash is None:
        pytest.skip('bash недоступен')
    assert bash is not None
    result = subprocess.run(
        [bash, '-n', str(DEPLOY_DIR / 'backup.sh')],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


# --- функциональные проверки backup.sh (только tmp_path) -------------------

def _prepare_backup(tmp_path):
    """Временная БД с данными, каталог загрузок и каталог копий."""
    db_path = tmp_path / 'data' / 'saules_lite.db'
    db_path.parent.mkdir(parents=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            'CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT)')
        conn.execute("INSERT INTO products (name) VALUES ('Тестовый товар')")

    upload_dir = tmp_path / 'uploads'
    upload_dir.mkdir()
    (upload_dir / 'sample.txt').write_text('вложение', encoding='utf-8')

    backup_dir = tmp_path / 'backups'
    return db_path, upload_dir, backup_dir


def _run_backup(db_path, upload_dir, backup_dir, keep):
    bash = shutil.which('bash')
    if bash is None:
        pytest.skip('bash недоступен')
    assert bash is not None
    env = os.environ.copy()
    env.update({
        'DB_PATH': str(db_path),
        'UPLOAD_DIR': str(upload_dir),
        'BACKUP_DIR': str(backup_dir),
        'KEEP': str(keep),
    })
    result = subprocess.run(
        [bash, str(DEPLOY_DIR / 'backup.sh')],
        env=env,
        cwd=str(PROJECT_ROOT),
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, (
        f'backup.sh завершился с кодом {result.returncode}\n'
        f'stdout:\n{result.stdout}\nstderr:\n{result.stderr}'
    )
    return result


def test_backup_creates_openable_copy(tmp_path):
    db_path, upload_dir, backup_dir = _prepare_backup(tmp_path)
    _run_backup(db_path, upload_dir, backup_dir, 14)

    backups = sorted(backup_dir.glob('saules_lite-*.db'))
    assert len(backups) == 1, backups
    backup = backups[0]
    assert re.fullmatch(r'saules_lite-\d{8}-\d{6}\.db', backup.name), backup.name

    with sqlite3.connect(backup) as conn:
        assert conn.execute('SELECT name FROM products').fetchall() == \
            [('Тестовый товар',)]

    tars = sorted(backup_dir.glob('saules_lite-*-uploads.tar.gz'))
    assert len(tars) == 1, tars
    assert tars[0].name == backup.stem + '-uploads.tar.gz'
    with tarfile.open(tars[0], 'r:gz') as archive:
        names = archive.getnames()
    assert any(name.endswith('uploads/sample.txt') for name in names), names

    log_text = (backup_dir / 'backup.log').read_text(encoding='utf-8')
    assert 'Резервное копирование завершено' in log_text


def test_backup_rotation_keeps_last_pairs(tmp_path):
    db_path, upload_dir, backup_dir = _prepare_backup(tmp_path)
    backup_dir.mkdir(parents=True, exist_ok=True)

    old_stamps = ['20200101-000000', '20210101-000000', '20220101-000000']
    for stamp in old_stamps:
        (backup_dir / f'saules_lite-{stamp}.db').write_bytes(b'old')
        (backup_dir / f'saules_lite-{stamp}-uploads.tar.gz').write_bytes(b'old')

    _run_backup(db_path, upload_dir, backup_dir, 2)

    db_names = sorted(path.name for path in backup_dir.glob('saules_lite-*.db'))
    assert len(db_names) == 2, db_names
    assert 'saules_lite-20220101-000000.db' in db_names
    assert not (backup_dir / 'saules_lite-20200101-000000.db').exists()
    assert not (backup_dir / 'saules_lite-20210101-000000.db').exists()

    tar_names = sorted(
        path.name for path in backup_dir.glob('saules_lite-*-uploads.tar.gz'))
    assert len(tar_names) == 2, tar_names
    assert 'saules_lite-20220101-000000-uploads.tar.gz' in tar_names
    assert not (backup_dir / 'saules_lite-20200101-000000-uploads.tar.gz').exists()
    assert not (backup_dir / 'saules_lite-20210101-000000-uploads.tar.gz').exists()

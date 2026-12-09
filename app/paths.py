"""Единая точка правды для путей. Не зависит от текущей рабочей директории."""
from pathlib import Path

# Пакет лежит в app/, корень проекта — на уровень выше.
BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / 'data'
UPLOAD_DIR = BASE_DIR / 'uploads' / 'tmp'
ARCHIVE_DIR = BASE_DIR / 'uploads' / 'archive'
DB_PATH = DATA_DIR / 'saules_lite.db'


def ensure_dirs():
    """Создать рабочие каталоги при старте, если их ещё нет."""
    for directory in (DATA_DIR, UPLOAD_DIR, ARCHIVE_DIR):
        directory.mkdir(parents=True, exist_ok=True)

"""Общие фикстуры тестов saules_lite."""
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = PROJECT_ROOT / 'tests' / 'fixtures'

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture(scope='session')
def project_root() -> Path:
    return PROJECT_ROOT


@pytest.fixture(scope='session')
def fixtures_dir() -> Path:
    return FIXTURES_DIR


@pytest.fixture(scope='session')
def sample_order_path(fixtures_dir: Path) -> Path:
    path = fixtures_dir / 'sample_order_anon.xlsx'
    if not path.is_file():
        pytest.fail(f'Нет фикстуры заявки: {path}')
    return path


@pytest.fixture(scope='session')
def fake_catalog_path(fixtures_dir: Path) -> Path:
    path = fixtures_dir / 'fake_catalog.xlsx'
    if not path.is_file():
        pytest.fail(f'Нет фиктивного каталога: {path}')
    return path

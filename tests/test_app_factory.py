"""Тесты фабрики приложения, конфигурации и логирования."""
import pytest

from app import create_app
from app.config import ConfigError, load_config


def test_config_requires_secret_key(monkeypatch):
    monkeypatch.delenv('SECRET_KEY', raising=False)
    with pytest.raises(ConfigError):
        load_config(environ={})


def test_config_ai_defaults(tmp_path):
    cfg = load_config(
        environ={},
        overrides={
            'SECRET_KEY': 'test-secret',
            'DB_PATH': str(tmp_path / 'lite.db'),
            'UPLOAD_DIR': str(tmp_path / 'uploads'),
            'LOG_FILE': str(tmp_path / 'app.log'),
        },
    )
    assert cfg['AI_API_KEY'] == ''
    assert cfg['AI_BASE_URL'] == 'https://openrouter.ai/api/v1'
    assert cfg['AI_TIMEOUT'] == 45
    assert cfg['AI_MAX_PAGES'] == 10


def test_app_health(tmp_path):
    app = create_app(overrides={
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'lite.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads'),
        'LOG_FILE': str(tmp_path / 'app.log'),
    })
    client = app.test_client()
    resp = client.get('/health')
    assert resp.status_code == 200
    assert resp.get_data(as_text=True) == 'ok'


def test_root_redirects_to_new_order(tmp_path):
    app = create_app(overrides={
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'lite.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads'),
        'LOG_FILE': str(tmp_path / 'app.log'),
    })
    resp = app.test_client().get('/')
    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/order/new')

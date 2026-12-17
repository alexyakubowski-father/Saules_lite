"""Тесты настроек: ИИ-модуль, каталог на странице /settings."""
import json as jsonlib

import httpx
import pytest

from app import create_app
from app.ai import extractor as extractor_module
from app.ai.extractor import AIDisabled, is_ai_enabled
from app.data import locations as locations_repo
from app.data import order_items as order_items_repo
from app.data import orders as orders_repo
from app.data import products as products_repo
from app.data import settings as settings_data
from app.data.db import get_engine, transaction
from app.services import ai_settings as ai_service


def _app(tmp_path, **overrides):
    config = {
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'lite.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads'),
        'LOG_FILE': str(tmp_path / 'app.log'),
        'AI_API_KEY': '',
        'AI_BASE_URL': 'https://openrouter.ai/api/v1',
        'AI_MODEL': 'google/gemini-3.8-flash',
        'AI_TIMEOUT': 45,
        'AI_MAX_PAGES': 10,
    }
    config.update(overrides)
    return create_app(overrides=config)


def _envelope(rows):
    content = jsonlib.dumps({'rows': rows}, ensure_ascii=False)
    return {'choices': [{'message': {'content': content}}]}


@pytest.fixture()
def app(tmp_path):
    return _app(tmp_path)


# --- Значения по умолчанию и fallback на окружение -------------------------

def test_defaults(tmp_path):
    app = _app(tmp_path)
    with app.app_context():
        assert ai_service.ai_enabled() is False
        assert ai_service.get_ai_settings() == {
            'enabled': False,
            'api_key': '',
            'base_url': 'https://openrouter.ai/api/v1',
            'model': 'google/gemini-3.8-flash',
            'timeout': 45,
            'max_pages': 10,
        }


def test_env_fallback(tmp_path):
    app = _app(
        tmp_path,
        AI_API_KEY='env-key',
        AI_BASE_URL='https://env.test/v1',
        AI_MODEL='env/model',
        AI_TIMEOUT=7,
        AI_MAX_PAGES=3,
    )
    with app.app_context():
        assert ai_service.ai_enabled() is True
        assert ai_service.get_ai_settings() == {
            'enabled': True,
            'api_key': 'env-key',
            'base_url': 'https://env.test/v1',
            'model': 'env/model',
            'timeout': 7,
            'max_pages': 3,
        }


def test_db_overrides_env(tmp_path):
    app = _app(
        tmp_path,
        AI_API_KEY='env-key',
        AI_MODEL='env/model',
        AI_BASE_URL='https://env.test/v1',
    )
    with app.app_context():
        ai_service.set_ai_settings(
            api_key='db-key',
            model='db/model',
            base_url='https://db.test/v1',
            timeout=9,
            max_pages=4,
        )
        current = ai_service.get_ai_settings()
    assert current['api_key'] == 'db-key'
    assert current['model'] == 'db/model'
    assert current['base_url'] == 'https://db.test/v1'
    assert current['timeout'] == 9
    assert current['max_pages'] == 4


# --- Включение и выключение ------------------------------------------------

def test_enable_disable(tmp_path):
    app = _app(tmp_path, AI_API_KEY='env-key')
    with app.app_context():
        assert ai_service.ai_enabled() is True
        ai_service.set_ai_settings(enabled=False)
        assert ai_service.ai_enabled() is False
        ai_service.set_ai_settings(enabled=True)
        assert ai_service.ai_enabled() is True


def test_enabled_without_key_disables_extractor(tmp_path):
    app = _app(tmp_path, AI_API_KEY='')
    with app.app_context():
        ai_service.set_ai_settings(enabled=True)
        assert ai_service.ai_enabled() is True
        assert is_ai_enabled() is False
        with pytest.raises(AIDisabled):
            extractor_module.extract_from_text('Мыло', [])


def test_extractor_disabled_in_db_overrides_env(tmp_path):
    app = _app(tmp_path, AI_API_KEY='env-key')
    with app.app_context():
        ai_service.set_ai_settings(enabled=False)
        assert is_ai_enabled() is False
        with pytest.raises(AIDisabled):
            extractor_module.extract_from_text('Мыло', [])


# --- Сохранение и очистка ключа --------------------------------------------

def test_save_and_clear_key(tmp_path):
    app = _app(tmp_path)
    secret = 'sk-super-secret-key-9876'
    with app.app_context():
        result = ai_service.set_ai_settings(
            api_key=secret,
            model='test/model',
            base_url='https://example.test/v1',
            timeout=30,
            max_pages=5,
        )
        assert result['changed'] is True
        current = ai_service.get_ai_settings()
        assert current['api_key'] == secret
        assert current['model'] == 'test/model'
        assert current['base_url'] == 'https://example.test/v1'
        assert current['timeout'] == 30
        assert current['max_pages'] == 5

        result = ai_service.set_ai_settings(api_key='')
        assert result['changed'] is True
        assert ai_service.get_ai_settings()['api_key'] == ''


def test_clear_key_overrides_env(tmp_path):
    app = _app(tmp_path, AI_API_KEY='env-key')
    with app.app_context():
        ai_service.set_ai_settings(api_key='')
        assert ai_service.get_ai_settings()['api_key'] == ''
        assert is_ai_enabled() is False


def test_only_changed_keys_written(tmp_path):
    app = _app(tmp_path)
    with app.app_context():
        ai_service.set_ai_settings(enabled=True)
        ai_service.set_ai_settings(model='other/model')
        engine = get_engine(app)
        with engine.connect() as conn:
            assert settings_data.get_setting(
                conn, ai_service.AI_ENABLED_KEY) == '1'
            assert settings_data.get_setting(
                conn, ai_service.AI_MODEL_KEY) == 'other/model'
            assert settings_data.get_setting(
                conn, ai_service.AI_API_KEY_KEY) is None
            assert settings_data.get_setting(
                conn, ai_service.AI_TIMEOUT_KEY) is None


# --- Валидация -------------------------------------------------------------

@pytest.mark.parametrize('value', [0, -1, '0', '-5', 'abc', '', '1.5', True])
def test_invalid_timeout_rejected(app, value):
    with app.app_context():
        with pytest.raises(ValueError):
            ai_service.set_ai_settings(timeout=value)
        assert ai_service.get_ai_settings()['timeout'] == 45


@pytest.mark.parametrize('value', [0, -1, '0', '-5', 'abc', '', '1.5', True])
def test_invalid_max_pages_rejected(app, value):
    with app.app_context():
        with pytest.raises(ValueError):
            ai_service.set_ai_settings(max_pages=value)
        assert ai_service.get_ai_settings()['max_pages'] == 10


def test_empty_model_and_base_url_rejected(app):
    with app.app_context():
        with pytest.raises(ValueError):
            ai_service.set_ai_settings(model='   ')
        with pytest.raises(ValueError):
            ai_service.set_ai_settings(base_url='')


@pytest.mark.parametrize('value', ['ключ', 'key with space', 'key\tvalue'])
def test_invalid_api_key_rejected(app, value):
    with app.app_context():
        with pytest.raises(ValueError) as exc_info:
            ai_service.set_ai_settings(api_key=value)
        assert 'латинских букв' in str(exc_info.value)
        assert ai_service.get_ai_settings()['api_key'] == ''


# --- Маска ключа -----------------------------------------------------------

@pytest.mark.parametrize(
    'key,expected',
    [
        ('12345678', '••••5678'),
        ('sk-or-v1-abcdefgh', '••••efgh'),
        ('1234567', '••••'),
        ('', '••••'),
        (None, '••••'),
    ],
)
def test_mask_key(key, expected):
    assert ai_service.mask_key(key) == expected


# --- Проверка связи --------------------------------------------------------

def test_connection_empty_key():
    called = []

    def transport(*args):
        called.append(args)
        return 200, {}

    ok, message = ai_service.test_connection(
        {'api_key': ''}, transport=transport,
    )
    assert ok is False
    assert message == 'Ключ не задан'
    assert called == []


def test_connection_non_ascii_key():
    ok, message = ai_service.test_connection(
        {'api_key': 'ошибка'},
        transport=lambda *args: (200, {}),
    )
    assert ok is False
    assert 'вставьте сам ключ' in message


def test_connection_success_with_transport():
    captured = {}

    def transport(url, headers, payload, timeout):
        captured.update(
            url=url, headers=headers, payload=payload, timeout=timeout,
        )
        return 200, {'choices': [{'message': {'content': 'pong'}}]}

    ok, message = ai_service.test_connection(
        {
            'api_key': 'sk-test-key',
            'base_url': 'https://example.test/v1/',
            'model': 'test/model',
            'timeout': 45,
        },
        transport=transport,
    )

    assert (ok, message) == (True, 'Связь есть')
    assert captured['url'] == 'https://example.test/v1/chat/completions'
    assert captured['headers']['Authorization'] == 'Bearer sk-test-key'
    assert captured['payload'] == {
        'model': 'test/model',
        'messages': [{'role': 'user', 'content': 'ping'}],
        'max_tokens': 1,
    }
    assert captured['timeout'] == 15


@pytest.mark.parametrize('status', [401, 403])
def test_connection_auth_error(status):
    ok, message = ai_service.test_connection(
        {'api_key': 'sk-test-key'},
        transport=lambda *args: (status, None),
    )
    assert ok is False
    assert str(status) in message


def test_connection_model_not_found():
    ok, message = ai_service.test_connection(
        {'api_key': 'sk-test-key'},
        transport=lambda *args: (404, None),
    )
    assert ok is False
    assert 'Модель не найдена или недоступна (404)' in message


def test_connection_rate_limit_and_server_error():
    ok, message = ai_service.test_connection(
        {'api_key': 'sk-test-key'},
        transport=lambda *args: (429, None),
    )
    assert ok is False
    assert '429' in message

    ok, message = ai_service.test_connection(
        {'api_key': 'sk-test-key'},
        transport=lambda *args: (503, None),
    )
    assert ok is False
    assert '503' in message


def test_connection_timeout():
    def transport(*args):
        raise httpx.TimeoutException('too slow')

    ok, message = ai_service.test_connection(
        {'api_key': 'sk-test-key'}, transport=transport,
    )
    assert ok is False
    assert 'время' in message.lower()


def test_connection_network_error():
    def transport(*args):
        raise httpx.ConnectError('boom')

    ok, message = ai_service.test_connection(
        {'api_key': 'sk-test-key'}, transport=transport,
    )
    assert ok is False
    assert 'сети' in message.lower() or 'связи' in message.lower()


def test_connection_non_json():
    def transport(*args):
        raise ValueError('non-json')

    ok, message = ai_service.test_connection(
        {'api_key': 'sk-test-key'}, transport=transport,
    )
    assert ok is False
    assert 'не-JSON' in message

    ok, message = ai_service.test_connection(
        {'api_key': 'sk-test-key'},
        transport=lambda *args: (200, None),
    )
    assert ok is False
    assert 'не-JSON' in message


def test_connection_uses_saved_settings(app):
    with app.app_context():
        ai_service.set_ai_settings(
            api_key='sk-saved-key',
            base_url='https://saved.test/v1',
            model='saved/model',
        )
        captured = {}

        def transport(url, headers, payload, timeout):
            captured.update(url=url, payload=payload)
            return 200, {'choices': []}

        ok, message = ai_service.test_connection(transport=transport)

    assert (ok, message) == (True, 'Связь есть')
    assert captured['url'] == 'https://saved.test/v1/chat/completions'
    assert captured['payload']['model'] == 'saved/model'


# --- Страница настроек -----------------------------------------------------

def test_settings_page_renders_and_masks_key(app):
    with app.app_context():
        ai_service.set_ai_settings(api_key='sk-super-secret-1234')
    client = app.test_client()

    response = client.get('/settings')

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert 'Настройки' in body
    assert 'Каталог' in body
    assert 'ИИ-модуль' in body
    assert '/admin/catalog' in body
    assert 'sk-super-secret-1234' not in body
    assert '••••1234' in body


def test_ai_save_and_clear_routes(app):
    client = app.test_client()

    response = client.post('/settings/ai/save', data={
        'enabled': ['0', '1'],
        'api_key': 'sk-super-secret-1234',
        'model': 'test/model',
        'base_url': 'https://example.test/v1',
        'timeout': '30',
        'max_pages': '5',
    })
    assert response.status_code == 302
    with app.app_context():
        current = ai_service.get_ai_settings()
    assert current['enabled'] is True
    assert current['api_key'] == 'sk-super-secret-1234'
    assert current['model'] == 'test/model'
    assert current['base_url'] == 'https://example.test/v1'
    assert current['timeout'] == 30
    assert current['max_pages'] == 5

    response = client.post('/settings/ai/save', data={'clear_api_key': '1'})
    assert response.status_code == 302
    with app.app_context():
        assert ai_service.get_ai_settings()['api_key'] == ''


def test_ai_save_validation_error(app):
    client = app.test_client()

    response = client.post(
        '/settings/ai/save',
        data={
            'enabled': '0',
            'api_key': '',
            'model': 'test/model',
            'base_url': 'https://example.test/v1',
            'timeout': '0',
            'max_pages': '5',
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert 'целым числом не меньше 1' in response.get_data(as_text=True)


def test_ai_test_route(app, monkeypatch):
    with app.app_context():
        ai_service.set_ai_settings(api_key='sk-test-key')
    monkeypatch.setattr(
        ai_service, 'test_connection',
        lambda: (True, 'Связь есть'),
    )
    client = app.test_client()

    response = client.post('/settings/ai/test', follow_redirects=True)

    assert response.status_code == 200
    assert 'Связь есть' in response.get_data(as_text=True)


# --- Каталог на странице настроек ------------------------------------------

def test_catalog_add(app):
    client = app.test_client()

    response = client.post('/settings/catalog/add', data={
        'barcode': '2000000000015',
        'name': 'Мыло 500 мл',
        'group_name': 'Бытовая химия',
        'subgroup_name': 'Мыло',
        'packing': '500 мл',
        'address': 'a1',
    })

    assert response.status_code == 302
    with get_engine(app).connect() as conn:
        product = products_repo.get_by_barcode(conn, '2000000000015')
        assert product is not None
        assert product.name == 'Мыло 500 мл'
        assert product.group_name == 'Бытовая химия'
        assert product.subgroup_name == 'Мыло'
        assert product.packing == '500 мл'
        location = locations_repo.get_by_id(conn, product.location_id)
    assert location.code == 'A1'


def test_catalog_add_duplicate_barcode(app):
    client = app.test_client()
    data = {'barcode': '2000000000015', 'name': 'Мыло'}
    client.post('/settings/catalog/add', data=data)

    response = client.post(
        '/settings/catalog/add', data=data, follow_redirects=True,
    )

    assert response.status_code == 200
    assert 'уже есть в каталоге' in response.get_data(as_text=True)
    with get_engine(app).connect() as conn:
        assert products_repo.count(conn) == 1


def test_catalog_add_invalid_barcode(app):
    client = app.test_client()

    response = client.post(
        '/settings/catalog/add',
        data={'barcode': '123', 'name': 'Мыло'},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert 'корректный ШК' in response.get_data(as_text=True)
    with get_engine(app).connect() as conn:
        assert products_repo.count(conn) == 0


def test_catalog_add_invalid_address(app):
    client = app.test_client()

    response = client.post(
        '/settings/catalog/add',
        data={
            'barcode': '2000000000015',
            'name': 'Мыло',
            'address': '1A',
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert 'Некорректный адрес' in response.get_data(as_text=True)
    with get_engine(app).connect() as conn:
        assert products_repo.count(conn) == 0


def test_catalog_search(app):
    with transaction(get_engine(app)) as conn:
        products_repo.insert_product(
            conn, barcode='2000000000015', name='Мыло 500 мл')
        products_repo.insert_product(
            conn, barcode='2000000000022', name='Гель 1 л')
    client = app.test_client()

    body = client.get('/settings?search=гель').get_data(as_text=True)

    assert 'Гель 1 л' in body
    assert 'Мыло 500 мл' not in body


def test_catalog_delete(app):
    with transaction(get_engine(app)) as conn:
        product_id = products_repo.insert_product(
            conn, barcode='2000000000015', name='Мыло')
    client = app.test_client()

    response = client.post(f'/settings/catalog/{product_id}/delete')

    assert response.status_code == 302
    with get_engine(app).connect() as conn:
        assert products_repo.get_by_id(conn, product_id) is None


def test_catalog_delete_forbidden_when_used_in_order(app):
    with transaction(get_engine(app)) as conn:
        product_id = products_repo.insert_product(
            conn, barcode='2000000000015', name='Мыло')
        order_id = orders_repo.insert_order(
            conn, number='261217-0001', created_at='2026-12-17 10:00:00',
        )
        order_items_repo.insert_items(conn, order_id, [{
            'line_no': 1,
            'product_id': product_id,
            'match_method': 'barcode',
            'ordered_qty': 1,
        }])
    client = app.test_client()

    response = client.post(
        f'/settings/catalog/{product_id}/delete', follow_redirects=True,
    )

    assert response.status_code == 200
    assert 'используется в заявках' in response.get_data(as_text=True)
    with get_engine(app).connect() as conn:
        assert products_repo.get_by_id(conn, product_id) is not None


# --- Экстрактор берёт настройки из БД --------------------------------------

def test_extractor_uses_db_settings(tmp_path, monkeypatch):
    app = _app(
        tmp_path,
        AI_API_KEY='env-key',
        AI_BASE_URL='https://env.test/v1',
        AI_MODEL='env/model',
        AI_TIMEOUT=5,
        AI_MAX_PAGES=2,
    )
    captured = {}

    def fake_post(self, url, headers=None, json=None, **kwargs):
        captured['url'] = url
        captured['headers'] = headers
        captured['json'] = json
        return httpx.Response(200, json=_envelope([]))

    monkeypatch.setattr(httpx.Client, 'post', fake_post)
    with app.app_context():
        ai_service.set_ai_settings(
            enabled=True,
            api_key='db-key',
            model='db/model',
            base_url='https://db.test/v1',
            timeout=9,
            max_pages=4,
        )
        extractor_module.extract_from_text('Мыло', [])

    assert captured['url'] == 'https://db.test/v1/chat/completions'
    assert captured['headers']['Authorization'] == 'Bearer db-key'
    assert captured['json']['model'] == 'db/model'

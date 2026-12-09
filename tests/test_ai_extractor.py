"""Тесты AI-экстрактора без реальных сетевых вызовов."""
import json

import httpx
import pypdfium2 as pdfium
import pytest
from PIL import Image
from app import create_app
from app.ai import extractor as extractor_module
from app.ai.extractor import (
    AIDisabled,
    AIHttpError,
    AIResponseError,
    AITimeout,
    extract_from_image,
    extract_from_pdf,
    extract_from_text,
    is_ai_enabled,
)
from app.ai.prompt import ROW_KEYS

CATALOG = [
    ('4813518000013', 'Мыло жидкое'),
    ('4813518000020', 'Гель для душа'),
]
VALID = '4813518000013'
INVALID = '4813518000014'


def _app(tmp_path, **overrides):
    config = {
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'lite.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads'),
        'LOG_FILE': str(tmp_path / 'app.log'),
        'AI_API_KEY': 'test-key',
        'AI_BASE_URL': 'https://example.test/api/v1',
        'AI_MODEL': 'test/model',
        'AI_TIMEOUT': 5,
        'AI_MAX_PAGES': 2,
    }
    config.update(overrides)
    return create_app(overrides=config)


def _envelope(rows):
    content = json.dumps({'rows': rows}, ensure_ascii=False)
    return {'choices': [{'message': {'content': content}}]}


def _envelope_content(content):
    return {'choices': [{'message': {'content': content}}]}


@pytest.fixture
def app(tmp_path):
    return _app(tmp_path)


def test_is_ai_enabled_without_context():
    assert is_ai_enabled() is False


def test_is_ai_enabled_with_key(app):
    with app.app_context():
        assert is_ai_enabled() is True


def test_is_ai_enabled_empty_key(tmp_path):
    app = _app(tmp_path, AI_API_KEY='')
    with app.app_context():
        assert is_ai_enabled() is False


def test_extract_disabled_raises(tmp_path):
    app = _app(tmp_path, AI_API_KEY='')
    with app.app_context(), pytest.raises(AIDisabled):
        extract_from_text('Мыло 2 кор', CATALOG)


def test_extract_from_text_success(app, monkeypatch):
    rows = [{
        'raw_barcode': VALID,
        'raw_name': 'Мыло жидкое',
        'raw_qty': '2',
        'raw_unit': 'кор',
        'suggested_barcode': None,
        'ai_note': None,
    }]
    captured = {}

    def fake_post(payload, *, engine=None):
        captured['payload'] = payload
        return _envelope(rows)

    monkeypatch.setattr(extractor_module, '_post_json', fake_post)

    with app.app_context():
        result = extract_from_text('Мыло жидкое 2 кор', CATALOG)

    assert result == rows
    payload = captured['payload']
    assert payload['model'] == 'test/model'
    assert payload['response_format'] == {'type': 'json_object'}
    assert payload['messages'][0]['role'] == 'system'
    assert 'JSON' in payload['messages'][0]['content']
    assert '4813518000013\tМыло жидкое' in payload['messages'][1]['content']


def test_extract_from_text_broken_json(app, monkeypatch):
    monkeypatch.setattr(
        extractor_module, '_post_json',
        lambda payload, *, engine=None: _envelope_content('not json'),
    )
    with app.app_context(), pytest.raises(AIResponseError):
        extract_from_text('Мыло', CATALOG)


def test_extract_from_text_schema_error(app, monkeypatch):
    monkeypatch.setattr(
        extractor_module, '_post_json',
        lambda payload, *, engine=None: _envelope_content('{"items": []}'),
    )
    with app.app_context(), pytest.raises(AIResponseError):
        extract_from_text('Мыло', CATALOG)


def test_extract_from_text_timeout(app, monkeypatch):
    def fake_post(self, *args, **kwargs):
        raise httpx.TimeoutException('timeout')

    monkeypatch.setattr(httpx.Client, 'post', fake_post)
    with app.app_context(), pytest.raises(AITimeout):
        extract_from_text('Мыло', CATALOG)


def test_extract_from_text_http_429(app, monkeypatch):
    def fake_post(self, *args, **kwargs):
        return httpx.Response(429, json={'error': 'rate'})

    monkeypatch.setattr(httpx.Client, 'post', fake_post)
    with app.app_context(), pytest.raises(AIHttpError):
        extract_from_text('Мыло', CATALOG)


def test_extract_from_text_http_500(app, monkeypatch):
    def fake_post(self, *args, **kwargs):
        return httpx.Response(503, json={})

    monkeypatch.setattr(httpx.Client, 'post', fake_post)
    with app.app_context(), pytest.raises(AIHttpError):
        extract_from_text('Мыло', CATALOG)


def test_post_json_sends_auth_and_parses(app, monkeypatch):
    rows = [{'raw_name': 'Мыло'}]
    captured = {}

    def fake_post(self, url, headers=None, json=None, **kwargs):
        captured['url'] = url
        captured['headers'] = headers
        captured['json'] = json
        return httpx.Response(200, json=_envelope(rows))

    monkeypatch.setattr(httpx.Client, 'post', fake_post)
    with app.app_context():
        result = extract_from_text('Мыло', CATALOG)

    assert captured['url'] == 'https://example.test/api/v1/chat/completions'
    assert captured['headers']['Authorization'] == 'Bearer test-key'
    assert captured['json']['model'] == 'test/model'
    assert result[0]['raw_name'] == 'Мыло'
    assert result[0]['raw_barcode'] is None


def test_engine_override_is_used(app):
    calls = {}

    def engine(url, headers, payload, timeout):
        calls.update(url=url, headers=headers, payload=payload, timeout=timeout)
        return _envelope([{'raw_name': 'Мыло'}])

    with app.app_context():
        result = extract_from_text('Мыло', CATALOG, engine=engine)

    assert result[0]['raw_name'] == 'Мыло'
    assert calls['url'] == 'https://example.test/api/v1/chat/completions'
    assert calls['timeout'] == 5


def test_normalization_drops_extra_and_fills_missing(app, monkeypatch):
    rows = [{
        'raw_name': 'Гель',
        'extra_key': 'ignore me',
        'raw_qty': 2,
    }]
    monkeypatch.setattr(
        extractor_module, '_post_json',
        lambda payload, *, engine=None: _envelope(rows),
    )
    with app.app_context():
        result = extract_from_text('Гель 2', CATALOG)

    assert set(result[0]) == set(ROW_KEYS)
    assert result[0]['raw_name'] == 'Гель'
    assert result[0]['raw_qty'] == '2'
    assert result[0]['raw_barcode'] is None
    assert result[0]['raw_unit'] is None
    assert result[0]['suggested_barcode'] is None
    assert result[0]['ai_note'] is None


def test_invalid_suggested_barcode_gets_note(app, monkeypatch):
    rows = [{'raw_name': 'Мыло', 'suggested_barcode': INVALID}]
    monkeypatch.setattr(
        extractor_module, '_post_json',
        lambda payload, *, engine=None: _envelope(rows),
    )
    with app.app_context():
        result = extract_from_text('Мыло', CATALOG)

    assert result[0]['suggested_barcode'] == INVALID
    note = result[0]['ai_note']
    assert note is not None
    assert 'EAN-13' in note


def test_valid_suggested_barcode_is_normalized(app, monkeypatch):
    rows = [{'raw_name': 'Мыло', 'suggested_barcode': '481 3518 000013'}]
    monkeypatch.setattr(
        extractor_module, '_post_json',
        lambda payload, *, engine=None: _envelope(rows),
    )
    with app.app_context():
        result = extract_from_text('Мыло', CATALOG)

    assert result[0]['suggested_barcode'] == VALID
    assert result[0]['ai_note'] is None


def test_extract_from_image_sends_data_uri(app, monkeypatch, tmp_path):
    image_path = tmp_path / 'order.png'
    Image.new('RGB', (120, 80), 'white').save(image_path)
    captured = {}

    def fake_post(payload, *, engine=None):
        captured['payload'] = payload
        return _envelope([{'raw_name': 'Мыло'}])

    monkeypatch.setattr(extractor_module, '_post_json', fake_post)
    with app.app_context():
        result = extract_from_image(image_path, CATALOG)

    assert result[0]['raw_name'] == 'Мыло'
    content = captured['payload']['messages'][1]['content']
    image_parts = [part for part in content if part.get('type') == 'image_url']
    assert len(image_parts) == 1
    assert image_parts[0]['image_url']['url'].startswith(
        'data:image/jpeg;base64,'
    )


def test_extract_from_pdf_notes_page_limit(app, monkeypatch, tmp_path):
    pdf_path = tmp_path / 'scan.pdf'
    document = pdfium.PdfDocument.new()
    try:
        for _ in range(3):
            document.new_page(200, 200)
        document.save(str(pdf_path))
    finally:
        document.close()

    captured = {}

    def fake_post(payload, *, engine=None):
        captured['payload'] = payload
        return _envelope([{'raw_name': 'Мыло'}])

    monkeypatch.setattr(extractor_module, '_post_json', fake_post)
    with app.app_context():
        result = extract_from_pdf(pdf_path, CATALOG)

    note = result[0]['ai_note']
    assert note is not None
    assert 'обработаны первые 2 страниц' in note
    content = captured['payload']['messages'][1]['content']
    image_parts = [part for part in content if part.get('type') == 'image_url']
    assert len(image_parts) == 2


def test_extract_from_text_empty_returns_empty(app, monkeypatch):
    def fail(payload, *, engine=None):
        raise AssertionError('модель не должна вызываться для пустого текста')

    monkeypatch.setattr(extractor_module, '_post_json', fail)
    with app.app_context():
        assert extract_from_text('   ', CATALOG) == []


def test_catalog_is_limited(app, monkeypatch):
    captured = {}

    def fake_post(payload, *, engine=None):
        captured['payload'] = payload
        return _envelope([])

    monkeypatch.setattr(extractor_module, '_post_json', fake_post)
    big_catalog = [(str(1000000000000 + i), f'Товар {i}') for i in range(700)]
    with app.app_context():
        extract_from_text('текст', big_catalog)

    user_text = captured['payload']['messages'][1]['content']
    assert user_text.count('\t') == 600

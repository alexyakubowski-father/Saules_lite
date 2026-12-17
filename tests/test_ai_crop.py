"""Выделение области таблицы для сканов и фото.

Проверяются чистые функции обрезки/закрашивания, экран выделения,
отправка в ИИ только выделенной области, создание заявки с нужным
`source_type` и сохранение полей формы при отказах.
"""
import base64
import io
import json
import re
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app import create_app
from app.ai import extractor as extractor_module
from app.ai.crop import (
    CropError,
    crop_image,
    normalize_rect,
    paint_strips,
    resolve_rect,
)
from app.ai.extractor import AITimeout
from app.data import orders as orders_repo
from app.data import products as products_repo
from app.data.db import get_engine, transaction
from app.services import ai_settings as ai_service

SOURCES = Path(__file__).resolve().parents[1] / 'tests' / 'fixtures' / 'sources'
VALID_BARCODE = '4813518000013'


def _make_app(tmp_path, *, ai=True):
    overrides = {
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'lite.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads'),
        'LOG_FILE': str(tmp_path / 'app.log'),
        'AI_MAX_PAGES': 2,
        'AI_API_KEY': 'test-key' if ai else '',
    }
    return create_app(overrides=overrides)


def _set_ai_enabled(app, enabled):
    with app.app_context():
        ai_service.set_ai_settings(
            enabled=enabled, engine=get_engine(app),
        )


def _seed_product(app, barcode, name):
    with transaction(get_engine(app)) as conn:
        _, product_id = products_repo.insert_or_update(
            conn, barcode=barcode, name=name)
    return product_id


def _png_bytes(width=400, height=300, color='white'):
    stream = BytesIO()
    Image.new('RGB', (width, height), color).save(stream, format='PNG')
    return stream.getvalue()


def _table_image_bytes():
    """Изображение с красной шапкой сверху и синей таблицей снизу справа."""
    image = Image.new('RGB', (400, 300), 'white')
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 399, 59), fill=(255, 0, 0))
    draw.rectangle((200, 150, 399, 299), fill=(0, 0, 255))
    stream = BytesIO()
    image.save(stream, format='PNG')
    return stream.getvalue()


def _pdf_bytes(pages=2):
    images = [Image.new('RGB', (300, 400), 'white') for _ in range(pages)]
    stream = BytesIO()
    images[0].save(
        stream, format='PDF', resolution=72.0,
        save_all=True, append_images=images[1:],
    )
    return stream.getvalue()


def _upload(client, content, filename, *,
            client_name='ООО Ромашка',
            shipment_date='2026-12-10',
            address='ул. Мира, 1',
            note='Тестовое примечание'):
    return client.post(
        '/order/upload',
        data={
            'client_name': client_name,
            'shipment_date': shipment_date,
            'address': address,
            'note': note,
            'file': (BytesIO(content), filename),
        },
        content_type='multipart/form-data',
    )


def _crop(client, upload_id, selection, *,
          client_name='ООО Ромашка',
          shipment_date='2026-12-10',
          address='ул. Мира, 1',
          note='Тестовое примечание'):
    data = {
        'upload_id': upload_id,
        'client_name': client_name,
        'shipment_date': shipment_date,
        'address': address,
        'note': note,
    }
    if selection is not None:
        data['selection'] = (
            selection if isinstance(selection, str)
            else json.dumps(selection, ensure_ascii=False)
        )
    return client.post('/order/crop', data=data)


def _html(response):
    return response.get_data(as_text=True)


def _upload_id(html):
    match = re.search(r'name="upload_id"\s+value="([0-9a-f]{32})"', html)
    assert match, 'на странице выделения нет upload_id'
    return match.group(1)


def _orders(app):
    with get_engine(app).connect() as conn:
        return orders_repo.list_orders(conn)


def _items(app, order_id):
    from app.data import order_items as order_items_repo
    with get_engine(app).connect() as conn:
        return order_items_repo.list_items(conn, order_id)


def _envelope(rows):
    content = json.dumps({'rows': rows}, ensure_ascii=False)
    return {'choices': [{'message': {'content': content}}]}


def _mock_ai(monkeypatch, rows, captured=None):
    def fake_post(payload, *, engine=None):
        if captured is not None:
            captured['payload'] = payload
        return _envelope(rows)

    monkeypatch.setattr(extractor_module, '_post_json', fake_post)


def _ai_row(barcode, name, qty='1', unit='шт', suggested=None):
    return {
        'raw_barcode': barcode,
        'raw_name': name,
        'raw_qty': qty,
        'raw_unit': unit,
        'suggested_barcode': suggested,
        'ai_note': None,
    }


def _images_from_payload(payload):
    content = payload['messages'][1]['content']
    images = []
    for part in content:
        if not isinstance(part, dict) or part.get('type') != 'image_url':
            continue
        url = part['image_url']['url']
        prefix = 'data:image/jpeg;base64,'
        assert url.startswith(prefix)
        data = base64.b64decode(url[len(prefix):])
        images.append(Image.open(io.BytesIO(data)).convert('RGB'))
    return images


def _close(pixel, expected, tolerance=35):
    return all(
        abs(actual - target) <= tolerance
        for actual, target in zip(pixel, expected)
    )


# --- чистые функции обрезки и закрашивания ---------------------------------

def test_normalize_rect_valid_and_clamped():
    assert normalize_rect(
        {'x': 0.1, 'y': 0.2, 'w': 0.5, 'h': 0.4}
    ) == pytest.approx((0.1, 0.2, 0.5, 0.4))
    assert normalize_rect(
        {'x': -0.5, 'y': -0.5, 'w': 2.0, 'h': 2.0}
    ) == pytest.approx((0.0, 0.0, 1.0, 1.0))
    assert normalize_rect(
        {'x0': 0.2, 'y0': 0.3, 'x1': 0.8, 'y1': 0.9}
    ) == pytest.approx((0.2, 0.3, 0.6, 0.6))
    assert normalize_rect(
        (0.1, 0.1, 0.2, 0.2)
    ) == pytest.approx((0.1, 0.1, 0.2, 0.2))


@pytest.mark.parametrize('rect', [
    None,
    {},
    {'x': 0, 'y': 0, 'w': 0, 'h': 1},
    {'x': 0, 'y': 0, 'w': 1, 'h': -1},
    {'x': 'bad', 'y': 0, 'w': 1, 'h': 1},
    {'x': float('nan'), 'y': 0, 'w': 1, 'h': 1},
    {'x': 2, 'y': 2, 'w': 1, 'h': 1},
    {'x0': 0.5, 'y0': 0.5, 'x1': 0.5, 'y1': 0.8},
])
def test_normalize_rect_invalid(rect):
    assert normalize_rect(rect) is None


def test_resolve_rect_pixels():
    assert resolve_rect(
        {'x': 0.25, 'y': 0.5, 'w': 0.5, 'h': 0.25}, 400, 200,
    ) == (100, 100, 300, 150)
    assert resolve_rect({'x': 0, 'y': 0, 'w': 0, 'h': 1}, 400, 200) is None
    assert resolve_rect({'x': 0, 'y': 0, 'w': 1, 'h': 1}, 0, 200) is None


def test_crop_image_size_and_content():
    image = Image.new('RGB', (400, 300), 'white')
    ImageDraw.Draw(image).rectangle((200, 150, 399, 299), fill=(0, 0, 255))

    cropped = crop_image(image, {'x': 0.5, 'y': 0.5, 'w': 0.5, 'h': 0.5})

    assert cropped.size == (200, 150)
    assert cropped.getpixel((10, 10)) == (0, 0, 255)
    # Исходное изображение не изменилось.
    assert image.size == (400, 300)
    assert image.getpixel((10, 10)) == (255, 255, 255)


def test_crop_image_paints_strips():
    image = Image.new('RGB', (100, 100), 'white')

    cropped = crop_image(
        image, {'x': 0, 'y': 0, 'w': 1, 'h': 1}, [{'x': 0.2, 'w': 0.3}],
    )

    assert cropped.size == (100, 100)
    assert cropped.getpixel((10, 50)) == (255, 255, 255)
    assert cropped.getpixel((25, 0)) == (0, 0, 0)
    assert cropped.getpixel((25, 99)) == (0, 0, 0)
    assert cropped.getpixel((60, 50)) == (255, 255, 255)
    # Исходник не закрашен.
    assert image.getpixel((25, 50)) == (255, 255, 255)


def test_crop_image_accepts_normalized_strip_tuples():
    image = Image.new('RGB', (100, 100), 'white')

    cropped = crop_image(
        image, (0.0, 0.0, 1.0, 1.0), [(0.2, 0.3)],
    )

    assert cropped.getpixel((25, 50)) == (0, 0, 0)
    assert cropped.getpixel((10, 50)) == (255, 255, 255)


def test_paint_strips_ignores_invalid_and_clamps():
    image = Image.new('RGB', (100, 50), 'white')

    result = paint_strips(image, [
        {'x': -0.5, 'w': 0.7},
        {'x': 0.9, 'w': 0.5},
        {'x': 'bad', 'w': 0.1},
        {'x': 0.5, 'w': 0},
        'not-a-dict',
    ])

    assert result.getpixel((5, 10)) == (0, 0, 0)
    assert result.getpixel((25, 10)) == (255, 255, 255)
    assert result.getpixel((95, 10)) == (0, 0, 0)
    assert result.getpixel((50, 10)) == (255, 255, 255)


def test_crop_image_empty_selection_raises():
    image = Image.new('RGB', (100, 100), 'white')
    with pytest.raises(CropError):
        crop_image(image, None)
    with pytest.raises(CropError):
        crop_image(image, {'x': 0, 'y': 0, 'w': 0, 'h': 0})
    with pytest.raises(CropError):
        crop_image(image, {'x': 2, 'y': 2, 'w': 1, 'h': 1})


# --- экран выделения и предпросмотр ----------------------------------------

def test_image_upload_opens_crop_screen(tmp_path, monkeypatch):
    app = _make_app(tmp_path, ai=True)
    client = app.test_client()

    def fail_post(payload, *, engine=None):
        raise AssertionError('на этапе загрузки ИИ не вызывается')

    monkeypatch.setattr(extractor_module, '_post_json', fail_post)

    response = _upload(
        client, _png_bytes(), 'photo.png', note='Фото заказа',
    )

    assert response.status_code == 200
    html = _html(response)
    assert 'Выделите область таблицы' in html
    assert 'photo.png' in html
    assert 'ООО Ромашка' in html
    assert 'name="selection"' in html
    assert 'value="2026-12-10"' in html
    assert 'value="ул. Мира, 1"' in html
    assert 'Фото заказа' in html
    upload_id = _upload_id(html)
    assert f'/order/crop/{upload_id}/preview' in html
    assert _orders(app) == []


def test_image_preview_returns_jpeg(tmp_path):
    app = _make_app(tmp_path, ai=True)
    client = app.test_client()

    uploaded = _upload(client, _png_bytes(), 'photo.png')
    upload_id = _upload_id(_html(uploaded))

    preview = client.get(f'/order/crop/{upload_id}/preview?page=0')
    assert preview.status_code == 200
    assert preview.mimetype == 'image/jpeg'
    image = Image.open(io.BytesIO(preview.data))
    assert image.size == (400, 300)
    assert client.get(
        f'/order/crop/{upload_id}/preview?page=1'
    ).status_code == 404


# --- отказ без выделения ----------------------------------------------------

@pytest.mark.parametrize('selection', [
    None,
    'not-json',
    {'pages': []},
    {'pages': [{'page': 0, 'rect': {'x': 'bad', 'y': 0, 'w': 1, 'h': 1}}]},
    {'pages': [{'page': 0, 'rect': {'x': 0, 'y': 0, 'w': 0, 'h': 1}}]},
    {'pages': [{'page': 0, 'rect': {'x': 2, 'y': 2, 'w': 1, 'h': 1}}]},
])
def test_image_without_selection_not_sent(tmp_path, monkeypatch, selection):
    app = _make_app(tmp_path, ai=True)
    client = app.test_client()
    uploaded = _upload(
        client, _png_bytes(), 'photo.png', note='Важное примечание',
    )
    upload_id = _upload_id(_html(uploaded))

    def fail_post(payload, *, engine=None):
        raise AssertionError('без выделения ИИ не вызывается')

    monkeypatch.setattr(extractor_module, '_post_json', fail_post)

    response = _crop(client, upload_id, selection, note='Важное примечание')

    assert response.status_code == 200
    html = _html(response)
    assert 'Выделите область таблицы' in html
    assert 'ООО Ромашка' in html
    assert 'value="2026-12-10"' in html
    assert 'value="ул. Мира, 1"' in html
    assert 'Важное примечание' in html
    assert _orders(app) == []


# --- успешная обработка изображения ----------------------------------------

def test_image_crop_sends_only_selected_area_and_creates_order(
    tmp_path, monkeypatch,
):
    app = _make_app(tmp_path, ai=True)
    client = app.test_client()
    product_id = _seed_product(app, VALID_BARCODE, 'Мыло жидкое')

    uploaded = _upload(
        client, _table_image_bytes(), 'photo.png', note='Из фото',
    )
    upload_id = _upload_id(_html(uploaded))

    captured = {}
    _mock_ai(monkeypatch, [
        _ai_row(VALID_BARCODE, 'Мыло жидкое', qty='2'),
    ], captured)

    selection = {
        'pages': [{
            'page': 0,
            'rect': {'x': 0.5, 'y': 0.5, 'w': 0.5, 'h': 0.5},
            'strips': [{'x': 0.0, 'w': 0.25}],
        }],
    }
    response = _crop(client, upload_id, selection, note='Из фото')

    assert response.status_code == 302
    order = _orders(app)[0]
    assert order.source_type == 'ai_image'
    assert order.source_file == f'uploads/archive/{order.number}.png'
    assert order.shipment_date == '2026-12-10'
    assert order.address == 'ул. Мира, 1'

    items = _items(app, order.id)
    assert len(items) == 1
    assert items[0].ai_check == 'match'
    assert items[0].ai_confirmed == 0
    assert items[0].product_id == product_id
    assert items[0].ordered_qty == 2

    images = _images_from_payload(captured['payload'])
    assert len(images) == 1
    image = images[0]
    # Обрезана область 200x150, а не исходные 400x300.
    assert image.size == (200, 150)
    # Левая четверть обрезанной области закрашена полосой.
    assert _close(image.getpixel((10, 10)), (0, 0, 0))
    # Остальная часть — синяя таблица; красной шапки в отправке нет.
    assert _close(image.getpixel((100, 75)), (0, 0, 255))
    assert not _close(image.getpixel((100, 75)), (255, 0, 0))


# --- отказы ИИ и сохранение полей ------------------------------------------

def test_image_ai_disabled_at_upload_keeps_fields(tmp_path):
    app = _make_app(tmp_path, ai=False)
    client = app.test_client()

    response = _upload(
        client, _png_bytes(), 'photo.png', note='Сохранить',
    )

    assert response.status_code == 200
    html = _html(response)
    assert 'не могу обработать' in html.lower()
    assert 'ИИ-модуль выключен' in html
    assert 'ООО Ромашка' in html
    assert 'value="2026-12-10"' in html
    assert 'value="ул. Мира, 1"' in html
    assert 'Сохранить' in html
    assert _orders(app) == []


def test_image_ai_failure_at_crop_keeps_fields(tmp_path, monkeypatch):
    app = _make_app(tmp_path, ai=True)
    client = app.test_client()
    uploaded = _upload(
        client, _png_bytes(), 'photo.png',
        note='Сохранить примечание',
    )
    upload_id = _upload_id(_html(uploaded))

    def fail_post(payload, *, engine=None):
        raise AITimeout('ИИ-сервис не ответил вовремя')

    monkeypatch.setattr(extractor_module, '_post_json', fail_post)

    selection = {
        'pages': [{
            'page': 0,
            'rect': {'x': 0.1, 'y': 0.1, 'w': 0.8, 'h': 0.8},
        }],
    }
    response = _crop(
        client, upload_id, selection, note='Сохранить примечание',
    )

    assert response.status_code == 200
    html = _html(response)
    assert 'не могу обработать' in html.lower()
    assert 'не ответил вовремя' in html
    assert 'ООО Ромашка' in html
    assert 'value="2026-12-10"' in html
    assert 'value="ул. Мира, 1"' in html
    assert 'Сохранить примечание' in html
    assert _orders(app) == []


def test_image_ai_disabled_at_crop_keeps_fields(tmp_path):
    app = _make_app(tmp_path, ai=True)
    client = app.test_client()
    uploaded = _upload(
        client, _png_bytes(), 'photo.png', note='Примечание',
    )
    upload_id = _upload_id(_html(uploaded))
    _set_ai_enabled(app, False)

    selection = {
        'pages': [{
            'page': 0,
            'rect': {'x': 0.1, 'y': 0.1, 'w': 0.8, 'h': 0.8},
        }],
    }
    response = _crop(client, upload_id, selection, note='Примечание')

    assert response.status_code == 200
    html = _html(response)
    assert 'не могу обработать' in html.lower()
    assert 'ИИ-модуль выключен' in html
    assert 'ООО Ромашка' in html
    assert 'value="2026-12-10"' in html
    assert 'value="ул. Мира, 1"' in html
    assert 'Примечание' in html
    assert _orders(app) == []


# --- скан PDF ---------------------------------------------------------------

def test_scan_pdf_upload_opens_crop_screen(tmp_path, monkeypatch):
    app = _make_app(tmp_path, ai=True)
    client = app.test_client()

    def fail_post(payload, *, engine=None):
        raise AssertionError('скан не уходит в ИИ до выделения')

    monkeypatch.setattr(extractor_module, '_post_json', fail_post)
    content = (SOURCES / 'order_scan.pdf').read_bytes()

    response = _upload(client, content, 'order_scan.pdf', note='Скан')

    assert response.status_code == 200
    html = _html(response)
    assert 'Выделите область таблицы' in html
    assert 'order_scan.pdf' in html
    assert 'ООО Ромашка' in html
    assert 'name="selection"' in html
    upload_id = _upload_id(html)
    assert f'/order/crop/{upload_id}/preview?page=0' in html
    assert _orders(app) == []


def test_scan_pdf_preview_returns_jpeg(tmp_path):
    app = _make_app(tmp_path, ai=True)
    client = app.test_client()
    content = (SOURCES / 'order_scan.pdf').read_bytes()

    uploaded = _upload(client, content, 'order_scan.pdf')
    upload_id = _upload_id(_html(uploaded))

    preview = client.get(f'/order/crop/{upload_id}/preview?page=0')
    assert preview.status_code == 200
    assert preview.mimetype == 'image/jpeg'
    image = Image.open(io.BytesIO(preview.data))
    assert image.size == (1191, 1684)
    assert client.get(
        f'/order/crop/{upload_id}/preview?page=1'
    ).status_code == 404


def test_scan_pdf_without_selection_not_sent(tmp_path, monkeypatch):
    app = _make_app(tmp_path, ai=True)
    client = app.test_client()
    content = (SOURCES / 'order_scan.pdf').read_bytes()
    uploaded = _upload(
        client, content, 'order_scan.pdf', note='Скан',
    )
    upload_id = _upload_id(_html(uploaded))

    def fail_post(payload, *, engine=None):
        raise AssertionError('без выделения ИИ не вызывается')

    monkeypatch.setattr(extractor_module, '_post_json', fail_post)

    response = _crop(client, upload_id, None, note='Скан')

    assert response.status_code == 200
    html = _html(response)
    assert 'Выделите область таблицы' in html
    assert 'ООО Ромашка' in html
    assert 'value="2026-12-10"' in html
    assert 'value="ул. Мира, 1"' in html
    assert 'Скан' in html
    assert _orders(app) == []


def test_scan_pdf_crop_creates_ai_pdf_order(tmp_path, monkeypatch):
    app = _make_app(tmp_path, ai=True)
    client = app.test_client()
    _seed_product(app, VALID_BARCODE, 'Мыло жидкое')
    content = (SOURCES / 'order_scan.pdf').read_bytes()
    uploaded = _upload(
        client, content, 'order_scan.pdf', note='Скан',
    )
    upload_id = _upload_id(_html(uploaded))

    captured = {}
    _mock_ai(monkeypatch, [
        _ai_row(VALID_BARCODE, 'Мыло жидкое', qty='1'),
    ], captured)

    selection = {
        'pages': [{
            'page': 0,
            'rect': {'x': 0.1, 'y': 0.2, 'w': 0.8, 'h': 0.6},
            'strips': [{'x': 0.8, 'w': 0.2}],
        }],
    }
    response = _crop(client, upload_id, selection, note='Скан')

    assert response.status_code == 302
    order = _orders(app)[0]
    assert order.source_type == 'ai_pdf'
    assert order.source_file == f'uploads/archive/{order.number}.pdf'
    items = _items(app, order.id)
    assert len(items) == 1
    assert items[0].ai_check == 'match'

    images = _images_from_payload(captured['payload'])
    assert len(images) == 1
    image = images[0]
    assert image.width < 1191
    assert image.height < 1684
    assert abs(image.width - round(0.8 * 1191)) <= 2
    assert abs(image.height - round(0.6 * 1684)) <= 2


def test_multipage_pdf_selection_per_page(tmp_path, monkeypatch):
    app = _make_app(tmp_path, ai=True)
    client = app.test_client()
    _seed_product(app, VALID_BARCODE, 'Мыло жидкое')
    uploaded = _upload(client, _pdf_bytes(2), 'scan2.pdf')
    assert uploaded.status_code == 200
    html = _html(uploaded)
    assert 'Страница 1' in html
    assert 'Страница 2' in html
    upload_id = _upload_id(html)

    captured = {}
    _mock_ai(monkeypatch, [
        _ai_row(VALID_BARCODE, 'Мыло жидкое', qty='1'),
    ], captured)

    selection = {
        'pages': [
            {'page': 0, 'rect': {'x': 0, 'y': 0, 'w': 0.5, 'h': 0.5}},
            {'page': 1, 'rect': {'x': 0.5, 'y': 0.5, 'w': 0.5, 'h': 0.5}},
        ],
    }
    response = _crop(client, upload_id, selection)

    assert response.status_code == 302
    order = _orders(app)[0]
    assert order.source_type == 'ai_pdf'
    images = _images_from_payload(captured['payload'])
    assert len(images) == 2
    for image in images:
        assert image.size == (300, 400)

"""Тесты подготовки изображений и рендера PDF."""
import io

import pypdfium2 as pdfium
from PIL import Image
from app.ai.images import prepare_image
from app.ai.pdf import count_pdf_pages, render_pdf_pages


def _jpeg_info(data):
    with Image.open(io.BytesIO(data)) as image:
        return image.size, image.format


def test_prepare_image_returns_jpeg(tmp_path):
    path = tmp_path / 'plain.png'
    Image.new('RGB', (400, 300), 'blue').save(path)

    data = prepare_image(path)

    assert data[:2] == b'\xff\xd8'  # JPEG SOI
    (width, height), fmt = _jpeg_info(data)
    assert fmt == 'JPEG'
    assert (width, height) == (400, 300)


def test_prepare_image_applies_exif_orientation(tmp_path):
    path = tmp_path / 'rotated.jpg'
    image = Image.new('RGB', (100, 50), 'red')
    exif = image.getexif()
    exif[274] = 6  # Orientation: повернуть на 90° по часовой
    image.save(path, exif=exif)

    data = prepare_image(path)

    (width, height), _ = _jpeg_info(data)
    assert (width, height) == (50, 100)


def test_prepare_image_shrinks_long_side(tmp_path):
    path = tmp_path / 'big.png'
    Image.new('RGB', (3000, 1000), 'green').save(path)

    data = prepare_image(path, max_side=1800)

    (width, height), _ = _jpeg_info(data)
    assert max(width, height) == 1800
    assert (width, height) == (1800, 600)


def test_prepare_image_does_not_upscale(tmp_path):
    path = tmp_path / 'small.png'
    Image.new('RGB', (200, 100), 'white').save(path)

    data = prepare_image(path, max_side=1800)

    (width, height), _ = _jpeg_info(data)
    assert (width, height) == (200, 100)


def test_prepare_image_converts_rgba(tmp_path):
    path = tmp_path / 'alpha.png'
    Image.new('RGBA', (120, 80), (255, 0, 0, 128)).save(path)

    data = prepare_image(path)

    with Image.open(io.BytesIO(data)) as image:
        assert image.mode == 'RGB'


def _make_pdf(path, pages):
    document = pdfium.PdfDocument.new()
    try:
        for _ in range(pages):
            document.new_page(200, 200)
        document.save(str(path))
    finally:
        document.close()


def test_render_pdf_pages_respects_limit(tmp_path):
    path = tmp_path / 'scan.pdf'
    _make_pdf(path, 3)

    pages = render_pdf_pages(path, max_pages=2)

    assert len(pages) == 2
    for data in pages:
        assert data[:2] == b'\xff\xd8'
        _, fmt = _jpeg_info(data)
        assert fmt == 'JPEG'


def test_render_pdf_pages_all_when_fewer_than_limit(tmp_path):
    path = tmp_path / 'short.pdf'
    _make_pdf(path, 2)

    assert len(render_pdf_pages(path, max_pages=10)) == 2


def test_count_pdf_pages(tmp_path):
    path = tmp_path / 'count.pdf'
    _make_pdf(path, 4)

    assert count_pdf_pages(path) == 4

# app/ai/pdf.py
"""Рендер страниц PDF в JPEG через pypdfium2.

Скан-PDF и «сложный» PDF не читаются табличным парсером, поэтому страницы
рендерятся в картинки и уходят в модель. Число страниц жёстко ограничено:
длинный документ не должен превращаться в десятки запросов к API.
"""
from pathlib import Path

import pypdfium2 as pdfium

from app.ai.images import DEFAULT_MAX_SIDE, encode_jpeg, fit_image, to_rgb

DEFAULT_MAX_PAGES = 10
# A4 при 72 dpi ≈ 595×842; scale=2 даёт читаемый текст без лишнего веса.
RENDER_SCALE = 2.0


def count_pdf_pages(path) -> int:
    """Вернуть число страниц PDF."""
    document = pdfium.PdfDocument(str(Path(path)))
    try:
        return len(document)
    finally:
        document.close()


def render_pdf_pages(path, max_pages: int = DEFAULT_MAX_PAGES) -> list[bytes]:
    """Отрендерить первые `max_pages` страниц PDF в JPEG-байты.

    Жёсткий лимит: лишние страницы не рендерятся. Об усечении вызывающий
    код узнаёт, сравнив результат с `count_pdf_pages` (см. `extract_from_pdf`).
    """
    max_pages = max(1, int(max_pages))
    pages: list[bytes] = []
    document = pdfium.PdfDocument(str(Path(path)))
    try:
        total = len(document)
        for index in range(min(total, max_pages)):
            page = document[index]
            try:
                bitmap = page.render(scale=RENDER_SCALE)
                try:
                    image = bitmap.to_pil()
                finally:
                    bitmap.close()
            finally:
                page.close()
            image = fit_image(to_rgb(image), DEFAULT_MAX_SIDE)
            pages.append(encode_jpeg(image))
    finally:
        document.close()
    return pages

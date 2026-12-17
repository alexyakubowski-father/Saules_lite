# app/ai/crop.py
"""Обрезка и закрашивание области таблицы для ИИ.

Чистые функции над Pillow: координаты приходят из браузера в долях
(0..1) от размеров изображения или страницы. Некорректные и пустые
значения отсекаются, на пустом выделении поднимается `CropError`.
"""
import io
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from app.ai.images import to_rgb


class CropError(Exception):
    """Не удалось выделить область таблицы."""


def _number(value):
    """Конечное число или None (bool числом не считается)."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def normalize_rect(rect):
    """Привести прямоугольник к `(x, y, w, h)` в долях 0..1 или None.

    Принимает dict с ключами `x, y, w, h` (доли) либо `x0, y0, x1, y1`,
    а также кортеж/список из четырёх чисел `(x, y, w, h)`. Координаты
    обрезаются по границам [0, 1]; пустой или некорректный прямоугольник
    даёт None.
    """
    if isinstance(rect, dict):
        if all(key in rect for key in ('x', 'y', 'w', 'h')):
            x = _number(rect.get('x'))
            y = _number(rect.get('y'))
            w = _number(rect.get('w'))
            h = _number(rect.get('h'))
            if (
                x is None or y is None or w is None or h is None
                or w <= 0 or h <= 0
            ):
                return None
            x0, y0, x1, y1 = x, y, x + w, y + h
        elif all(key in rect for key in ('x0', 'y0', 'x1', 'y1')):
            x0 = _number(rect.get('x0'))
            y0 = _number(rect.get('y0'))
            x1 = _number(rect.get('x1'))
            y1 = _number(rect.get('y1'))
            if (
                x0 is None or y0 is None or x1 is None or y1 is None
                or x1 <= x0 or y1 <= y0
            ):
                return None
        else:
            return None
    elif isinstance(rect, (list, tuple)) and len(rect) == 4:
        x = _number(rect[0])
        y = _number(rect[1])
        w = _number(rect[2])
        h = _number(rect[3])
        if (
            x is None or y is None or w is None or h is None
            or w <= 0 or h <= 0
        ):
            return None
        x0, y0, x1, y1 = x, y, x + w, y + h
    else:
        return None

    x0 = max(0.0, min(1.0, x0))
    y0 = max(0.0, min(1.0, y0))
    x1 = max(0.0, min(1.0, x1))
    y1 = max(0.0, min(1.0, y1))
    w = x1 - x0
    h = y1 - y0
    if w <= 0 or h <= 0:
        return None
    return (x0, y0, w, h)


def resolve_rect(rect, width, height):
    """Пиксельный прямоугольник `(left, top, right, bottom)` или None."""
    normalized = normalize_rect(rect)
    if normalized is None:
        return None
    try:
        width = int(width)
        height = int(height)
    except (TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    x, y, w, h = normalized
    left = max(0, min(width, math.floor(x * width)))
    top = max(0, min(height, math.floor(y * height)))
    right = max(0, min(width, math.ceil((x + w) * width)))
    bottom = max(0, min(height, math.ceil((y + h) * height)))
    if right <= left or bottom <= top:
        return None
    return (left, top, right, bottom)


def normalize_strips(strips):
    """Полосы закрашивания: список `(x, w)` в долях 0..1 ширины области."""
    if not isinstance(strips, (list, tuple)):
        return []
    result = []
    for strip in strips:
        if isinstance(strip, dict):
            x = _number(strip.get('x'))
            w = _number(strip.get('w'))
        elif isinstance(strip, (list, tuple)) and len(strip) == 2:
            x = _number(strip[0])
            w = _number(strip[1])
        else:
            continue
        if x is None or w is None or w <= 0:
            continue
        x0 = max(0.0, min(1.0, x))
        x1 = max(0.0, min(1.0, x + w))
        if x1 <= x0:
            continue
        result.append((x0, x1 - x0))
    return result


def paint_strips(image, strips, fill=(0, 0, 0)):
    """Вернуть копию изображения с закрашенными вертикальными полосами."""
    result = image.copy()
    normalized = normalize_strips(strips)
    if not normalized:
        return result
    draw = ImageDraw.Draw(result)
    width, height = result.size
    for x, w in normalized:
        left = max(0, min(width, math.floor(x * width)))
        right = max(0, min(width, math.ceil((x + w) * width)))
        if right <= left:
            continue
        draw.rectangle((left, 0, right - 1, height - 1), fill=fill)
    return result


def crop_image(image, rect, strips=None):
    """Обрезать изображение по прямоугольнику и закрасить полосы.

    Прямоугольник задан в долях 0..1. Пустое или некорректное выделение
    поднимает `CropError`.
    """
    box = resolve_rect(rect, image.width, image.height)
    if box is None:
        raise CropError('Не выделена область таблицы')
    cropped = image.crop(box)
    if strips:
        cropped = paint_strips(cropped, strips)
    return cropped


def load_image(path):
    """Открыть изображение, применить EXIF-ориентацию и привести к RGB."""
    with Image.open(Path(path)) as image:
        image = ImageOps.exif_transpose(image)
        image = to_rgb(image)
        image.load()
        return image.copy()


def render_pdf_page_images(path, max_pages):
    """Отрендерить страницы PDF в PIL-изображения (RGB)."""
    from app.ai.pdf import render_pdf_pages

    try:
        pages = render_pdf_pages(path, max_pages)
    except Exception as exc:
        raise CropError(f'Не удалось прочитать PDF: {exc}') from exc
    images = []
    for data in pages:
        with Image.open(io.BytesIO(data)) as image:
            images.append(to_rgb(image).copy())
    return images

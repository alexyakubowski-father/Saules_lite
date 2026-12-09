# app/ai/images.py
"""Подготовка изображений для AI-экстрактора через Pillow.

Файл с телефона часто содержит EXIF-ориентацию: без `exif_transpose`
модель увидит картинку повёрнутой. Длинную сторону ограничиваем, чтобы
не отправлять в API мегапиксельные снимки.
"""
import io
from pathlib import Path

from PIL import Image, ImageOps

DEFAULT_MAX_SIDE = 1800
JPEG_QUALITY = 85


def fit_image(image: Image.Image, max_side: int = DEFAULT_MAX_SIDE) -> Image.Image:
    """Уменьшить изображение по длинной стороне, сохранив пропорции.

    `thumbnail` только уменьшает: маленькие картинки не растягиваются.
    """
    max_side = int(max_side)
    if max_side > 0:
        image.thumbnail((max_side, max_side), Image.LANCZOS)
    return image


def to_rgb(image: Image.Image) -> Image.Image:
    """Привести изображение к RGB (JPEG не поддерживает альфа-канал)."""
    if image.mode != 'RGB':
        return image.convert('RGB')
    return image


def encode_jpeg(image: Image.Image, quality: int = JPEG_QUALITY) -> bytes:
    """Сериализовать PIL-изображение в JPEG-байты."""
    buffer = io.BytesIO()
    image.save(buffer, format='JPEG', quality=quality)
    return buffer.getvalue()


def prepare_image(path, max_side: int = DEFAULT_MAX_SIDE) -> bytes:
    """Открыть файл, повернуть по EXIF, уменьшить и вернуть JPEG-байты."""
    with Image.open(Path(path)) as image:
        image = ImageOps.exif_transpose(image)
        image = to_rgb(image)
        image = fit_image(image, max_side)
        return encode_jpeg(image)

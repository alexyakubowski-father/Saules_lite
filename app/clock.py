# wms/clock.py
"""Единый источник локального времени. Без UTC и таймзон."""
from datetime import datetime

TIME_FORMAT = '%Y-%m-%d %H:%M:%S'


def now() -> str:
    """Текущее локальное время в формате YYYY-MM-DD HH:MM:SS."""
    return datetime.now().strftime(TIME_FORMAT)

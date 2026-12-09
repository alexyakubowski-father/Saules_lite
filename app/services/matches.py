"""Список и удаление сохранённых соответствий названий.

SQL — только в `app.data`; сервис открывает транзакцию на удаление.
"""
from app.data import name_matches as name_matches_repo
from app.data.db import get_engine, transaction


def list_matches(query=None, *, engine=None):
    """Сохранённые соответствия с поиском по названию/ШК."""
    engine = engine or get_engine()
    with engine.connect() as conn:
        return name_matches_repo.list_matches(conn, query)


def delete_match(match_id, *, engine=None):
    """Удалить соответствие. Вернуть True, если строка была удалена."""
    engine = engine or get_engine()
    with transaction(engine) as conn:
        return name_matches_repo.delete_match(conn, match_id) > 0

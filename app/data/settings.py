"""Доступ к таблице настроек. SQL только в этом слое.

Настройки — пары ключ/значение. Время изменения передаёт сервис; модуль
его не вычисляет.
"""
from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.data.models import settings


def get_setting(conn, key):
    """Значение настройки или None, если ключа нет."""
    return conn.execute(
        select(settings.c.value).where(settings.c.key == key)
    ).scalar_one_or_none()


def set_setting(conn, key, value, updated_at):
    """Записать настройку: upsert по ключу (SQLite ON CONFLICT)."""
    stmt = sqlite_insert(settings).values(
        key=key,
        value=value,
        updated_at=updated_at,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[settings.c.key],
        set_={
            'value': stmt.excluded.value,
            'updated_at': stmt.excluded.updated_at,
        },
    )
    conn.execute(stmt)


def delete_setting(conn, key):
    """Удалить настройку по ключу. Вернуть число удалённых строк."""
    result = conn.execute(
        delete(settings).where(settings.c.key == key)
    )
    return result.rowcount

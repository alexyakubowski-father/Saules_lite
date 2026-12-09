"""Доступ к данным соответствий названий. SQL только в этом слое.

Ключ соответствия — `normalized_name` (strip, нижний регистр, ё→е,
сжатие пробелов). Список отдаётся вместе с товаром для экрана.
"""
from sqlalchemy import delete, insert, select

from app.data.models import name_matches, products


def get_match(conn, normalized_name):
    """Соответствие по нормализованному названию или None."""
    return conn.execute(
        select(name_matches)
        .where(name_matches.c.normalized_name == normalized_name)
    ).first()


def insert_match(conn, *, raw_name, normalized_name, product_id, created_at):
    """Записать соответствие, вернуть его id."""
    result = conn.execute(
        insert(name_matches).values(
            raw_name=raw_name,
            normalized_name=normalized_name,
            product_id=product_id,
            created_at=created_at,
        )
    )
    return result.inserted_primary_key[0]


def delete_match(conn, match_id):
    """Удалить соответствие по id. Вернуть число удалённых строк."""
    result = conn.execute(
        delete(name_matches).where(name_matches.c.id == match_id)
    )
    return result.rowcount


def list_matches(conn, query=None):
    """Сохранённые соответствия с названием и ШК товара.

    Поиск по названию/ШК выполняется в Python: SQLite `LIKE` не понижает
    регистр кириллицы.
    """
    stmt = (
        select(
            name_matches.c.id,
            name_matches.c.raw_name,
            name_matches.c.normalized_name,
            name_matches.c.product_id,
            name_matches.c.created_at,
            products.c.name.label('product_name'),
            products.c.barcode.label('product_barcode'),
        )
        .select_from(
            name_matches.join(
                products, name_matches.c.product_id == products.c.id
            )
        )
        .order_by(name_matches.c.id.desc())
    )
    rows = conn.execute(stmt).all()

    text = (query or '').strip().casefold()
    if text:
        rows = [
            row for row in rows
            if text in (row.raw_name or '').casefold()
            or text in (row.normalized_name or '').casefold()
            or text in (row.product_name or '').casefold()
            or text in (row.product_barcode or '').casefold()
        ]
    return rows

"""Доступ к данным заявок. SQL только в этом слое.

Номер выдаёт `app.data.counters`; время и авторы передаются снаружи.
"""
from sqlalchemy import delete, insert, select, update

from app.data.models import orders


def insert_order(conn, *, number, client_name=None, shipment_date=None,
                 address=None, note=None, source_type='table',
                 source_file=None, raw_text=None, created_at,
                 updated_at=None):
    """Вставить заявку, вернуть её id."""
    result = conn.execute(
        insert(orders).values(
            number=number,
            client_name=client_name,
            shipment_date=shipment_date,
            address=address,
            note=note,
            source_type=source_type,
            source_file=source_file,
            raw_text=raw_text,
            created_at=created_at,
            updated_at=updated_at,
        )
    )
    return result.inserted_primary_key[0]


def get_order(conn, order_id):
    """Строка заявки по id или None."""
    return conn.execute(
        select(orders).where(orders.c.id == order_id)
    ).first()


def get_by_number(conn, number):
    """Строка заявки по номеру или None."""
    return conn.execute(
        select(orders).where(orders.c.number == number)
    ).first()


def list_orders(conn, search=None):
    """Заявки от новых к старым; поиск по номеру/клиенту в Python."""
    rows = conn.execute(
        select(orders)
        .order_by(orders.c.created_at.desc(), orders.c.id.desc())
    ).all()

    text = (search or '').strip().casefold()
    if text:
        rows = [
            row for row in rows
            if text in (row.number or '').casefold()
            or text in (row.client_name or '').casefold()
        ]
    return rows


def update_order(conn, order_id, **fields):
    """Обновить переданные поля заявки. Вернуть число изменённых строк."""
    if not fields:
        return 0
    result = conn.execute(
        update(orders).where(orders.c.id == order_id).values(**fields)
    )
    return result.rowcount


def delete_order(conn, order_id):
    """Удалить заявку (позиции уходят каскадом). Вернуть число строк."""
    result = conn.execute(
        delete(orders).where(orders.c.id == order_id)
    )
    return result.rowcount

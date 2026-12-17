"""Доступ к данным позиций заявки. SQL только в этом слое.

Позиции создаются вместе с заявкой; `order_id` проставляется здесь,
чтобы вызывающий не дублировал его в каждой строке.
"""
from sqlalchemy import delete, func, insert, select, update

from app.data.models import order_items


def insert_items(conn, order_id, items):
    """Вставить позиции заявки. `items` — словари с полями `order_items`."""
    if not items:
        return 0
    rows = [{**item, 'order_id': order_id} for item in items]
    conn.execute(insert(order_items), rows)
    return len(rows)


def list_items(conn, order_id):
    """Все позиции заявки по порядку строк."""
    return conn.execute(
        select(order_items)
        .where(order_items.c.order_id == order_id)
        .order_by(order_items.c.line_no, order_items.c.id)
    ).all()


def get_item(conn, item_id):
    """Позиция по id или None."""
    return conn.execute(
        select(order_items).where(order_items.c.id == item_id)
    ).first()


def update_item(conn, item_id, **fields):
    """Обновить переданные поля позиции. Вернуть число изменённых строк."""
    if not fields:
        return 0
    result = conn.execute(
        update(order_items).where(order_items.c.id == item_id).values(**fields)
    )
    return result.rowcount


def update_item_ai_confirmed(conn, item_id, confirmed):
    """Подтвердить (1) или снять подтверждение (0) строки ИИ."""
    return update_item(
        conn, item_id, ai_confirmed=1 if confirmed else 0,
    )


def confirm_ai_matched(conn, order_id):
    """Подтвердить все активные строки ИИ с `ai_check='match'`.

    Возвращает число изменённых строк; уже подтверждённые и удалённые
    не трогаются.
    """
    result = conn.execute(
        update(order_items)
        .where(
            order_items.c.order_id == order_id,
            order_items.c.ai_check == 'match',
            order_items.c.ai_confirmed == 0,
            order_items.c.is_removed == 0,
        )
        .values(ai_confirmed=1)
    )
    return result.rowcount


def count_by_product(conn, product_id):
    """Сколько позиций заявок ссылается на товар."""
    return conn.execute(
        select(func.count()).select_from(order_items)
        .where(order_items.c.product_id == product_id)
    ).scalar_one()


def delete_items(conn, order_id):
    """Удалить все позиции заявки. Вернуть число удалённых строк."""
    result = conn.execute(
        delete(order_items).where(order_items.c.order_id == order_id)
    )
    return result.rowcount

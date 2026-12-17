"""Доступ к данным каталога товаров. SQL только в этом слое.

Время и адреса передаются снаружи; модуль не читает файлы и не пишет
события.
"""
from sqlalchemy import delete, func, insert, select, update

from app.data.models import locations, products


def get_by_barcode(conn, barcode):
    """Строка товара по ШК или None."""
    return conn.execute(
        select(products).where(products.c.barcode == barcode)
    ).first()


def get_by_id(conn, product_id):
    """Строка товара по внутреннему id или None."""
    return conn.execute(
        select(products).where(products.c.id == product_id)
    ).first()


def list_all(conn):
    """Все товары по порядку id."""
    return conn.execute(select(products).order_by(products.c.id)).all()


def count(conn):
    """Количество товаров в каталоге."""
    return conn.execute(select(func.count()).select_from(products)).scalar_one()


def insert_or_update(conn, *, barcode, name, group_name=None,
                     subgroup_name=None, packing=None, location_id=None):
    """Вставить товар или обновить существующий по ШК.

    Возвращает `(inserted, product_id)`: `inserted=True` — новая строка.
    При обновлении ручной адрес не трогается, если `location_id` не задан.
    """
    current = get_by_barcode(conn, barcode) if barcode else None
    if current is None:
        result = conn.execute(
            insert(products).values(
                barcode=barcode,
                name=name,
                group_name=group_name,
                subgroup_name=subgroup_name,
                packing=packing,
                location_id=location_id,
                is_active=1,
            )
        )
        return True, result.inserted_primary_key[0]

    values = {
        'name': name,
        'group_name': group_name,
        'subgroup_name': subgroup_name,
        'packing': packing,
    }
    if location_id is not None:
        values['location_id'] = location_id
    conn.execute(
        update(products).where(products.c.id == current.id).values(**values)
    )
    return False, current.id


def insert_product(conn, *, barcode, name, group_name=None,
                   subgroup_name=None, packing=None, location_id=None):
    """Вставить новый товар (без обновления существующего). Вернуть id."""
    result = conn.execute(
        insert(products).values(
            barcode=barcode,
            name=name,
            group_name=group_name,
            subgroup_name=subgroup_name,
            packing=packing,
            location_id=location_id,
            is_active=1,
        )
    )
    return result.inserted_primary_key[0]


def delete_product(conn, product_id):
    """Удалить товар по id. Вернуть число удалённых строк."""
    result = conn.execute(
        delete(products).where(products.c.id == product_id)
    )
    return result.rowcount


def set_location(conn, product_id, location_id):
    """Назначить адрес товару; `location_id=None` очищает адрес."""
    result = conn.execute(
        update(products)
        .where(products.c.id == product_id)
        .values(location_id=location_id)
    )
    return result.rowcount


def set_location_bulk(conn, product_ids, location_id):
    """Назначить (или очистить) адрес списку товаров. Вернуть число строк."""
    ids = list(product_ids)
    if not ids:
        return 0
    result = conn.execute(
        update(products)
        .where(products.c.id.in_(ids))
        .values(location_id=location_id)
    )
    return result.rowcount


def list_with_locations(conn, search=None, only_unassigned=False):
    """Активные товары с кодом и зоной адреса.

    Поиск по ШК/названию выполняется в Python: SQLite `LIKE` не понижает
    регистр кириллицы.
    """
    stmt = (
        select(
            products.c.id,
            products.c.barcode,
            products.c.name,
            products.c.group_name,
            products.c.subgroup_name,
            products.c.packing,
            products.c.location_id,
            products.c.is_active,
            locations.c.code.label('location_code'),
            locations.c.zone.label('location_zone'),
        )
        .select_from(
            products.outerjoin(
                locations, products.c.location_id == locations.c.id)
        )
        .where(products.c.is_active == 1)
        .order_by(
            products.c.group_name,
            products.c.subgroup_name,
            products.c.name,
            products.c.id,
        )
    )
    if only_unassigned:
        stmt = stmt.where(products.c.location_id.is_(None))
    rows = conn.execute(stmt).all()

    query = (search or '').strip().casefold()
    if query:
        rows = [
            row for row in rows
            if query in (row.name or '').casefold()
            or query in (row.barcode or '').casefold()
        ]
    return rows


def location_stats(conn):
    """(размечено, всего) по активным товарам каталога."""
    total = conn.execute(
        select(func.count()).select_from(products)
        .where(products.c.is_active == 1)
    ).scalar_one()
    assigned = conn.execute(
        select(func.count()).select_from(products)
        .where(products.c.is_active == 1)
        .where(products.c.location_id.is_not(None))
    ).scalar_one()
    return assigned, total

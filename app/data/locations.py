"""Доступ к данным адресов (locations). SQL только в этом слое.

Правила формата адреса — в `app.domain.location`; здесь только поиск,
создание и сортировка записей. Транзакцию открывает вызывающий.
"""
from sqlalchemy import func, insert, select, update

from app.data.models import locations
from app.domain.location import normalize, sort_key, validate


def get_or_create_location(conn, code, zone=None):
    """Вернуть id адреса по коду, создав запись при отсутствии.

    Код нормализуется и проверяется доменным модулем. Существующая запись
    не меняется: зона и порядок правятся отдельным экраном.
    """
    code = normalize(code)
    validate(code)
    row = conn.execute(
        select(locations.c.id).where(locations.c.code == code)
    ).first()
    if row is not None:
        return row[0]
    result = conn.execute(
        insert(locations).values(code=code, zone=zone)
    )
    return result.inserted_primary_key[0]


def list_locations(conn, active_only=False):
    """Адреса в порядке обхода (буква, затем число)."""
    stmt = select(locations)
    if active_only:
        stmt = stmt.where(locations.c.is_active == 1)
    rows = conn.execute(stmt).all()
    return sorted(rows, key=lambda row: sort_key(row.code))


def get_by_id(conn, location_id):
    """Строка адреса по id или None."""
    return conn.execute(
        select(locations).where(locations.c.id == location_id)
    ).first()


def get_by_code(conn, code):
    """Строка адреса по коду (нормализуется) или None."""
    code = normalize(code)
    if not code:
        return None
    return conn.execute(
        select(locations).where(locations.c.code == code)
    ).first()


def list_zones(conn):
    """Зоны с порядком и числом адресов: `(zone, sort_order, count)`."""
    return conn.execute(
        select(
            locations.c.zone,
            func.min(locations.c.sort_order).label('sort_order'),
            func.count().label('count'),
        )
        .group_by(locations.c.zone)
        .order_by(locations.c.zone)
    ).all()


def set_zone_order(conn, zone, sort_order):
    """Задать порядок обхода всем адресам зоны. None — сбросить порядок."""
    result = conn.execute(
        update(locations)
        .where(locations.c.zone == zone)
        .values(sort_order=sort_order)
    )
    return result.rowcount


def _zone_ranks(conn):
    """Карта zone -> sort_order (минимум) для сортировки обхода."""
    rows = conn.execute(
        select(locations.c.zone, func.min(locations.c.sort_order))
        .group_by(locations.c.zone)
    ).all()
    return {row[0]: row[1] for row in rows}


def ordered_sort_key(row, zone_ranks):
    """Ключ обхода: (порядок зоны, буква, число).

    Зоны без порядка (NULL) идут после упорядоченных, затем по имени зоны.
    """
    rank = zone_ranks.get(row.zone)
    if rank is None:
        zone_part = (1, row.zone or '')
    else:
        zone_part = (0, rank)
    return zone_part + sort_key(row.code)


def list_locations_ordered(conn, active_only=False):
    """Адреса в порядке обхода с учётом ручного порядка зон."""
    stmt = select(locations)
    if active_only:
        stmt = stmt.where(locations.c.is_active == 1)
    rows = conn.execute(stmt).all()
    ranks = _zone_ranks(conn)
    return sorted(rows, key=lambda row: ordered_sort_key(row, ranks))

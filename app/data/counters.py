"""Счётчик номеров заявок. SQL только в этом слое.

Номер — `ггммдд-NNNN`, счётчик сквозной за год. Вызывать внутри
`transaction(engine)` (BEGIN IMMEDIATE): чтение и инкремент идут в одной
транзакции, при откате номер не расходуется.
"""
from sqlalchemy import insert, select, update

from app.data.models import order_counters


def next_order_number(conn, created_at):
    """Выдать следующий номер заявки `ггммдд-NNNN`."""
    year = int(created_at[0:4])
    month = int(created_at[5:7])
    day = int(created_at[8:10])

    row = conn.execute(
        select(order_counters.c.last_seq)
        .where(order_counters.c.year == year)
    ).first()
    if row is None:
        value = 1
        conn.execute(
            insert(order_counters).values(year=year, last_seq=value)
        )
    else:
        value = row[0] + 1
        conn.execute(
            update(order_counters)
            .where(order_counters.c.year == year)
            .values(last_seq=value)
        )
    return f'{year % 100:02d}{month:02d}{day:02d}-{value:04d}'

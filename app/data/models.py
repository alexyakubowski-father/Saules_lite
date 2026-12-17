"""Схема БД (SQLAlchemy Core): 7 таблиц saules_lite.

Время — TEXT `YYYY-MM-DD HH:MM:SS` из `app.clock.now()`. Булевы — INTEGER 0/1.
Все CHECK/FK/UNIQUE именованные: так схему проще читать и мигрировать.
"""
from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    text,
)

metadata = MetaData()

# --- адреса и зоны ---------------------------------------------------------

locations = Table(
    'locations', metadata,
    Column('id', Integer, primary_key=True, autoincrement=True),
    Column('code', Text, nullable=False),
    Column('zone', Text),
    Column('sort_order', Integer),
    Column('is_active', Integer, nullable=False, server_default=text('1')),
    UniqueConstraint('code', name='uq_locations_code'),
    CheckConstraint('is_active IN (0, 1)', name='ck_locations_is_active'),
)

# --- каталог ---------------------------------------------------------------

products = Table(
    'products', metadata,
    Column('id', Integer, primary_key=True, autoincrement=True),
    Column('barcode', Text),
    Column('name', Text, nullable=False),
    Column('group_name', Text),
    Column('subgroup_name', Text),
    Column('packing', Text),
    Column(
        'location_id', Integer,
        ForeignKey(
            'locations.id', ondelete='SET NULL',
            name='fk_products_location_id',
        ),
    ),
    Column('is_active', Integer, nullable=False, server_default=text('1')),
    UniqueConstraint('barcode', name='uq_products_barcode'),
    CheckConstraint('is_active IN (0, 1)', name='ck_products_is_active'),
)
Index('ix_products_location_id', products.c.location_id)

# --- соответствия названий -------------------------------------------------

name_matches = Table(
    'name_matches', metadata,
    Column('id', Integer, primary_key=True, autoincrement=True),
    Column('raw_name', Text, nullable=False),
    Column('normalized_name', Text, nullable=False),
    Column(
        'product_id', Integer,
        ForeignKey(
            'products.id', ondelete='CASCADE',
            name='fk_name_matches_product_id',
        ),
        nullable=False,
    ),
    Column('created_at', Text, nullable=False),
    UniqueConstraint(
        'normalized_name', name='uq_name_matches_normalized_name',
    ),
)

# --- заявки ----------------------------------------------------------------

orders = Table(
    'orders', metadata,
    Column('id', Integer, primary_key=True, autoincrement=True),
    Column('number', Text, nullable=False),
    Column('client_name', Text),
    Column('shipment_date', Text),
    Column('address', Text),
    Column('note', Text),
    Column('source_type', Text, nullable=False, server_default=text("'table'")),
    Column('source_file', Text),
    Column('raw_text', Text),
    Column('created_at', Text, nullable=False),
    Column('updated_at', Text),
    UniqueConstraint('number', name='uq_orders_number'),
)

order_items = Table(
    'order_items', metadata,
    Column('id', Integer, primary_key=True, autoincrement=True),
    Column(
        'order_id', Integer,
        ForeignKey(
            'orders.id', ondelete='CASCADE',
            name='fk_order_items_order_id',
        ),
        nullable=False,
    ),
    Column('line_no', Integer, nullable=False),
    Column('raw_barcode', Text),
    Column('raw_name', Text),
    Column('raw_qty', Text),
    Column('raw_unit', Text),
    Column(
        'product_id', Integer,
        ForeignKey(
            'products.id', ondelete='SET NULL',
            name='fk_order_items_product_id',
        ),
    ),
    Column('product_name_snapshot', Text),
    Column('barcode_snapshot', Text),
    Column('ordered_qty', Integer, nullable=False, server_default=text('0')),
    Column('qty_note', Text),
    Column(
        'match_method', Text, nullable=False,
        server_default=text("'unknown'"),
    ),
    Column('candidate_barcode', Text),
    Column('candidate_name', Text),
    Column('ai_check', Text),
    Column('ai_confirmed', Integer, nullable=False, server_default=text('0')),
    Column('is_removed', Integer, nullable=False, server_default=text('0')),
    CheckConstraint(
        "match_method IN "
        "('barcode','name_exact','ai_hint','fuzzy_hint','barcode_unknown',"
        "'unknown','manual')",
        name='ck_order_items_match_method',
    ),
    CheckConstraint(
        "ai_check IS NULL OR ai_check IN "
        "('match','mismatch','name_candidate','none')",
        name='ck_order_items_ai_check',
    ),
    CheckConstraint(
        'ai_confirmed IN (0, 1)', name='ck_order_items_ai_confirmed',
    ),
    CheckConstraint('is_removed IN (0, 1)', name='ck_order_items_is_removed'),
)
Index('ix_order_items_order_id', order_items.c.order_id)
Index('ix_order_items_product_id', order_items.c.product_id)

# --- счётчик номеров заявок ------------------------------------------------

order_counters = Table(
    'order_counters', metadata,
    Column('year', Integer, primary_key=True),
    Column('last_seq', Integer, nullable=False, server_default=text('0')),
)

# --- настройки приложения --------------------------------------------------

settings = Table(
    'settings', metadata,
    Column('key', Text, primary_key=True),
    Column('value', Text),
    Column('updated_at', Text),
)

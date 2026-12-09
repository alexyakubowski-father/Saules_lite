# header_detector.py
"""Автоопределение ролей колонок. Только подсказка: ручная разметка всегда главнее."""
import pandas as pd

HEADER_RULES = {
    'barcode': {
        'include': ['штрих', 'barcode', 'ean'],
        'exclude': ['артикул', 'sku', ' id ', 'код товара', 'внутр'],
        'priority': 10,
    },
    'internal_sku': {
        'include': ['артикул', 'sku', 'код товара', ' id ', 'номер'],
        'exclude': ['штрих', 'barcode', 'ean'],
        'priority': 5,
    },
    'product_name': {
        'include': ['наименование', 'название', 'товар', 'описание', 'номенклатура'],
        'exclude': ['ед.', 'единиц', 'код', 'артикул', 'штрих', 'barcode', 'ean', 'sku'],
        'priority': 5,
    },
    'quantity': {
        'include': ['кол-во', 'количество', 'qty', 'шт', 'штук'],
        'exclude': ['упаковк', 'pack', 'короб', 'штрих', 'barcode', 'ean',
                    'артикул', 'sku', 'код', 'ед.', 'изм'],
        'priority': 1,
    },
}

# Бонус за точное совпадение — только внутри своего поля
EXACT_BONUS = {
    'barcode': {'штрихкод', 'штрих-код', 'штриховой код', 'barcode', 'ean'},
    'internal_sku': {'артикул', 'sku', 'код товара'},
    'product_name': {'наименование', 'название', 'товар', 'номенклатура',
                     'наименование товара', 'название товара'},
    'quantity': {'кол-во', 'количество', 'qty', 'шт', 'штук'},
}

# Упаковочные единицы хуже штук, но не мусор: колонку оставляем кандидатом,
# только понижаем её вес, чтобы сработало предупреждение о нескольких колонках.
PACKAGING_MARKERS = ('кор', 'короб', 'упак', 'пач', 'pack', 'box')
PACKAGING_PENALTY = 50


class HeaderMapping(dict):
    """Роли колонок + список кандидатов на количество (для предупреждения)."""

    def __init__(self, *args, quantity_candidates=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.quantity_candidates = list(quantity_candidates or [])


def detect_headers(columns: list) -> HeaderMapping:
    """Возвращает HeaderMapping {поле: метка колонки} + quantity_candidates.
    Одна колонка — не более одной роли."""
    candidates = []  # (score, field, label, position)

    for pos, col in enumerate(columns):
        if col is None or (isinstance(col, float) and pd.isna(col)):
            continue
        norm = str(col).lower().strip().replace('ё', 'е')
        if not norm:
            continue

        for field, rules in HEADER_RULES.items():
            if any(ex in norm for ex in rules['exclude']):
                continue
            if not any(inc in norm for inc in rules['include']):
                continue
            score = rules['priority']
            if norm in EXACT_BONUS.get(field, ()):
                score += 100
            if field == 'quantity' and any(m in norm for m in PACKAGING_MARKERS):
                score -= PACKAGING_PENALTY
            candidates.append((score, field, col, pos))

    # Сильные совпадения разбирают колонки первыми
    candidates.sort(key=lambda t: (-t[0], t[3]))

    mapping = {}
    used_columns = set()
    assigned_pos = {}
    for score, field, label, pos in candidates:
        if field in mapping or pos in used_columns:
            continue
        mapping[field] = label
        used_columns.add(pos)
        assigned_pos[field] = pos

    # Кандидаты на количество: колонки, не занятые другой ролью, плюс выбранная.
    quantity_candidates = []
    seen = set()
    for score, field, label, pos in candidates:
        if field != 'quantity':
            continue
        if pos in used_columns and assigned_pos.get('quantity') != pos:
            continue
        if label in seen:
            continue
        seen.add(label)
        quantity_candidates.append(label)

    return HeaderMapping(mapping, quantity_candidates=quantity_candidates)

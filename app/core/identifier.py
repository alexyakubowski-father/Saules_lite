# identifier.py
"""Идентификация товара по ШК и названию. Чистые функции без SQL и файлов.

Каталог (`products`) и ручные соответствия (`matches`) передаются параметрами.
JSON-I/O и обучение соответствий живут в слое данных/админки, не в ядре.
"""
import re

from app.domain.text import normalize_name

# Порог, начиная с которого показываем подсказку. Решение всегда за человеком.
FUZZY_HINT_THRESHOLD = 0.4

# Слова считаются близкими при похожести не ниже порога (опечатки, окончания).
NEAR_TOKEN_RATIO = 0.8

# Стоп-слова: только служебные и брендовый шум.
# Категории (масло, мыло, гель, шампунь...) и объёмы (мл, г, кг, л) НЕ выбрасываем:
# они различают товары. «без» тоже значимое: «без добавок» ≠ «с добавками».
STOP_WORDS = {
    'для', 'и', 'с', 'в', 'на', 'из', 'по', 'от', 'до', 'за', 'же',
    'шт', 'уп',
    'арома', 'aroma', 'aromas', 'saules',
}


def normalize_barcode(value) -> str | None:
    """Приводит штрих-код к 13 цифрам. Понимает текст и числа из Excel."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() == 'nan':
        return None

    # Числовая ячейка: 4813518000013.0 → 4813518000013.
    # Научную нотацию не трогаем: цифры там уже потеряны.
    if 'e' not in text.lower():
        try:
            as_float = float(text)
            if as_float.is_integer():
                digits = str(int(as_float))
                return digits if len(digits) == 13 else None
        except (ValueError, OverflowError):
            pass

    digits = re.sub(r'[^\d]', '', text)
    return digits if len(digits) == 13 else None


def _barcode_display(value) -> str | None:
    """Что показать как ШК из файла, если нормализовать не удалось."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() == 'nan':
        return None
    return text


def get_significant_words(text: str) -> set:
    """Разбивает текст на значимые слова: ё→е, числа отделяются от единиц."""
    text = text.lower().replace('ё', 'е')
    text = re.sub(r'[^\w\s]', ' ', text)
    # «10мл» → «10 мл», «кг500» → «кг 500»
    text = re.sub(r'(\d)([а-яa-z])', r'\1 \2', text)
    text = re.sub(r'([а-яa-z])(\d)', r'\1 \2', text)
    words = set(text.split())
    return words - STOP_WORDS


def extract_volumes(text: str) -> set:
    """Находит в названии пары (значение, единица), нормализует к г/мл/%."""
    text = text.lower().replace('ё', 'е')
    text = re.sub(r'[^\w\s.,%]', ' ', text)
    volumes = set()
    # (?!\w): единица — отдельное слово, «500 лаванда» не 500 л (SPEC §12)
    for m in re.finditer(r'(\d+(?:[.,]\d+)?)\s*(мл|кг|гр|мм|см|г|л|%)(?!\w)', text):
        try:
            value = float(m.group(1).replace(',', '.'))
        except ValueError:
            continue
        unit = m.group(2)
        if unit == 'кг':
            value, unit = value * 1000, 'г'
        elif unit == 'гр':
            unit = 'г'
        elif unit == 'л':
            value, unit = value * 1000, 'мл'
        volumes.add((round(value, 3), unit))
    return volumes


def _volumes_compatible(volumes1: set, volumes2: set) -> bool:
    """True, если объёмы не противоречат: нет общей единицы с разным значением."""
    if not volumes1 or not volumes2:
        return True
    common_units = {u for _, u in volumes1} & {u for _, u in volumes2}
    if not common_units:
        return True
    return any(v1 == v2 for v1, u1 in volumes1 for v2, u2 in volumes2 if u1 == u2)


def calculate_word_similarity(name1: str, name2: str) -> float:
    """Доля значимых слов первого названия, найденных во втором.

    Точные совпадения и близкие слова (`SequenceMatcher` ≥ `NEAR_TOKEN_RATIO`)
    считаются найденными. Деление на число слов запроса: длинное каталожное
    название не размывает короткий запрос («антистрес» ≈ марка), а лишние
    слова в запросе, которых нет в товаре, снижают оценку.
    """
    from difflib import SequenceMatcher

    words1 = get_significant_words(name1)
    words2 = get_significant_words(name2)
    if not words1 or not words2:
        return 0.0

    exact = words1 & words2
    matched = len(exact)
    remaining = words1 - exact
    candidates = words2 - exact
    used = set()
    for token in remaining:
        best_other = None
        best_ratio = 0.0
        for other in candidates:
            if other in used:
                continue
            ratio = SequenceMatcher(None, token, other).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_other = other
        if best_other is not None and best_ratio >= NEAR_TOKEN_RATIO:
            matched += 1
            used.add(best_other)

    return matched / len(words1)


def _lookup_exact_match(raw_name: str, matches: dict) -> str | None:
    """ШК из ручных соответствий по названию после normalize_name.

    Пустое название не ищем. Если несколько сырых ключей нормализуются в одно
    название с разными ШК — соответствие неоднозначно, решение не угадываем.
    """
    key = normalize_name(raw_name)
    if not key:
        return None
    found = {bc for name, bc in matches.items() if normalize_name(name) == key}
    if len(found) != 1:
        return None
    return next(iter(found))


def identify_product(raw_name: str, raw_barcode, products: dict, matches: dict) -> dict:
    """Возвращает решение по позиции.

    `barcode`/`product_name` заполняются только при решении (ШК или точное
    соответствие). Fuzzy-подсказка лежит отдельно в `candidate_barcode` /
    `candidate_name` и ничего не решает (SPEC §9 п.3).
    """
    result = {
        'barcode': None,
        'product_name': raw_name,
        'match_method': 'unknown',
        'confidence': 0.0,
        'raw_barcode': None,
        'candidate_barcode': None,
        'candidate_name': None,
    }

    client_barcode = normalize_barcode(raw_barcode)
    result['raw_barcode'] = client_barcode or _barcode_display(raw_barcode)

    # 1. Штрих-код (абсолютный приоритет)
    if client_barcode and client_barcode in products:
        result['barcode'] = client_barcode
        result['product_name'] = products[client_barcode]['name']
        result['match_method'] = 'barcode'
        result['confidence'] = 1.0
        return result

    # 2. Точное совпадение в базе ручных правок (решение человека)
    matched_barcode = _lookup_exact_match(raw_name, matches)
    if matched_barcode is not None and matched_barcode in products:
        result['barcode'] = matched_barcode
        result['product_name'] = products[matched_barcode]['name']
        result['match_method'] = 'name_exact'
        result['confidence'] = 1.0
        return result

    # 3. ШК в файле есть, но в справочнике отсутствует — товар НЕ подменяем
    if client_barcode:
        result['match_method'] = 'barcode_unknown'
        return result

    # 4. ШК нет: ищем подсказки по названию (решение не принимаем)
    raw_volumes = extract_volumes(raw_name)
    best_barcode = None
    best_score = 0.0

    for bc, prod in products.items():
        if not _volumes_compatible(raw_volumes, extract_volumes(prod['name'])):
            continue

        score = calculate_word_similarity(raw_name, prod['name'])
        if score > best_score:
            best_score = score
            best_barcode = bc

        for alias in prod.get('aliases', []):
            alias_score = calculate_word_similarity(raw_name, alias)
            if alias_score > best_score:
                best_score = alias_score
                best_barcode = bc

    if best_score >= FUZZY_HINT_THRESHOLD and best_barcode:
        result['match_method'] = 'fuzzy_hint'
        result['confidence'] = round(best_score, 3)
        result['candidate_barcode'] = best_barcode
        result['candidate_name'] = products[best_barcode]['name']

    return result

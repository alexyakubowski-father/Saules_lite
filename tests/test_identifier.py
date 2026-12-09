"""T1.5. Тесты идентификатора — правила 1–3 SPEC §9 и известные баги §12.

Каталог берётся из вымышленного `tests/fixtures/fake_catalog.xlsx` (T1.2),
соответствия — вымышленный словарь. `data/products.json` и
`data/name_matches.json` не читаются.

Кейсы, где текущий код расходится со SPEC, помечены `xfail(strict=False)`
с причиной, как в `tests/test_quantity.py`. Исправление ядра — T2.8 (SPEC §12).
"""
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook
from app.core.identifier import (
    FUZZY_HINT_THRESHOLD,
    extract_volumes,
    identify_product,
)
from app.core.parser_core import process_file_report

# Вымышленные товары из fake_catalog.xlsx (детерминированы seed в T1.2).
BC_LAVANDA = '2000000000015'   # «500 лаванда»
BC_SOAP = '2000000000022'      # «Мыло 500 мл»
BC_GEL = '2000000000039'       # «Гель 1 000 мл»
BC_CREAM = '2000000000046'     # «Крем 500 лаванда»

NAME_LAVANDA = '500 лаванда'
NAME_SOAP = 'Мыло 500 мл'
NAME_GEL = 'Гель 1 000 мл'
NAME_CREAM = 'Крем 500 лаванда'

# ШК из файла, которого нет в каталоге (13 цифр, контрольная сумма не проверяется).
BC_UNKNOWN = '9999999999999'


@pytest.fixture(scope='module')
def fake_products(fake_catalog_path: Path) -> dict:
    """Каталог из вымышленного xlsx: {ШК: {'name': название}}."""
    workbook = load_workbook(fake_catalog_path, read_only=True)
    sheet = workbook.active
    products: dict = {}
    for name, barcode, *_ in sheet.iter_rows(min_row=2, values_only=True):
        if name is None or barcode is None:
            continue
        products[str(barcode).strip()] = {'name': str(name).strip()}
    workbook.close()
    return products


@pytest.fixture(scope='module')
def fake_matches(fake_products: dict) -> dict:
    """Вымышленные ручные соответствия: {сырое название: ШК}."""
    return {'Мыло лаванда': BC_SOAP}


def test_fake_catalog_has_expected_products(fake_products: dict):
    """Страховка: фикстура каталога содержит товары, на которые опираются кейсы."""
    assert fake_products[BC_LAVANDA]['name'] == NAME_LAVANDA
    assert fake_products[BC_SOAP]['name'] == NAME_SOAP
    assert fake_products[BC_GEL]['name'] == NAME_GEL
    assert fake_products[BC_CREAM]['name'] == NAME_CREAM


# --- решения идентификатора (SPEC §9 п.1–3) ---

CASES = [
    # 1. ШК найден → товар и название из каталога.
    pytest.param(
        {
            'raw_name': 'что угодно',
            'raw_barcode': BC_SOAP,
            'method': 'barcode',
            'barcode': BC_SOAP,
            'product_name': NAME_SOAP,
            'confidence': 1.0,
            'candidate_barcode': None,
            'candidate_name': None,
        },
        id='шк-найден',
    ),
    # 1. ШК числом из Excel (4813518000013.0) тоже нормализуется.
    pytest.param(
        {
            'raw_name': 'что угодно',
            'raw_barcode': float(BC_SOAP),
            'method': 'barcode',
            'barcode': BC_SOAP,
            'product_name': NAME_SOAP,
            'confidence': 1.0,
            'candidate_barcode': None,
            'candidate_name': None,
        },
        id='шк-числом',
    ),
    # 2. ШК есть, но не в каталоге → «ШК не найден», fuzzy не подменяет.
    pytest.param(
        {
            'raw_name': NAME_SOAP,
            'raw_barcode': BC_UNKNOWN,
            'method': 'barcode_unknown',
            'barcode': None,
            'product_name': NAME_SOAP,
            'confidence': 0.0,
            'candidate_barcode': None,
            'candidate_name': None,
        },
        id='шк-не-найден',
    ),
    # 2. ШК не в каталоге + точное совпадение названия → «по обучению».
    pytest.param(
        {
            'raw_name': 'Мыло лаванда',
            'raw_barcode': BC_UNKNOWN,
            'method': 'name_exact',
            'barcode': BC_SOAP,
            'product_name': NAME_SOAP,
            'confidence': 1.0,
            'candidate_barcode': None,
            'candidate_name': None,
        },
        id='шк-не-найден-точное-соответствие',
    ),
    # 2. Нет ШК + точное совпадение названия → «по обучению».
    pytest.param(
        {
            'raw_name': 'Мыло лаванда',
            'raw_barcode': None,
            'method': 'name_exact',
            'barcode': BC_SOAP,
            'product_name': NAME_SOAP,
            'confidence': 1.0,
            'candidate_barcode': None,
            'candidate_name': None,
        },
        id='нет-шк-точное-соответствие',
    ),
    # 3. Нет ШК, только fuzzy → кандидат в отдельных полях, решение не принято.
    pytest.param(
        {
            'raw_name': NAME_SOAP,
            'raw_barcode': None,
            'method': 'fuzzy_hint',
            'barcode': None,
            'product_name': NAME_SOAP,
            'confidence': None,  # проверяем «>= порога», не точное число
            'candidate_barcode': BC_SOAP,
            'candidate_name': NAME_SOAP,
        },
        id='нет-шк-fuzzy-кандидат',
    ),
    # 3. Fuzzy не перебивает ШК: ШК в каталоге важнее похожего названия.
    pytest.param(
        {
            'raw_name': NAME_SOAP,
            'raw_barcode': BC_LAVANDA,
            'method': 'barcode',
            'barcode': BC_LAVANDA,
            'product_name': NAME_LAVANDA,
            'confidence': 1.0,
            'candidate_barcode': None,
            'candidate_name': None,
        },
        id='fuzzy-не-перебивает-шк',
    ),
    # 2. Регистр и пробелы в точных соответствиях (решено 2026-12-06).
    pytest.param(
        {
            'raw_name': 'мыло лаванда',
            'raw_barcode': None,
            'method': 'name_exact',
            'barcode': BC_SOAP,
            'product_name': NAME_SOAP,
            'confidence': 1.0,
            'candidate_barcode': None,
            'candidate_name': None,
        },
        id='точное-соответствие-нижний-регистр',
    ),
    pytest.param(
        {
            'raw_name': '  Мыло лаванда  ',
            'raw_barcode': None,
            'method': 'name_exact',
            'barcode': BC_SOAP,
            'product_name': NAME_SOAP,
            'confidence': 1.0,
            'candidate_barcode': None,
            'candidate_name': None,
        },
        id='точное-соответствие-пробелы',
    ),
    # 5. Пустое название без ШК → сомнение, без решения.
    pytest.param(
        {
            'raw_name': '',
            'raw_barcode': None,
            'method': 'unknown',
            'barcode': None,
            'product_name': '',
            'confidence': 0.0,
            'candidate_barcode': None,
            'candidate_name': None,
        },
        id='пустое-название-без-шк',
    ),
    # 1. Пустое название, но ШК найден → товар из каталога.
    pytest.param(
        {
            'raw_name': '',
            'raw_barcode': BC_SOAP,
            'method': 'barcode',
            'barcode': BC_SOAP,
            'product_name': NAME_SOAP,
            'confidence': 1.0,
            'candidate_barcode': None,
            'candidate_name': None,
        },
        id='пустое-название-с-шк',
    ),
]


@pytest.mark.parametrize('case', CASES)
def test_identify_product(case, fake_products, fake_matches):
    result = identify_product(
        case['raw_name'], case['raw_barcode'], fake_products, fake_matches
    )

    assert result['match_method'] == case['method']
    assert result['barcode'] == case['barcode']
    assert result['product_name'] == case['product_name']
    assert result.get('candidate_barcode') == case['candidate_barcode']
    assert result.get('candidate_name') == case['candidate_name']

    if case['confidence'] is None:
        assert result['confidence'] >= FUZZY_HINT_THRESHOLD
    else:
        assert result['confidence'] == case['confidence']


# --- граница слова в объёмах (SPEC §12) ---

VOLUME_CASES = [
    pytest.param('500 л', {(500000.0, 'мл')}, id='500-л'),
    pytest.param('Мыло 500 мл', {(500.0, 'мл')}, id='мыло-500-мл'),
    pytest.param('500 лаванда', set(), id='500-лаванда'),
    pytest.param('Мыло 500 лаванда', set(), id='мыло-500-лаванда'),
    pytest.param('Крем 500 лаванда', set(), id='крем-500-лаванда'),
    pytest.param('500 мл', {(500.0, 'мл')}, id='500-мл'),
    pytest.param('1 л', {(1000.0, 'мл')}, id='1-л'),
    pytest.param('10 мл', {(10.0, 'мл')}, id='10-мл'),
    pytest.param('Гель 5%', {(5.0, '%')}, id='5-процентов'),
    pytest.param('Мыло 500мл/шт', {(500.0, 'мл')}, id='500мл-слитно'),
]


@pytest.mark.parametrize('text, expected', VOLUME_CASES)
def test_extract_volumes(text, expected):
    assert extract_volumes(text) == expected


def test_500_lavanda_is_not_500_l():
    """SPEC §12: «500 лаванда» ≠ 500 л — объёмы не должны совпадать."""
    assert extract_volumes('500 лаванда') != extract_volumes('500 л')


# --- связка с parser_core (идентификатор вызывается из разбора файла) ---

def test_parser_core_uses_identifier(tmp_path, fake_products, fake_matches):
    """process_file_report берёт каталог/соответствия и зовёт identify_product."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(['Наименование', 'Штрих-код', 'Количество'])
    sheet.append([NAME_SOAP, BC_SOAP, 2])
    sheet.append(['Мыло лаванда', BC_UNKNOWN, 1])
    path = tmp_path / 'identifier_integration.xlsx'
    workbook.save(path)

    positions, _ = process_file_report(
        str(path), products=fake_products, matches=fake_matches
    )

    assert positions[0]['match_method'] == 'barcode'
    assert positions[0]['final_name'] == NAME_SOAP
    assert positions[1]['match_method'] == 'name_exact'
    assert positions[1]['final_name'] == NAME_SOAP

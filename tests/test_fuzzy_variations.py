"""Fuzzy-подсказки на «разговорных» названиях (SPEC §9 п.3).

Каталог — полные названия («Эфирное масло Апельсин, 10 мл»). Запрос из файла
может быть короче, с опечаткой, другим порядком слов, «баня» вместо «ванна».
Парсер такие строки только ПОДСКАЗЫВАЕТ, решение принимает человек.
"""
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.identifier import FUZZY_HINT_THRESHOLD, identify_product

BC_CMP10 = '2000000000015'
BC_CMP30 = '2000000000114'
BC_OIL_LAV = '2000000000251'
BC_OIL_APL = '2000000000183'
BC_WATER_LAV = '2000000000343'
BC_INF_LAV = '2000000000428'
BC_INF_FOREST = '2000000000442'

PRODUCTS = {
    BC_CMP10: {'name': 'Ароматическая композиция АНТИСТРЕСС, 10 мл'},
    BC_CMP30: {'name': 'Ароматическая композиция АНТИСТРЕСС, 30 мл'},
    BC_OIL_LAV: {'name': 'Эфирное масло Лаванда, 10 мл'},
    BC_OIL_APL: {'name': 'Эфирное масло Апельсин, 10 мл'},
    BC_WATER_LAV: {'name': 'Водорастворимое масло Лаванда, 30 мл'},
    BC_INF_LAV: {'name': 'Настой для ванны ЛАВАНДА, 400 мл'},
    BC_INF_FOREST: {'name': 'Настой для ванны ХВОЙНЫЙ ЛЕС, 400 мл'},
}


def _identify(raw_name):
    return identify_product(raw_name, None, PRODUCTS, {})


def test_typo_hints_full_composition_name():
    result = _identify('Антистрес')

    assert result['match_method'] == 'fuzzy_hint'
    assert result['confidence'] >= FUZZY_HINT_THRESHOLD
    assert result['candidate_barcode'] in (BC_CMP10, BC_CMP30)
    assert 'АНТИСТРЕСС' in result['candidate_name']
    # Решение не принято: ШК и товар не подставлены.
    assert result['barcode'] is None


def test_word_order_and_type_words_hint():
    result = _identify('Масло эфирное Апельсин, 10 мл')

    assert result['match_method'] == 'fuzzy_hint'
    assert result['candidate_barcode'] == BC_OIL_APL


def test_banya_vanna_and_word_order_hint():
    result = _identify('Лаванда, настой для бани, 400 мл')

    assert result['match_method'] == 'fuzzy_hint'
    assert result['candidate_barcode'] == BC_INF_LAV


def test_changed_word_hints_infusion():
    result = _identify('Настой для бань ХВОЙНЫЙ ЛЕС, 400 мл')

    assert result['match_method'] == 'fuzzy_hint'
    assert result['candidate_barcode'] == BC_INF_FOREST


def test_volume_filter_still_applies():
    # 30 мл не должно подсказывать масло на 10 мл.
    result = _identify('Эфирное масло Лаванда, 30 мл')

    assert result['match_method'] == 'fuzzy_hint'
    assert result['candidate_barcode'] == BC_WATER_LAV


def test_unrelated_name_has_no_hint():
    result = _identify('Автомобильное колесо')

    assert result['match_method'] == 'unknown'
    assert result.get('candidate_barcode') is None
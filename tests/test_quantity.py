"""Тесты разбора количества — правило 4 SPEC §9 (T1.3).

Описывают ожидаемое поведение `parse_quantity`. Кейсы, где текущий код
расходится со SPEC, помечены xfail(strict=False): баг зафиксирован, набор
остаётся зелёным. Исправление — T2.8 (SPEC §12).
"""
import math

import pandas as pd
import pytest
from app.core.parser_core import MAX_QTY, parse_quantity


class _NotContains:
    """Ожидание: причина есть и НЕ содержит указанный текст."""

    def __init__(self, text: str):
        self.text = text

    def __repr__(self) -> str:
        return f'причина без {self.text!r}'


ANY_NOTE = object()
NOT_EXPLICIT_ZERO = _NotContains('клиент указал 0')

CASES = [
    # --- тип ячейки и обычные целые ---
    pytest.param(3.0, 3, None, id='float-3.0'),
    pytest.param('3.0', 3, None, id='текст-3.0'),

    # --- разделитель тысяч ---
    pytest.param('1 000', 1000, None, id='пробел-тысяч'),
    pytest.param('1\u00a0000', 1000, None, id='неразрывный-пробел'),
    pytest.param('10 000', MAX_QTY, None, id='пробел-десять-тысяч'),
    pytest.param('10 001', 0, 'подозрительно', id='пробел-подозрительно'),

    # --- N.000 / N,000: N > 0 — неоднозначно, N = 0 — явный ноль ---
    pytest.param('1.000', 1, 'неоднозначн', id='точка-неоднозначно'),
    pytest.param('1,000', 1, 'неоднозначн', id='запятая-неоднозначно'),
    pytest.param('3.000', 3, 'неоднозначн', id='три-точка-неоднозначно'),
    pytest.param('0.000', 0, 'клиент указал 0', id='ноль-точка-явный-ноль'),

    # --- единицы ---
    pytest.param('3 шт', 3, None, id='шт'),
    pytest.param('3 шт.', 3, None, id='шт-точка'),
    pytest.param('3 штук', 3, None, id='штук'),
    pytest.param('3 штуки', 3, None, id='штуки'),
    pytest.param('3 упак', 3, None, id='упак'),

    # --- дроби, отрицательные, мусор ---
    pytest.param(2.5, 0, 'дробное', id='дробь-2.5'),
    pytest.param('2,5', 0, 'дробное', id='дробь-запятая'),
    pytest.param(-3, 0, 'отрицательное', id='отрицательное-число'),
    pytest.param(-2.5, 0, 'отрицательное', id='отрицательная-дробь'),
    pytest.param('-3', 0, 'отрицательное', id='отрицательная-строка'),
    pytest.param('abc', 0, 'распознать', id='мусор-abc'),
    pytest.param('nan', 0, ANY_NOTE, id='строка-nan'),
    pytest.param('3 5', 0, ANY_NOTE, id='два-числа-3-5'),

    # --- bool не число ---
    pytest.param(True, 0, ANY_NOTE, id='bool-true'),
    pytest.param(False, 0, NOT_EXPLICIT_ZERO, id='bool-false'),

    # --- пустые значения ---
    pytest.param(None, 0, 'не указано', id='None'),
    pytest.param(math.nan, 0, 'не указано', id='NaN'),
    pytest.param(pd.NA, 0, 'не указано', id='pd.NA'),
    pytest.param('', 0, 'не указано', id='пустая-строка'),
    pytest.param('   ', 0, 'не указано', id='пробелы'),

    # --- явный ноль и граница «подозрительно» ---
    pytest.param(0, 0, 'клиент указал 0', id='явный-ноль'),
    pytest.param('0', 0, 'клиент указал 0', id='строка-ноль'),
    pytest.param(MAX_QTY, MAX_QTY, None, id='граница-10000'),
    pytest.param(MAX_QTY + 1, 0, 'подозрительно', id='подозрительно-10001'),

    # --- граничные случаи T2.8.2 ---
    pytest.param('12 345', 0, 'подозрительно', id='группа-12-345'),
    pytest.param('1 0000', 0, 'распознать', id='группа-1-0000'),
    pytest.param('100 0', 0, 'распознать', id='группа-100-0'),
    pytest.param('0,000', 0, 'клиент указал 0', id='ноль-запятая-явный-ноль'),
    pytest.param('3.00', 3, None, id='нулевая-дробь-два-нуля'),
    pytest.param('3,0000', 3, None, id='нулевая-дробь-четыре-нуля'),
    pytest.param('10000.000', MAX_QTY, 'неоднозначн', id='10000-точка-000'),
    pytest.param('10001.000', 0, 'подозрительно', id='подозрительно-важнее-неоднозначности'),
    pytest.param('True', 0, 'распознать', id='строка-True'),
    pytest.param(float('inf'), 0, 'подозрительно', id='inf'),
    pytest.param('2 коробки', 0, 'распознать', id='коробки'),
    pytest.param('3 штука', 3, None, id='штука'),
]


@pytest.mark.parametrize('value, expected_qty, expected_note', CASES)
def test_parse_quantity(value, expected_qty, expected_note):
    qty, note = parse_quantity(value)

    assert qty == expected_qty

    if expected_note is None:
        assert note is None, f'неожиданная пометка: {note!r}'
    elif expected_note is ANY_NOTE:
        assert note, 'ожидалась непустая причина'
    elif isinstance(expected_note, _NotContains):
        assert note, 'ожидалась непустая причина'
        assert expected_note.text not in note, f'недопустимая пометка: {note!r}'
    else:
        assert note is not None, 'ожидалась причина'
        assert expected_note in note, (
            f'пометка {note!r} не содержит {expected_note!r}'
        )

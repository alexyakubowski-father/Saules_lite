"""Юнит-тесты правил адресов (app.domain.location)."""
import pytest

from app.domain.location import InvalidLocation, normalize, sort_key, validate


def test_normalize_cyrillic_and_spaces():
    assert normalize('  а 12 ') == 'A12'
    assert normalize('в0') == 'B0'
    assert normalize('с5') == 'C5'


def test_validate_rejects_bad_formats():
    for bad in ('', 'A', '12', 'A01', 'AA1', 'A-1'):
        with pytest.raises(InvalidLocation):
            validate(bad)


def test_sort_key_numeric_order():
    codes = ['A10', 'A2', 'B1', 'A1']
    assert sorted(codes, key=sort_key) == ['A1', 'A2', 'A10', 'B1']

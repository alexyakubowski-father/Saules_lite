"""Тесты проверки EAN-13 и нормализации штрих-кодов."""
import pytest
from app.ai.ean import is_valid_ean13, normalize_barcode

VALID = '4813518000013'
INVALID_CHECK = '4813518000014'


def test_valid_ean13():
    assert is_valid_ean13(VALID) is True


def test_valid_ean13_with_separators():
    assert is_valid_ean13('481 3518 000013') is True
    assert is_valid_ean13('481-3518-000013') is True


def test_invalid_check_digit():
    assert is_valid_ean13(INVALID_CHECK) is False


@pytest.mark.parametrize('value', [
    None,
    '',
    '481351800001',      # 12 цифр
    '48135180000133',    # 14 цифр
    '481351800001a',     # не цифра
    '4813518000013.0',   # лишние символы
])
def test_invalid_ean13_values(value):
    assert is_valid_ean13(value) is False


def test_normalize_barcode_strips_spaces_and_hyphens():
    assert normalize_barcode(' 481 3518 000013 ') == VALID
    assert normalize_barcode('481-3518-000013') == VALID


def test_normalize_barcode_returns_digits_without_length_check():
    # Длину проверяет is_valid_ean13, normalize_barcode только чистит.
    assert normalize_barcode('123') == '123'


@pytest.mark.parametrize('value', [None, '', '   ', 'abc', '4813518000013.0'])
def test_normalize_barcode_invalid(value):
    assert normalize_barcode(value) is None

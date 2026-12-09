# wms/core/__init__.py
"""Ядро парсера (v2): чтение файлов, разбор таблицы, идентификация товара.

Чистые функции без SQL и без чтения JSON: каталог, соответствия и шаблон
клиента передаются параметрами. Тяжёлые зависимости ридеров (pdfplumber,
python-docx) импортируются лениво внутри функций.
"""
from .docx_reader import DocxRejected, read_docx
from .file_preview import PreviewError, build_preview, col_letter
from .header_detector import detect_headers
from .identifier import (
    FUZZY_HINT_THRESHOLD,
    calculate_word_similarity,
    extract_volumes,
    identify_product,
    normalize_barcode,
)
from .parser_core import (
    MAX_QTY,
    NO_NAME,
    find_table_end,
    find_table_start,
    parse_quantity,
    process_file,
    process_file_report,
)
from .pdf_reader import PdfRejected, read_pdf
from .table_reader import SUPPORTED_EXTENSIONS, TableReadError, read_table

__all__ = [
    'MAX_QTY',
    'NO_NAME',
    'FUZZY_HINT_THRESHOLD',
    'SUPPORTED_EXTENSIONS',
    'DocxRejected',
    'PdfRejected',
    'PreviewError',
    'TableReadError',
    'build_preview',
    'calculate_word_similarity',
    'col_letter',
    'detect_headers',
    'extract_volumes',
    'find_table_end',
    'find_table_start',
    'identify_product',
    'normalize_barcode',
    'parse_quantity',
    'process_file',
    'process_file_report',
    'read_docx',
    'read_pdf',
    'read_table',
]

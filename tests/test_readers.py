"""T1.6. Ридеры DOCX/PDF и отказы (SPEC §9 п.10).

Готовые образцы из `tests/fixtures/sources` читаются read-only и не меняются.
Файлы без таблицы/сетки и неподдерживаемого расширения генерируются в
`tmp_path`: DOCX — через `python-docx`, PDF — минимальным ручным файлом с
текстовым слоем без линий. PIL для «PDF без сетки» не подходит: картинка не
даёт текстового слоя и попала бы в отказ «это скан», а не «нет сетки».

Контракт: `table_reader.read_table` для DOCX/PDF поднимает `TableReadError`
с понятным сообщением на русском. Текст ячеек PDF не сравниваем: экспорт
разрывает слова («Штрих- код»), это артефакт экспорта, не баг ридера.
"""
from pathlib import Path

import pytest
from app.core.table_reader import TableReadError, read_table


@pytest.fixture(scope='module')
def sources_dir(fixtures_dir: Path) -> Path:
    """Готовые образцы ридеров (read-only)."""
    path = fixtures_dir / 'sources'
    if not path.is_dir():
        pytest.fail(f'Нет каталога образцов: {path}')
    return path


def _error(path: Path) -> str:
    """Ожидает отказ `read_table` и возвращает текст сообщения."""
    with pytest.raises(TableReadError) as exc:
        read_table(path)
    return str(exc.value)


def _write_docx_without_table(path: Path) -> Path:
    """DOCX только из абзацев, без единой таблицы."""
    from docx import Document

    document = Document()
    document.add_paragraph('Заказ № 1')
    document.add_paragraph('500 лаванда — 3 шт')
    document.save(str(path))
    return path


def _write_pdf(path: Path, page_texts: list) -> Path:
    """Минимальный PDF с текстовым слоем без линий.

    `page_texts=[]` даёт PDF без страниц. Шрифт Helvetica, только `Tj`,
    без операторов рисования линий — pdfplumber видит chars, но не edges.
    """
    n_pages = len(page_texts)
    font_id = 3 + n_pages * 2
    kids = ' '.join(f'{3 + i * 2} 0 R' for i in range(n_pages))
    objs = [
        '<< /Type /Catalog /Pages 2 0 R >>',
        f'<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>',
    ]
    for i, text in enumerate(page_texts):
        page_id = 3 + i * 2
        content_id = page_id + 1
        objs.append(
            f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] '
            f'/Resources << /Font << /F1 {font_id} 0 R >> >> '
            f'/Contents {content_id} 0 R >>'
        )
        stream = f'BT /F1 12 Tf 20 150 Td ({text}) Tj ET'
        objs.append(f'<< /Length {len(stream)} >>\nstream\n{stream}\nendstream')
    objs.append('<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>')

    out = bytearray(b'%PDF-1.4\n')
    offsets = [0]
    for idx, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f'{idx} 0 obj\n{body}\nendobj\n'.encode('latin-1')
    xref_pos = len(out)
    size = len(objs) + 1
    out += f'xref\n0 {size}\n'.encode()
    out += b'0000000000 65535 f \n'
    for off in offsets[1:]:
        out += f'{off:010d} 00000 n \n'.encode()
    out += (
        f'trailer\n<< /Size {size} /Root 1 0 R >>\n'
        f'startxref\n{xref_pos}\n%%EOF\n'
    ).encode()
    path.write_bytes(bytes(out))
    return path


# --- чтение DOCX (SPEC §9 п.10) ---

def test_docx_with_table(sources_dir):
    df = read_table(sources_dir / 'order_simple.docx')
    assert df.shape == (7, 4)
    assert any('Итого' in str(v) for v in df.iloc[-1])


def test_docx_complex_table(sources_dir):
    df = read_table(sources_dir / 'order_complex.docx')
    assert df.shape == (7, 8)
    assert any('Итого позиций' in str(v) for v in df.iloc[-2])


def test_docx_large_font_reads(sources_dir):
    df = read_table(sources_dir / 'order_for_scan.docx')
    assert df.shape == (7, 4)


# --- чтение PDF с сеткой (SPEC §9 п.10) ---

def test_pdf_with_grid(sources_dir):
    df = read_table(sources_dir / 'order_complex.pdf')
    # Только форма: экспорт разрывает слова в ячейках («Штрих- код»).
    assert df.shape == (7, 8)


# --- отказы (SPEC §9 п.10: понятное сообщение на русском) ---

def test_scan_pdf_rejected(sources_dir):
    message = _error(sources_dir / 'order_scan.pdf')
    assert 'скан' in message.lower()
    assert 'изображени' in message.lower()


def test_vector_pdf_rejected(sources_dir):
    message = _error(sources_dir / 'order_vector.pdf')
    assert 'векторн' in message.lower()
    assert 'контур' in message.lower()


def test_legacy_doc_rejected(sources_dir):
    message = _error(sources_dir / 'order_legacy.doc')
    assert 'Старый формат Word' in message
    assert '.doc' in message


def test_unsupported_extension_rejected(tmp_path):
    path = tmp_path / 'order.txt'
    path.write_text('hello', encoding='utf-8')
    message = _error(path)
    assert 'не поддерживается' in message
    assert '.txt' in message


def test_docx_without_table_rejected(tmp_path):
    path = _write_docx_without_table(tmp_path / 'no_table.docx')
    message = _error(path)
    assert 'нет таблиц' in message


def test_pdf_without_grid_rejected(tmp_path):
    path = _write_pdf(tmp_path / 'no_grid.pdf', ['Order text without grid lines'])
    message = _error(path)
    assert 'не найдена таблица с сеткой' in message


def test_pdf_without_pages_rejected(tmp_path):
    path = _write_pdf(tmp_path / 'empty_pages.pdf', [])
    message = _error(path)
    assert 'нет страниц' in message

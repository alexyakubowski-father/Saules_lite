"""Новая заявка: загрузка файла, разметка колонок и создание документа.

Авторизации нет: маршруты открыты, внешняя защита — на reverse proxy.
Состояние между шагами — временный файл в `UPLOAD_DIR` и hidden-поля
страницы разметки. SQL — только в `app.data`; создание заявки и разбор
AI-строк — в `app.services.orders`.
"""
import uuid
from pathlib import Path

from flask import (
    Blueprint,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

from app.ai import (
    AIDisabled,
    AIHttpError,
    AIResponseError,
    AITimeout,
    extract_from_image,
    extract_from_pdf,
    extract_from_text,
    is_ai_enabled,
)
from app.core.file_preview import PreviewError, build_preview
from app.core.parser_core import process_file_report
from app.core.table_reader import EXPLICIT_REJECTS
from app.data import name_matches as name_matches_repo
from app.data import orders as orders_repo
from app.data import products as products_repo
from app.data.db import get_engine
from app.services.orders import (
    archive_upload,
    build_items_from_ai,
    create_order,
    set_source_file,
)
from app.uploads import (
    UploadError,
    UploadNotFound,
    get_upload,
    save_upload,
    upload_path,
)

bp = Blueprint('orders_new', __name__)

# Авторизации нет: временный файл заявки принадлежит «системе».
UPLOAD_USER_ID = 0

IMAGE_EXTENSIONS = frozenset({'.jpg', '.jpeg', '.png', '.webp'})

# Ошибки AI-адаптера, которые показываем пользователю как есть.
_AI_ERRORS = (AIDisabled, AITimeout, AIResponseError, AIHttpError)


def _wants_json():
    """Ответ JSON для AJAX-разметки, иначе redirect/flash."""
    if request.is_json:
        return True
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return True
    return request.accept_mimetypes.best == 'application/json'


def _payload():
    """Данные формы: JSON (AJAX) или обычная форма."""
    data = request.get_json(silent=True)
    if isinstance(data, dict):
        return data
    return request.form


def _clean(value):
    """Строка без пробелов по краям; пустая -> None."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_int(value):
    """Целое из строки/числа или None."""
    if value is None:
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _header_fields(payload):
    """Необязательные поля шапки заявки."""
    return {
        'shipment_date': _clean(payload.get('shipment_date')),
        'address': _clean(payload.get('address')),
        'note': _clean(payload.get('note')),
    }


def _force_cols(payload):
    """Роли колонок (1-based) из JSON `force_cols` или полей формы."""
    raw = payload.get('force_cols')
    if isinstance(raw, dict):
        return {
            'name': _parse_int(raw.get('name')),
            'qty': _parse_int(raw.get('qty')),
            'barcode': _parse_int(raw.get('barcode')),
        }
    return {
        'name': _parse_int(payload.get('name_idx')),
        'qty': _parse_int(payload.get('qty_idx')),
        'barcode': _parse_int(payload.get('barcode_idx')),
    }


def _products_dict(conn):
    """Каталог в формате ядра: `{barcode: {'name', 'aliases'}}`."""
    return {
        row.barcode: {'name': row.name, 'aliases': []}
        for row in products_repo.list_all(conn)
        if row.barcode
    }


def _catalog_list(conn):
    """Каталог для AI-адаптера: список пар `(barcode, name)`."""
    return [
        (row.barcode, row.name)
        for row in products_repo.list_all(conn)
        if row.barcode
    ]


def _matches_dict(conn):
    """Сохранённые соответствия в формате ядра: `{normalized_name: barcode}`."""
    return {
        row.normalized_name: row.product_barcode
        for row in name_matches_repo.list_matches(conn)
        if row.normalized_name and row.product_barcode
    }


def _client_names(conn):
    """Ранее введённые клиенты для подсказки в поле «Клиент»."""
    names = {
        row.client_name.strip()
        for row in orders_repo.list_orders(conn)
        if row.client_name and row.client_name.strip()
    }
    return sorted(names, key=str.casefold)


def _selected(preview):
    """Начальное состояние разметки для JS (1-based роли, 0-based шапка)."""
    suggested = preview.get('suggested') or {}
    return {
        'header_row': preview.get('header_row', 0),
        'name': suggested.get('name'),
        'barcode': suggested.get('barcode'),
        'qty': suggested.get('qty'),
    }


def _map_response(meta, client_name, preview, header_fields, *,
                  error=None, status=200):
    """Страница разметки с превью и начальным состоянием."""
    return render_template(
        'map_columns.html',
        preview=preview,
        selected=_selected(preview),
        upload_id=meta.upload_id,
        client_name=client_name,
        filename=meta.original_name,
        header_fields=header_fields,
        error=error,
    ), status


def _form_error(message):
    """Ошибка формы загрузки: flash и возврат к форме."""
    flash(message, 'error')
    return redirect(url_for('orders_new.new'))


def _request_error(message, status=400):
    """Ошибка запроса: JSON для AJAX, иначе flash и возврат к форме."""
    if _wants_json():
        return jsonify({'error': message}), status
    return _form_error(message)


def _map_error(meta, client_name, header_fields, message):
    """Ошибка после загрузки: разметка не теряется."""
    if _wants_json():
        return jsonify({'error': message}), 400
    try:
        preview = build_preview(
            upload_path(meta.upload_id, UPLOAD_USER_ID))
    except (UploadError, PreviewError):
        return _form_error(message)
    return _map_response(
        meta, client_name, preview, header_fields, error=message, status=400)


def _save_raw_upload(file, extension):
    """Сохранить файл с расширением вне `ALLOWED_EXTENSIONS` (изображения).

    `save_upload` пропускает только табличные форматы, поэтому картинки
    кладём во временный каталог сами, с тем же uuid-именем.
    """
    upload_dir = Path(current_app.config['UPLOAD_DIR'])
    upload_dir.mkdir(parents=True, exist_ok=True)
    upload_id = uuid.uuid4().hex
    target = upload_dir / f'{upload_id}{extension}'
    file.save(target)
    return upload_id, target


def _finish_ai_order(result, upload_id, extension):
    """Заархивировать исходник, привязать его к заявке и уйти на карточку."""
    try:
        source_file = archive_upload(upload_id, result.number, extension)
        set_source_file(result.order_id, source_file)
    except OSError as exc:
        flash(
            f'Заявка {result.number} создана, но файл не удалось '
            f'заархивировать: {exc}',
            'error',
        )
    flash(f'Заявка {result.number} создана', 'success')
    return redirect(url_for('orders.show', order_id=result.order_id))


def _create_from_ai(ai_rows, client_name, header_fields, *, source_type,
                    upload_id, extension):
    """Собрать позиции из строк AI и создать заявку."""
    with get_engine().connect() as conn:
        products = _products_dict(conn)
        matches = _matches_dict(conn)

    parsed = build_items_from_ai(None, ai_rows, products, matches)
    try:
        result = create_order(
            client_name, parsed, source_type=source_type, **header_fields,
        )
    except Exception as exc:  # noqa: BLE001 — показываем причину пользователю
        return _form_error(f'Не удалось создать заявку: {exc}')

    return _finish_ai_order(result, upload_id, extension)


@bp.route('/order/new')
def new():
    """Форма новой заявки: клиент, файл или текст сообщения (при AI)."""
    with get_engine().connect() as conn:
        clients = _client_names(conn)
    return render_template(
        'new_order.html',
        clients=clients,
        ai_enabled=is_ai_enabled(),
    )


@bp.route('/order/upload', methods=['POST'])
def upload():
    """Сохранить файл и показать страницу разметки колонок."""
    client_name = _clean(request.form.get('client_name'))
    header_fields = _header_fields(request.form)
    file = request.files.get('file')

    if file is None or not file.filename:
        return _form_error('Выберите файл.')

    extension = Path(file.filename).suffix.lower()
    if extension == '.doc':
        return _form_error(EXPLICIT_REJECTS['.doc'])

    if extension in IMAGE_EXTENSIONS:
        return _upload_image(file, extension, client_name, header_fields)

    try:
        meta = save_upload(file, UPLOAD_USER_ID)
    except UploadError as exc:
        return _form_error(str(exc))

    try:
        path = upload_path(meta.upload_id, UPLOAD_USER_ID)
    except UploadNotFound:
        return _form_error('Файл не найден. Загрузите его заново.')

    if extension == '.pdf':
        try:
            preview = build_preview(path)
        except PreviewError as exc:
            if not is_ai_enabled():
                return _form_error(
                    f'Не удалось прочитать PDF: {exc}. '
                    'Распознавание сканов отключено.'
                )
            return _upload_pdf_ai(meta, path, client_name, header_fields)
        return _map_response(meta, client_name, preview, header_fields)

    try:
        preview = build_preview(path)
    except PreviewError as exc:
        return _form_error(str(exc))

    return _map_response(meta, client_name, preview, header_fields)


def _upload_image(file, extension, client_name, header_fields):
    """Распознать изображение через AI и сразу создать заявку."""
    if not is_ai_enabled():
        return _form_error('Распознавание изображений отключено.')

    upload_id, path = _save_raw_upload(file, extension)
    with get_engine().connect() as conn:
        catalog = _catalog_list(conn)

    try:
        ai_rows = extract_from_image(path, catalog)
    except _AI_ERRORS as exc:
        return _form_error(str(exc))

    return _create_from_ai(
        ai_rows, client_name, header_fields,
        source_type='ai_image', upload_id=upload_id, extension=extension,
    )


def _upload_pdf_ai(meta, path, client_name, header_fields):
    """Распознать скан-PDF через AI и сразу создать заявку."""
    with get_engine().connect() as conn:
        catalog = _catalog_list(conn)

    try:
        ai_rows = extract_from_pdf(path, catalog)
    except _AI_ERRORS as exc:
        return _form_error(str(exc))

    extension = Path(meta.stored_name).suffix.lower()
    return _create_from_ai(
        ai_rows, client_name, header_fields,
        source_type='ai_pdf', upload_id=meta.upload_id, extension=extension,
    )


@bp.route('/order/from-text', methods=['POST'])
def from_text():
    """Создать заявку из текста сообщения (только при включённом AI)."""
    if not is_ai_enabled():
        return _form_error('Распознавание текста отключено.')

    text = _clean(request.form.get('raw_text'))
    if not text:
        return _form_error('Вставьте текст сообщения.')

    client_name = _clean(request.form.get('client_name'))
    header_fields = _header_fields(request.form)

    with get_engine().connect() as conn:
        catalog = _catalog_list(conn)

    try:
        ai_rows = extract_from_text(text, catalog)
    except _AI_ERRORS as exc:
        return _form_error(str(exc))

    with get_engine().connect() as conn:
        products = _products_dict(conn)
        matches = _matches_dict(conn)

    parsed = build_items_from_ai(None, ai_rows, products, matches)
    try:
        result = create_order(
            client_name, parsed, source_type='ai_text', raw_text=text,
            **header_fields,
        )
    except Exception as exc:  # noqa: BLE001 — показываем причину пользователю
        return _form_error(f'Не удалось создать заявку: {exc}')

    flash(f'Заявка {result.number} создана', 'success')
    return redirect(url_for('orders.show', order_id=result.order_id))


@bp.route('/order/create', methods=['POST'])
def create():
    """Обработать файл с учётом разметки и создать заявку."""
    payload = _payload()
    upload_id = _clean(payload.get('upload_id'))
    header_row = _parse_int(payload.get('header_row'))
    force_cols = _force_cols(payload)
    client_name = _clean(payload.get('client_name'))
    header_fields = _header_fields(payload)

    if not upload_id:
        return _request_error('Файл не найден. Загрузите его заново.')

    try:
        meta = get_upload(upload_id, UPLOAD_USER_ID)
        path = upload_path(upload_id, UPLOAD_USER_ID)
    except UploadNotFound:
        return _request_error('Файл не найден. Загрузите его заново.')

    with get_engine().connect() as conn:
        products = _products_dict(conn)
        matches = _matches_dict(conn)

    positions, warnings = process_file_report(
        str(path),
        products=products,
        matches=matches,
        force_cols=force_cols,
        header_row=header_row,
    )
    if positions and 'error' in positions[0]:
        return _map_error(
            meta, client_name, header_fields, positions[0]['error'])

    try:
        result = create_order(
            client_name, positions, source_type='table', **header_fields)
    except Exception as exc:  # noqa: BLE001 — показываем причину пользователю
        return _map_error(meta, client_name, header_fields, str(exc))

    extension = Path(meta.stored_name).suffix.lower()
    try:
        source_file = archive_upload(upload_id, result.number, extension)
        set_source_file(result.order_id, source_file)
    except OSError as exc:
        flash(
            f'Заявка {result.number} создана, но файл не удалось '
            f'заархивировать: {exc}',
            'error',
        )

    redirect_url = url_for('orders.show', order_id=result.order_id)
    if _wants_json():
        return jsonify({
            'order_id': result.order_id,
            'number': result.number,
            'redirect': redirect_url,
            'warnings': warnings,
        }), 201

    flash(f'Заявка {result.number} создана', 'success')
    for warning in warnings:
        flash(warning, 'info')
    return redirect(redirect_url)


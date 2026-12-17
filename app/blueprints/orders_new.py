"""Новая заявка: загрузка файла, разметка колонок и создание документа.

Авторизации нет: маршруты открыты, внешняя защита — на reverse proxy.
Состояние между шагами — временный файл в `UPLOAD_DIR` и hidden-поля
страницы разметки. SQL — только в `app.data`; создание заявки и разбор
AI-строк — в `app.services.orders`.
"""
import json
import tempfile
from pathlib import Path

from flask import (
    Blueprint,
    Response,
    abort,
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
from app.ai.crop import (
    CropError,
    crop_image,
    load_image,
    normalize_rect,
    normalize_strips,
    render_pdf_page_images,
)
from app.ai.images import prepare_image
from app.ai.pdf import DEFAULT_MAX_PAGES, count_pdf_pages, render_pdf_pages
from app.services.ai_settings import get_ai_settings
from app.core.file_preview import PreviewError, build_preview
from app.core.parser_core import process_file_report
from app.core.table_reader import EXPLICIT_REJECTS
from app.data import name_matches as name_matches_repo
from app.data import orders as orders_repo
from app.data import products as products_repo
from app.data.db import get_engine
from app.services.ai_fallback import (
    AIFallbackError,
    extract_table_text,
    table_preview,
)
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


def _form_prefill(payload):
    """Значения формы для повторного показа после ошибки."""
    payload = payload or {}
    return {
        'client_name': _clean(payload.get('client_name')) or '',
        'shipment_date': _clean(payload.get('shipment_date')) or '',
        'address': _clean(payload.get('address')) or '',
        'note': _clean(payload.get('note')) or '',
        'raw_text': _clean(payload.get('raw_text')) or '',
    }


def _render_form(*, error=None, prefill=None, status=200):
    """Показать форму новой заявки с сохранёнными значениями."""
    if prefill is None:
        prefill = _form_prefill({})
    with get_engine().connect() as conn:
        clients = _client_names(conn)
    return render_template(
        'new_order.html',
        clients=clients,
        ai_enabled=is_ai_enabled(),
        prefill=prefill,
        error=error,
    ), status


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


def _form_error(message, *, payload=None, status=200):
    """Ошибка формы: форма рендерится заново с введёнными значениями."""
    if _wants_json():
        return jsonify({'error': message}), 400
    if payload is None:
        payload = request.form
    return _render_form(
        error=message, prefill=_form_prefill(payload), status=status,
    )


def _request_error(message, status=400, *, payload=None):
    """Ошибка запроса: JSON для AJAX, иначе форма с сохранёнными полями."""
    if _wants_json():
        return jsonify({'error': message}), status
    return _form_error(message, payload=payload)


def _map_error(meta, client_name, header_fields, message, *, payload=None):
    """Ошибка после загрузки: разметка или форма не теряются."""
    if _wants_json():
        return jsonify({'error': message}), 400
    try:
        preview = build_preview(
            upload_path(meta.upload_id, UPLOAD_USER_ID))
    except (UploadError, PreviewError):
        if payload is None:
            payload = {
                'client_name': client_name,
                'shipment_date': header_fields.get('shipment_date'),
                'address': header_fields.get('address'),
                'note': header_fields.get('note'),
            }
        return _form_error(message, payload=payload)
    return _map_response(
        meta, client_name, preview, header_fields, error=message, status=400)


def _pdf_crop_info(path):
    """Номера страниц для экрана выделения и предупреждение об усечении."""
    total = count_pdf_pages(path)
    if total <= 0:
        raise ValueError('В PDF нет страниц')
    settings = get_ai_settings()
    max_pages = int(settings.get('max_pages') or DEFAULT_MAX_PAGES)
    limit = min(total, max_pages)
    note = None
    if total > limit:
        note = f'В документе {total} страниц, показаны первые {limit}.'
    return list(range(limit)), note


def _crop_response(meta, client_name, header_fields, *, kind, page_indices,
                   error=None, selection=None, pages_note=None, status=200):
    """Экран выделения области таблицы с сохранёнными полями формы."""
    pages = [
        {
            'page': index,
            'preview_url': url_for(
                'orders_new.crop_preview',
                upload_id=meta.upload_id,
                page=index,
            ),
        }
        for index in page_indices
    ]
    crop_data = {
        'kind': kind,
        'filename': meta.original_name,
        'pages': pages,
        'selection': selection,
    }
    cancel_params = {
        'client_name': client_name or '',
        'shipment_date': header_fields.get('shipment_date') or '',
        'address': header_fields.get('address') or '',
        'note': header_fields.get('note') or '',
    }
    return render_template(
        'crop_table.html',
        upload_id=meta.upload_id,
        client_name=client_name,
        filename=meta.original_name,
        header_fields=header_fields,
        pages=pages,
        pages_note=pages_note,
        error=error,
        crop_data=crop_data,
        cancel_url=url_for('orders_new.new', **cancel_params),
    ), status


def _parse_selection(raw):
    """Разобрать JSON выделения из формы; при ошибке — пустой словарь."""
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _selected_pages(selection, kind, page_indices):
    """Валидные выделения страниц: список `{page, rect, strips}`."""
    if not isinstance(selection, dict):
        return []
    raw_pages = selection.get('pages')
    if not isinstance(raw_pages, list):
        if 'rect' in selection:
            raw_pages = [{
                'page': 0,
                'rect': selection.get('rect'),
                'strips': selection.get('strips'),
            }]
        else:
            raw_pages = []
    allowed = set(page_indices)
    result = []
    seen = set()
    for item in raw_pages:
        if not isinstance(item, dict):
            continue
        page = _parse_int(item.get('page'))
        if page is None:
            page = 0
        if page not in allowed or page in seen:
            continue
        rect = normalize_rect(item.get('rect'))
        if rect is None:
            continue
        strips = normalize_strips(item.get('strips'))
        seen.add(page)
        result.append({'page': page, 'rect': rect, 'strips': strips})
    result.sort(key=lambda item: item['page'])
    if kind == 'image':
        result = [item for item in result if item['page'] == 0][:1]
    return result


def _crop_form_error(message, client_name, header_fields):
    """Ошибка после экрана выделения: форма с сохранёнными полями."""
    payload = {
        'client_name': client_name,
        'shipment_date': header_fields.get('shipment_date'),
        'address': header_fields.get('address'),
        'note': header_fields.get('note'),
    }
    return _form_error(message, payload=payload)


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
                    upload_id, extension, payload=None):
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
        return _form_error(
            f'Не удалось создать заявку: {exc}', payload=payload,
        )

    return _finish_ai_order(result, upload_id, extension)


def _ai_confirm_response(meta, client_name, header_fields, preview, *,
                         error=None, selected=None, status=200):
    """Экран «Что уйдёт в ИИ» с выбором колонок и предпросмотром."""
    columns = preview['columns']
    if selected is None:
        selected = [
            col['index'] for col in columns if not col['is_price']
        ]
    selected = sorted(set(selected))
    confirm_data = {
        'columns': columns,
        'rows': preview['rows'],
        'rows_total': preview['rows_total'],
        'selected': selected,
    }
    cancel_params = {
        'client_name': client_name or '',
        'shipment_date': header_fields.get('shipment_date') or '',
        'address': header_fields.get('address') or '',
        'note': header_fields.get('note') or '',
    }
    return render_template(
        'ai_confirm.html',
        upload_id=meta.upload_id,
        client_name=client_name,
        filename=meta.original_name,
        header_fields=header_fields,
        columns=columns,
        selected=selected,
        preview=preview,
        confirm_data=confirm_data,
        cancel_url=url_for('orders_new.new', **cancel_params),
        error=error,
    ), status


def _selected_columns(values):
    """Индексы включённых колонок из чекбоксов формы."""
    result = []
    seen = set()
    for value in values or ():
        index = _parse_int(value)
        if index is None or index < 0 or index in seen:
            continue
        seen.add(index)
        result.append(index)
    result.sort()
    return result


def _ai_confirm_form_error(message, client_name, header_fields):
    """Ошибка после экрана подтверждения: форма с сохранёнными полями."""
    payload = {
        'client_name': client_name,
        'shipment_date': header_fields.get('shipment_date'),
        'address': header_fields.get('address'),
        'note': header_fields.get('note'),
    }
    return _form_error(message, payload=payload)


def _is_scan_pdf_error(message):
    """True, если ошибка PDF означает скан или отсутствие текстового слоя."""
    text = (message or '').lower()
    return (
        'скан' in text
        or 'нет текстового слоя' in text
        or 'векторные контуры' in text
    )


def _handle_preview_error(meta, path, client_name, header_fields, payload,
                          exc):
    """Ошибка превью: скан PDF — экран выделения, иначе попытка ИИ."""
    message = str(exc)
    extension = Path(meta.stored_name).suffix.lower()
    if extension == '.pdf' and _is_scan_pdf_error(message):
        if not is_ai_enabled():
            return _form_error(
                f'Не могу обработать: не удалось прочитать PDF: {message}. '
                'Распознавание сканов отключено.',
                payload=payload,
            )
        try:
            page_indices, pages_note = _pdf_crop_info(path)
        except Exception as page_exc:
            return _form_error(
                f'Не могу обработать: {page_exc}', payload=payload,
            )
        return _crop_response(
            meta, client_name, header_fields, kind='pdf',
            page_indices=page_indices, pages_note=pages_note,
        )

    if not is_ai_enabled():
        return _form_error(
            f'Не могу обработать: {message}', payload=payload,
        )
    try:
        preview = table_preview(path)
    except AIFallbackError as fallback_exc:
        return _form_error(
            f'Не могу обработать: {fallback_exc}', payload=payload,
        )
    return _ai_confirm_response(meta, client_name, header_fields, preview)


@bp.route('/order/new')
def new():
    """Форма новой заявки: клиент, файл или текст сообщения (при AI)."""
    return _render_form(prefill=_form_prefill(request.args))


@bp.route('/order/upload', methods=['POST'])
def upload():
    """Сохранить файл и показать страницу разметки колонок."""
    client_name = _clean(request.form.get('client_name'))
    header_fields = _header_fields(request.form)
    file = request.files.get('file')

    if file is None or not file.filename:
        return _form_error('Выберите файл.', payload=request.form)

    extension = Path(file.filename).suffix.lower()
    if extension == '.doc':
        return _form_error(EXPLICIT_REJECTS['.doc'], payload=request.form)

    try:
        meta = save_upload(file, UPLOAD_USER_ID)
    except UploadError as exc:
        return _form_error(str(exc), payload=request.form)

    try:
        path = upload_path(meta.upload_id, UPLOAD_USER_ID)
    except UploadNotFound:
        return _form_error(
            'Файл не найден. Загрузите его заново.', payload=request.form,
        )

    if extension in IMAGE_EXTENSIONS:
        if not is_ai_enabled():
            return _form_error(
                'Не могу обработать: ИИ-модуль выключен. '
                'Распознавание изображений отключено.',
                payload=request.form,
            )
        try:
            load_image(path)
        except (OSError, ValueError):
            return _form_error(
                'Не могу обработать: не удалось открыть изображение.',
                payload=request.form,
            )
        return _crop_response(
            meta, client_name, header_fields, kind='image',
            page_indices=[0],
        )

    try:
        preview = build_preview(path)
    except PreviewError as exc:
        return _handle_preview_error(
            meta, path, client_name, header_fields, request.form, exc,
        )

    return _map_response(meta, client_name, preview, header_fields)


@bp.route('/order/crop/<upload_id>/preview')
def crop_preview(upload_id):
    """Предпросмотр изображения или страницы скана PDF для выделения."""
    page = _parse_int(request.args.get('page'))
    if page is None:
        page = 0
    if page < 0:
        abort(404)
    try:
        meta = get_upload(upload_id, UPLOAD_USER_ID)
        path = upload_path(upload_id, UPLOAD_USER_ID)
    except UploadNotFound:
        abort(404)
        return None
    extension = Path(meta.stored_name).suffix.lower()
    if extension in IMAGE_EXTENSIONS:
        if page != 0:
            abort(404)
        try:
            data = prepare_image(path)
        except (OSError, ValueError):
            abort(404)
            return None
        return Response(
            data, mimetype='image/jpeg',
            headers={'Cache-Control': 'no-store'},
        )
    if extension == '.pdf':
        settings = get_ai_settings()
        max_pages = int(settings.get('max_pages') or DEFAULT_MAX_PAGES)
        if page >= max_pages:
            abort(404)
        try:
            pages = render_pdf_pages(path, max_pages=page + 1)
        except Exception:
            abort(404)
            return None
        if len(pages) <= page:
            abort(404)
        return Response(
            pages[page], mimetype='image/jpeg',
            headers={'Cache-Control': 'no-store'},
        )
    abort(404)
    return None


@bp.route('/order/crop', methods=['POST'])
def crop_submit():
    """Распознать выделенную область изображения или скана PDF через ИИ."""
    form = request.form
    client_name = _clean(form.get('client_name'))
    header_fields = _header_fields(form)
    upload_id = _clean(form.get('upload_id'))
    if not upload_id:
        return _form_error(
            'Файл не найден. Загрузите его заново.', payload=form,
        )
    try:
        meta = get_upload(upload_id, UPLOAD_USER_ID)
        path = upload_path(upload_id, UPLOAD_USER_ID)
    except UploadNotFound:
        return _form_error(
            'Файл не найден. Загрузите его заново.', payload=form,
        )

    extension = Path(meta.stored_name).suffix.lower()
    if extension in IMAGE_EXTENSIONS:
        kind = 'image'
        source_type = 'ai_image'
        page_indices = [0]
        pages_note = None
    elif extension == '.pdf':
        kind = 'pdf'
        source_type = 'ai_pdf'
        try:
            page_indices, pages_note = _pdf_crop_info(path)
        except Exception as exc:
            return _form_error(
                f'Не могу обработать: {exc}', payload=form,
            )
    else:
        return _form_error(
            'Не могу обработать: этот файл не является изображением '
            'или сканом PDF.',
            payload=form,
        )

    selection = _parse_selection(form.get('selection'))
    selected = _selected_pages(selection, kind, page_indices)
    if not selected:
        message = (
            'Выделите область таблицы на изображении.'
            if kind == 'image'
            else 'Выделите область таблицы хотя бы на одной странице.'
        )
        return _crop_response(
            meta, client_name, header_fields, kind=kind,
            page_indices=page_indices, error=message, selection=selection,
            pages_note=pages_note,
        )

    if not is_ai_enabled():
        return _crop_form_error(
            'Не могу обработать: ИИ-модуль выключен. Включите его '
            'в настройках.',
            client_name, header_fields,
        )

    try:
        if kind == 'image':
            image = load_image(path)
            cropped_pages = [
                crop_image(image, selected[0]['rect'], selected[0]['strips']),
            ]
        else:
            page_images = render_pdf_page_images(
                path, max_pages=len(page_indices),
            )
            cropped_pages = []
            for item in selected:
                index = item['page']
                if index < 0 or index >= len(page_images):
                    continue
                cropped_pages.append(
                    crop_image(
                        page_images[index], item['rect'], item['strips'],
                    )
                )
            if not cropped_pages:
                raise CropError('Не выделена область таблицы')
    except (CropError, OSError, ValueError) as exc:
        return _crop_response(
            meta, client_name, header_fields, kind=kind,
            page_indices=page_indices,
            error=f'Не могу обработать: {exc}',
            selection=selection, pages_note=pages_note,
        )

    try:
        with get_engine().connect() as conn:
            catalog = _catalog_list(conn)
        with tempfile.TemporaryDirectory() as tmpdir:
            if kind == 'image':
                temp_path = Path(tmpdir) / 'crop.jpg'
                cropped_pages[0].save(
                    temp_path, format='JPEG', quality=95,
                )
                ai_rows = extract_from_image(temp_path, catalog)
            else:
                temp_path = Path(tmpdir) / 'crop.pdf'
                cropped_pages[0].save(
                    temp_path, format='PDF', resolution=144.0,
                    save_all=True, append_images=cropped_pages[1:],
                )
                ai_rows = extract_from_pdf(temp_path, catalog)
    except _AI_ERRORS as exc:
        return _crop_form_error(
            f'Не могу обработать: {exc}', client_name, header_fields,
        )
    except (OSError, ValueError) as exc:
        return _crop_form_error(
            f'Не могу обработать: {exc}', client_name, header_fields,
        )

    return _create_from_ai(
        ai_rows, client_name, header_fields,
        source_type=source_type, upload_id=meta.upload_id,
        extension=extension, payload=form,
    )


@bp.route('/order/from-text', methods=['POST'])
def from_text():
    """Создать заявку из текста сообщения (только при включённом AI)."""
    if not is_ai_enabled():
        return _form_error(
            'Не могу обработать: Распознавание текста отключено.',
            payload=request.form,
        )

    text = _clean(request.form.get('raw_text'))
    if not text:
        return _form_error('Вставьте текст сообщения.', payload=request.form)

    client_name = _clean(request.form.get('client_name'))
    header_fields = _header_fields(request.form)

    with get_engine().connect() as conn:
        catalog = _catalog_list(conn)

    try:
        ai_rows = extract_from_text(text, catalog)
    except _AI_ERRORS as exc:
        return _form_error(
            f'Не могу обработать: {exc}', payload=request.form,
        )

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
        return _form_error(
            f'Не удалось создать заявку: {exc}', payload=request.form,
        )

    flash(f'Заявка {result.number} создана', 'success')
    return redirect(url_for('orders.show', order_id=result.order_id))


@bp.route('/order/ai-confirm')
def ai_confirm():
    """Показать экран «Что уйдёт в ИИ» для файла с текстовым слоем."""
    payload = request.args
    client_name = _clean(payload.get('client_name'))
    header_fields = _header_fields(payload)
    upload_id = _clean(payload.get('upload_id'))
    if not upload_id:
        return _form_error(
            'Файл не найден. Загрузите его заново.', payload=payload,
        )
    try:
        meta = get_upload(upload_id, UPLOAD_USER_ID)
        path = upload_path(upload_id, UPLOAD_USER_ID)
    except UploadNotFound:
        return _form_error(
            'Файл не найден. Загрузите его заново.', payload=payload,
        )

    if not is_ai_enabled():
        return _form_error(
            'Не могу обработать: ИИ-модуль выключен. Включите его '
            'в настройках.',
            payload=payload,
        )

    try:
        preview = table_preview(path)
    except AIFallbackError as fallback_exc:
        return _form_error(
            f'Не могу обработать: {fallback_exc}', payload=payload,
        )
    return _ai_confirm_response(meta, client_name, header_fields, preview)


@bp.route('/order/ai-send', methods=['POST'])
def ai_send():
    """Отправить в ИИ только подтверждённые менеджером колонки."""
    form = request.form
    client_name = _clean(form.get('client_name'))
    header_fields = _header_fields(form)
    upload_id = _clean(form.get('upload_id'))
    if not upload_id:
        return _form_error(
            'Файл не найден. Загрузите его заново.', payload=form,
        )
    try:
        meta = get_upload(upload_id, UPLOAD_USER_ID)
        path = upload_path(upload_id, UPLOAD_USER_ID)
    except UploadNotFound:
        return _form_error(
            'Файл не найден. Загрузите его заново.', payload=form,
        )

    if not is_ai_enabled():
        return _ai_confirm_form_error(
            'Не могу обработать: ИИ-модуль выключен. Включите его '
            'в настройках.',
            client_name, header_fields,
        )

    selected = _selected_columns(form.getlist('columns'))
    try:
        preview = table_preview(path)
    except AIFallbackError as fallback_exc:
        return _form_error(
            f'Не могу обработать: {fallback_exc}', payload=form,
        )

    try:
        text, rows_count = extract_table_text(path, columns=selected)
    except AIFallbackError as fallback_exc:
        return _ai_confirm_response(
            meta, client_name, header_fields, preview,
            error=f'Не могу обработать: {fallback_exc}',
            selected=selected, status=400,
        )

    with get_engine().connect() as conn:
        catalog = _catalog_list(conn)
    try:
        ai_rows = extract_from_text(text, catalog)
    except _AI_ERRORS as exc:
        return _ai_confirm_form_error(
            f'Не могу обработать: {exc}', client_name, header_fields,
        )

    extension = Path(meta.stored_name).suffix.lower()
    return _create_from_ai(
        ai_rows, client_name, header_fields,
        source_type='ai_text', upload_id=meta.upload_id, extension=extension,
        payload=form,
    )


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
        return _request_error(
            'Файл не найден. Загрузите его заново.', payload=payload,
        )

    try:
        meta = get_upload(upload_id, UPLOAD_USER_ID)
        path = upload_path(upload_id, UPLOAD_USER_ID)
    except UploadNotFound:
        return _request_error(
            'Файл не найден. Загрузите его заново.', payload=payload,
        )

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
        error = positions[0]['error']
        if not is_ai_enabled():
            return _map_error(
                meta, client_name, header_fields,
                f'Не могу обработать: {error}', payload=payload,
            )
        try:
            preview = table_preview(path)
        except AIFallbackError as fallback_exc:
            return _map_error(
                meta, client_name, header_fields,
                f'Не могу обработать: {fallback_exc}', payload=payload,
            )
        if _wants_json():
            confirm_url = url_for(
                'orders_new.ai_confirm',
                upload_id=meta.upload_id,
                client_name=client_name or '',
                shipment_date=header_fields.get('shipment_date') or '',
                address=header_fields.get('address') or '',
                note=header_fields.get('note') or '',
            )
            return jsonify({'redirect': confirm_url}), 200
        return _ai_confirm_response(
            meta, client_name, header_fields, preview,
        )

    try:
        result = create_order(
            client_name, positions, source_type='table', **header_fields)
    except Exception as exc:  # noqa: BLE001 — показываем причину пользователю
        return _map_error(
            meta, client_name, header_fields, str(exc), payload=payload,
        )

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


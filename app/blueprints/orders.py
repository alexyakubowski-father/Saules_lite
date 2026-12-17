"""Экран доводки заявки, архив, лист отбора и экспорт в Excel.

Авторизации нет: маршруты открыты, внешняя защита — на reverse proxy.
Правки идут через `app.services.order_edit`; SQL — только в `app.data`.
Изменяющие маршруты отвечают JSON нового состояния, ошибки — `{'error'}`.
Печать и экспорт разрешены только без блокеров (SPEC §2 п.5).
"""
from pathlib import Path

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)

from app import paths
from app.data import order_items as order_items_data
from app.data import orders as orders_data
from app.data.db import get_engine
from app.services import export as export_service
from app.services import order_edit
from app.services import pick_sheet as pick_sheet_service

bp = Blueprint('orders', __name__)

# Подписи типов источника заявки для архива.
SOURCE_TYPE_LABELS = {
    'table': 'Таблица',
    'ai_image': 'Изображение',
    'ai_pdf': 'PDF (скан)',
    'ai_text': 'Текст',
}


def _payload():
    """Данные запроса: JSON-объект или обычная форма."""
    data = request.get_json(silent=True)
    if isinstance(data, dict):
        return data
    return request.form


def _parse_int(value):
    """Целое из строки/числа или None."""
    if value is None:
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _as_bool(value):
    """Булево из JSON/формы (`true`, `1`, `on`)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'on', 'yes')
    return bool(value)


def _error(message, status):
    """JSON-ошибка с кодом."""
    return jsonify({'error': message}), status


def _flash_blockers(blockers):
    """Показать перечень блокеров печати и экспорта."""
    flash('Печать и экспорт заблокированы: устраните проблемы в заявке.',
          'error')
    for blocker in blockers:
        flash(blocker['text'], 'error')


def _run(action):
    """Выполнить действие сервиса и вернуть JSON состояния или ошибку."""
    try:
        state = action()
    except order_edit.OrderNotFound:
        return _error('Заявка не найдена', 404)
    except order_edit.ItemNotFound:
        return _error('Позиция не найдена', 404)
    except order_edit.ProductNotFound as exc:
        return _error(str(exc) or 'Товар не найден', 400)
    except order_edit.InvalidQuantity as exc:
        return _error(str(exc) or 'Некорректное количество', 400)
    return jsonify(state), 200


def _uploads_root():
    """Корень каталога `uploads/` (рядом с временными загрузками)."""
    upload_dir = current_app.config.get('UPLOAD_DIR')
    if upload_dir:
        return Path(upload_dir).parent
    return paths.BASE_DIR / 'uploads'


def _source_path(source_file):
    """Путь к исходнику внутри `uploads/` или None.

    `source_file` хранится как `uploads/archive/<номер><ext>`; ведущий
    `uploads` отбрасывается, остальное разрешается от корня `uploads/`.
    Абсолютные пути и выход за корень отклоняются.
    """
    if not source_file:
        return None
    relative = Path(source_file)
    if relative.is_absolute():
        return None
    parts = relative.parts
    if parts and parts[0] == 'uploads':
        relative = Path(*parts[1:])
    root = _uploads_root().resolve()
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    if not candidate.is_file():
        return None
    return candidate


@bp.route('/order/<int:order_id>')
def show(order_id):
    """Страница доводки: шапка, позиции, блокеры, split-view."""
    try:
        state = order_edit.get_draft(order_id)
    except order_edit.OrderNotFound:
        abort(404)
        return None
    return render_template('order_draft.html', state=state)


@bp.route('/order/<int:order_id>/items/<int:item_id>/quantity',
          methods=['POST'])
def item_quantity(order_id, item_id):
    """Правка заказанного количества."""
    payload = _payload()
    quantity = _parse_int(payload.get('quantity'))
    if quantity is None:
        return _error('Количество должно быть целым числом', 400)
    return _run(
        lambda: order_edit.set_item_quantity(order_id, item_id, quantity))


@bp.route('/order/<int:order_id>/items/<int:item_id>/product',
          methods=['POST'])
def item_product(order_id, item_id):
    """Выбор товара вручную (с опцией «Запомнить соответствие»)."""
    payload = _payload()
    product_id = _parse_int(payload.get('product_id'))
    if product_id is None:
        return _error('Товар не выбран', 400)
    remember = _as_bool(payload.get('remember'))
    return _run(
        lambda: order_edit.set_item_product(
            order_id, item_id, product_id, remember=remember))


@bp.route('/order/<int:order_id>/items/<int:item_id>/confirm-candidate',
          methods=['POST'])
def item_confirm_candidate(order_id, item_id):
    """Принять подсказку кандидата как товар."""
    return _run(lambda: order_edit.confirm_candidate(order_id, item_id))


@bp.route('/order/<int:order_id>/items/<int:item_id>/ai-confirm',
          methods=['POST'])
def item_ai_confirm(order_id, item_id):
    """Подтвердить строку ИИ (`ai_confirmed=1`)."""
    return _run(lambda: order_edit.confirm_item(order_id, item_id))


@bp.route('/order/<int:order_id>/ai-confirm-matched', methods=['POST'])
def ai_confirm_matched(order_id):
    """Подтвердить все совпавшие строки ИИ (`ai_check='match'`)."""
    return _run(lambda: order_edit.confirm_all_matched(order_id))


@bp.route('/order/<int:order_id>/items/<int:item_id>/remove',
          methods=['POST'])
def item_remove(order_id, item_id):
    """Мягкое удаление позиции."""
    return _run(lambda: order_edit.set_item_removed(order_id, item_id, True))


@bp.route('/order/<int:order_id>/items/<int:item_id>/restore',
          methods=['POST'])
def item_restore(order_id, item_id):
    """Возврат мягко удалённой позиции."""
    return _run(lambda: order_edit.set_item_removed(order_id, item_id, False))


@bp.route('/order/<int:order_id>/header', methods=['POST'])
def header(order_id):
    """Правка шапки: клиент, адрес, дата отгрузки, примечание."""
    payload = _payload()
    return _run(
        lambda: order_edit.update_header(
            order_id,
            client_name=payload.get('client_name'),
            address=payload.get('address'),
            shipment_date=payload.get('shipment_date'),
            note=payload.get('note'),
        ))


@bp.route('/order/<int:order_id>/catalog')
def catalog(order_id):
    """Поиск товара по каталогу для ручного выбора (имя/ШК)."""
    with get_engine().connect() as conn:
        if orders_data.get_order(conn, order_id) is None:
            abort(404)
    query = (request.args.get('q') or '').strip()
    return jsonify({'items': order_edit.search_products(query)})


@bp.route('/orders')
def index():
    """Архив заявок: поиск по номеру/клиенту и ссылки на печать/экспорт."""
    query = (request.args.get('q') or '').strip()

    with get_engine().connect() as conn:
        rows = orders_data.list_orders(conn, search=query)
        orders = []
        for row in rows:
            items = order_items_data.list_items(conn, row.id)
            active = [item for item in items if not item.is_removed]
            source_type = row.source_type or 'table'
            orders.append({
                'id': row.id,
                'number': row.number,
                'created_at': row.created_at or '',
                'client_name': row.client_name or '',
                'positions': sum(
                    1 for item in active if (item.ordered_qty or 0) > 0
                ),
                'units': sum(item.ordered_qty or 0 for item in active),
                'source_label': SOURCE_TYPE_LABELS.get(
                    source_type, source_type),
            })

    return render_template('orders_list.html', orders=orders, query=query)


@bp.route('/order/<int:order_id>/pick-sheet')
def pick_sheet(order_id):
    """Лист отбора для печати (A4). При блокерах — назад на доводку."""
    try:
        data = pick_sheet_service.build_pick_sheet(order_id)
    except pick_sheet_service.PickSheetNotFound:
        abort(404)
        return None
    except pick_sheet_service.PickSheetBlocked as exc:
        _flash_blockers(exc.blockers)
        return redirect(url_for('orders.show', order_id=order_id))
    return render_template('pick_sheet.html', **data)


@bp.route('/order/<int:order_id>/export')
def export(order_id):
    """Скачать заявку в Excel. При блокерах — назад на доводку."""
    try:
        output, filename = export_service.export_order(order_id)
    except export_service.ExportNotFound:
        abort(404)
        return None
    except export_service.ExportBlocked as exc:
        _flash_blockers(exc.blockers)
        return redirect(url_for('orders.show', order_id=order_id))

    return send_file(
        output,
        mimetype=(
            'application/vnd.openxmlformats-officedocument'
            '.spreadsheetml.sheet'
        ),
        as_attachment=True,
        download_name=filename,
    )


@bp.route('/order/<int:order_id>/source')
def source(order_id):
    """Отдать исходный файл из архива, только если он внутри `uploads/`."""
    with get_engine().connect() as conn:
        order = orders_data.get_order(conn, order_id)
    if order is None:
        abort(404)
        return None
    if order.source_type == 'ai_text':
        abort(404)
        return None
    path = _source_path(order.source_file)
    if path is None:
        abort(404)
    return send_file(path)

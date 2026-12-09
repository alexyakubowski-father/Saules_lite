"""Экран «Адреса и порядок обхода».

Назначение адреса одной строкой (JSON, Enter), групповое назначение,
порядок зон, экспорт и импорт адресов в Excel. Авторизации нет; SQL —
только в `app.data`, нормализация адреса — в `app.domain.location`.
"""
from io import BytesIO

from flask import (
    Blueprint,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)

from app.data import locations as locations_repo
from app.data import products as products_repo
from app.data.db import get_engine
from app.domain.location import InvalidLocation, normalize, validate
from app.services import locations as locations_service
from app.uploads import UploadError, get_upload, save_upload, upload_path

bp = Blueprint('admin_locations', __name__, url_prefix='/admin/locations')

XLSX_MIMETYPE = (
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
)
# Авторизации нет: временный файл импорта принадлежит «системе».
UPLOAD_USER_ID = 0


def _filters():
    """Фильтры экрана из query-параметров."""
    return {
        'search': (request.args.get('search') or '').strip(),
        'only_unassigned': request.args.get('unassigned') == '1',
    }


def _render_index(**extra):
    """Общий рендер экрана: фильтры, таблица, счётчик, зоны."""
    filters = _filters()
    with get_engine().connect() as conn:
        rows = products_repo.list_with_locations(conn, **filters)
        assigned, total = products_repo.location_stats(conn)
        zones = [zone for zone in locations_repo.list_zones(conn) if zone.zone]
    return render_template(
        'admin/locations.html',
        rows=rows,
        filters=filters,
        assigned=assigned,
        total=total,
        zones=zones,
        **extra,
    )


@bp.route('/')
def index():
    """Таблица каталога с адресами и фильтрами."""
    return _render_index()


@bp.route('/assign', methods=['POST'])
def assign():
    """Назначить или очистить адрес одной строки (JSON для Enter)."""
    data = request.get_json(silent=True)
    if data is None:
        data = request.form
    try:
        product_id = int(data.get('product_id'))
    except (TypeError, ValueError):
        return jsonify({'error': 'Не указан товар'}), 400

    code = normalize(data.get('code'))
    if code:
        try:
            validate(code)
        except InvalidLocation as exc:
            return jsonify({'error': str(exc)}), 400

    with get_engine().connect() as conn:
        if products_repo.get_by_id(conn, product_id) is None:
            return jsonify({'error': 'Товар не найден'}), 404

    locations_service.assign_location(product_id, code)
    return jsonify({'ok': True, 'product_id': product_id, 'code': code})


@bp.route('/assign-bulk', methods=['POST'])
def assign_bulk():
    """Групповое назначение адреса по отмеченным товарам."""
    product_ids = []
    for value in request.form.getlist('product_ids'):
        try:
            product_ids.append(int(value))
        except (TypeError, ValueError):
            continue

    code = normalize(request.form.get('code'))
    if code:
        try:
            validate(code)
        except InvalidLocation as exc:
            flash(str(exc), 'error')
            return redirect(url_for('admin_locations.index'))
    if not product_ids:
        flash('Не отмечено ни одного товара', 'error')
        return redirect(url_for('admin_locations.index'))

    count = locations_service.assign_bulk(product_ids, code)
    action = 'назначен' if code else 'очищен'
    flash(f'Адрес {action} для {count} товаров', 'success')
    return redirect(url_for('admin_locations.index'))


@bp.route('/export')
def export():
    """Выгрузить каталог с адресами в Excel."""
    with get_engine().connect() as conn:
        payload = locations_service.export_locations(conn)
    return send_file(
        BytesIO(payload),
        mimetype=XLSX_MIMETYPE,
        as_attachment=True,
        download_name='locations.xlsx',
    )


@bp.route('/import', methods=['POST'])
def import_view():
    """Загрузить xlsx и показать предпросмотр изменений (БД не меняется)."""
    file = request.files.get('file')
    if file is None or not file.filename:
        flash('Выберите файл .xlsx', 'error')
        return redirect(url_for('admin_locations.index'))
    if not file.filename.lower().endswith('.xlsx'):
        flash('Поддерживается только формат .xlsx', 'error')
        return redirect(url_for('admin_locations.index'))

    try:
        meta = save_upload(file, UPLOAD_USER_ID)
    except UploadError as exc:
        flash(str(exc), 'error')
        return redirect(url_for('admin_locations.index'))

    try:
        with get_engine().connect() as conn:
            preview = locations_service.read_import(
                upload_path(meta.upload_id, UPLOAD_USER_ID), conn)
    except locations_service.LocationsError as exc:
        flash(str(exc), 'error')
        return redirect(url_for('admin_locations.index'))

    return _render_index(
        preview=preview,
        upload_id=meta.upload_id,
        source_name=meta.original_name,
    )


@bp.route('/import/apply', methods=['POST'])
def import_apply():
    """Применить валидные строки загруженного файла одной транзакцией."""
    upload_id = request.form.get('upload_id') or ''
    try:
        meta = get_upload(upload_id, UPLOAD_USER_ID)
        with get_engine().connect() as conn:
            preview = locations_service.read_import(
                upload_path(meta.upload_id, UPLOAD_USER_ID), conn)
    except (UploadError, locations_service.LocationsError) as exc:
        flash(str(exc), 'error')
        return redirect(url_for('admin_locations.index'))

    assigned, cleared = locations_service.apply_import(preview.rows)
    flash(
        f'Импорт применён: назначено {assigned}, очищено {cleared}, '
        f'пропущено с ошибками {len(preview.errors)}.',
        'success',
    )
    return redirect(url_for('admin_locations.index'))


@bp.route('/zones', methods=['GET', 'POST'])
def zones():
    """Ручной порядок обхода зон."""
    if request.method == 'POST':
        zone_names = request.form.getlist('zone')
        orders = request.form.getlist('order')
        pairs = []
        for zone, raw_order in zip(zone_names, orders):
            raw_order = (raw_order or '').strip()
            try:
                sort_order = int(raw_order) if raw_order else None
            except ValueError:
                sort_order = None
            pairs.append((zone, sort_order))
        locations_service.save_zone_order(pairs)
        flash('Порядок зон сохранён', 'success')
        return redirect(url_for('admin_locations.index'))
    return _render_index(focus_zones=True)

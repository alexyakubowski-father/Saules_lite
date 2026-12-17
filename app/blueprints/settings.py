"""Экран настроек: каталог (добавление/удаление) и ИИ-модуль.

Авторизации нет; SQL — только в `app.data`. Время — `app.clock.now()`.
"""
from flask import Blueprint, flash, redirect, render_template, request, url_for

from app.core.identifier import normalize_barcode
from app.data import locations as locations_repo
from app.data import order_items as order_items_repo
from app.data import products as products_repo
from app.data.db import get_engine, transaction
from app.domain.location import InvalidLocation, normalize, validate
from app.services import ai_settings as ai_settings_service

bp = Blueprint('settings', __name__, url_prefix='/settings')


def _render_settings(**extra):
    """Общий рендер: каталог с поиском и текущие настройки ИИ."""
    search = (request.args.get('search') or '').strip()
    with get_engine().connect() as conn:
        rows = products_repo.list_with_locations(conn, search=search or None)
        total = products_repo.count(conn)
    ai = ai_settings_service.get_ai_settings()
    return render_template(
        'settings.html',
        rows=rows,
        total=total,
        search=search,
        ai=ai,
        has_key=bool(str(ai['api_key'] or '').strip()),
        key_masked=ai_settings_service.mask_key(ai['api_key']),
        **extra,
    )


@bp.route('/', strict_slashes=False)
def index():
    """Страница настроек."""
    return _render_settings()


@bp.route('/catalog/add', methods=['POST'])
def catalog_add():
    """Добавить товар в каталог."""
    raw_barcode = (request.form.get('barcode') or '').strip()
    name = (request.form.get('name') or '').strip()
    group_name = (request.form.get('group_name') or '').strip() or None
    subgroup_name = (request.form.get('subgroup_name') or '').strip() or None
    packing = (request.form.get('packing') or '').strip() or None
    raw_address = (request.form.get('address') or '').strip()

    barcode = normalize_barcode(raw_barcode)
    if not barcode:
        flash('Укажите корректный ШК: 13 цифр', 'error')
        return redirect(url_for('settings.index'))
    if not name:
        flash('Укажите название товара', 'error')
        return redirect(url_for('settings.index'))

    code = normalize(raw_address)
    if code:
        try:
            validate(code)
        except InvalidLocation as exc:
            flash(str(exc), 'error')
            return redirect(url_for('settings.index'))

    with transaction(get_engine()) as conn:
        if products_repo.get_by_barcode(conn, barcode) is not None:
            flash(f'Товар с ШК {barcode} уже есть в каталоге', 'error')
            return redirect(url_for('settings.index'))
        location_id = (
            locations_repo.get_or_create_location(conn, code) if code else None
        )
        products_repo.insert_product(
            conn,
            barcode=barcode,
            name=name,
            group_name=group_name,
            subgroup_name=subgroup_name,
            packing=packing,
            location_id=location_id,
        )

    flash(f'Товар «{name}» добавлен в каталог', 'success')
    return redirect(url_for('settings.index'))


@bp.route('/catalog/<int:product_id>/delete', methods=['POST'])
def catalog_delete(product_id):
    """Удалить товар, если он не используется в заявках."""
    with transaction(get_engine()) as conn:
        product = products_repo.get_by_id(conn, product_id)
        if product is None:
            flash('Товар не найден', 'error')
            return redirect(url_for('settings.index'))
        used = order_items_repo.count_by_product(conn, product_id)
        if used:
            flash(
                f'Товар «{product.name}» используется в заявках ({used} поз.) — '
                'удаление запрещено',
                'error',
            )
            return redirect(url_for('settings.index'))
        products_repo.delete_product(conn, product_id)
        product_name = product.name

    flash(f'Товар «{product_name}» удалён', 'success')
    return redirect(url_for('settings.index'))


@bp.route('/ai/save', methods=['POST'])
def ai_save():
    """Сохранить настройки ИИ или очистить ключ отдельной кнопкой."""
    clear_key = request.form.get('clear_api_key') == '1'

    enabled = None
    if 'enabled' in request.form:
        enabled = '1' in request.form.getlist('enabled')

    api_key = None
    if clear_key:
        api_key = ''
    elif 'api_key' in request.form:
        raw_key = (request.form.get('api_key') or '').strip()
        if raw_key:
            api_key = raw_key

    kwargs = {
        'enabled': enabled,
        'api_key': api_key,
        'model': (
            request.form.get('model') if 'model' in request.form else None
        ),
        'base_url': (
            request.form.get('base_url') if 'base_url' in request.form else None
        ),
        'timeout': (
            request.form.get('timeout') if 'timeout' in request.form else None
        ),
        'max_pages': (
            request.form.get('max_pages') if 'max_pages' in request.form else None
        ),
    }
    try:
        result = ai_settings_service.set_ai_settings(**kwargs)
    except ValueError as exc:
        flash(str(exc), 'error')
        return redirect(url_for('settings.index'))

    if clear_key:
        if result['changed']:
            flash('Ключ ИИ очищен', 'success')
        else:
            flash('Ключ ИИ уже пуст', 'info')
    elif result['changed']:
        flash('Настройки ИИ сохранены', 'success')
    else:
        flash('Настройки ИИ не изменились', 'info')
    return redirect(url_for('settings.index'))


@bp.route('/ai/test', methods=['POST'])
def ai_test():
    """Проверить связь с ИИ-сервисом по сохранённым настройкам."""
    ok, message = ai_settings_service.test_connection()
    flash(message, 'success' if ok else 'error')
    return redirect(url_for('settings.index'))

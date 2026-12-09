"""Экран «Справочник»: список товаров и импорт каталога из xlsx.

Авторизации нет: маршруты открыты, внешняя защита — на reverse proxy.
SQL — только в `app.data`; разбор файла — в `app.services.catalog`.
"""
from flask import (
    Blueprint,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)

from app.data import products as products_repo
from app.data.db import get_engine
from app.services.catalog import CatalogImportError, import_catalog

bp = Blueprint('admin_catalog', __name__, url_prefix='/admin/catalog')


def _render(**extra):
    """Общий рендер: список товаров и их количество."""
    with get_engine().connect() as conn:
        rows = products_repo.list_with_locations(conn)
        total = products_repo.count(conn)
    return render_template(
        'admin/catalog.html', rows=rows, total=total, **extra)


@bp.route('/')
def index():
    """Список товаров и форма загрузки каталога."""
    return _render()


@bp.route('/upload', methods=['POST'])
def upload():
    """Импортировать каталог из загруженного xlsx."""
    file = request.files.get('file')
    if file is None or not file.filename:
        flash('Выберите файл каталога в формате .xlsx', 'error')
        return redirect(url_for('admin_catalog.index'))
    if not file.filename.lower().endswith('.xlsx'):
        flash('Поддерживается только формат .xlsx', 'error')
        return redirect(url_for('admin_catalog.index'))

    file.stream.seek(0)
    try:
        summary = import_catalog(file.stream)
    except CatalogImportError as exc:
        flash(str(exc), 'error')
        return redirect(url_for('admin_catalog.index'))

    flash(
        f'Каталог импортирован: всего {summary["total"]}, '
        f'новых {summary["inserted"]}, обновлено {summary["updated"]}.',
        'success',
    )
    return redirect(url_for('admin_catalog.index'))

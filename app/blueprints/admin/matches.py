"""Экран «Соответствия»: список сохранённых пар и удаление.

Авторизации нет; SQL — только в `app.data`.
"""
from flask import Blueprint, flash, redirect, render_template, request, url_for

from app.services import matches as matches_service

bp = Blueprint('admin_matches', __name__, url_prefix='/admin/matches')


@bp.route('/')
def index():
    """Список соответствий с поиском по названию/ШК."""
    query = (request.args.get('search') or '').strip()
    rows = matches_service.list_matches(query or None)
    return render_template('admin/matches.html', rows=rows, query=query)


@bp.route('/<int:match_id>/delete', methods=['POST'])
def delete(match_id):
    """Удалить ошибочное соответствие."""
    if matches_service.delete_match(match_id):
        flash('Соответствие удалено', 'success')
    else:
        flash('Соответствие не найдено', 'error')
    return redirect(url_for('admin_matches.index'))

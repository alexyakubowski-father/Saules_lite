"""Тесты экрана соответствий: список, поиск, удаление."""
import pytest

from app import create_app
from app.data import name_matches as name_matches_repo
from app.data import products as products_repo
from app.data.db import get_engine, transaction


@pytest.fixture()
def app(tmp_path):
    return create_app(overrides={
        'SECRET_KEY': 'test-secret',
        'DB_PATH': str(tmp_path / 'lite.db'),
        'UPLOAD_DIR': str(tmp_path / 'uploads'),
        'LOG_FILE': str(tmp_path / 'app.log'),
    })


def _seed_match(app, raw_name='Мыло 500', normalized='мыло 500',
                barcode='2000000000015', product_name='Мыло 500 мл'):
    with transaction(get_engine(app)) as conn:
        _, product_id = products_repo.insert_or_update(
            conn, barcode=barcode, name=product_name,
        )
        match_id = name_matches_repo.insert_match(
            conn,
            raw_name=raw_name,
            normalized_name=normalized,
            product_id=product_id,
            created_at='2026-12-09 10:00:00',
        )
    return match_id


def test_list_matches(app):
    _seed_match(app)
    client = app.test_client()

    response = client.get('/admin/matches/')

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert 'Мыло 500' in body
    assert 'Мыло 500 мл' in body


def test_search_matches(app):
    _seed_match(app, raw_name='Мыло 500', normalized='мыло 500')
    _seed_match(
        app, raw_name='Гель 1л', normalized='гель 1л',
        barcode='2000000000022', product_name='Гель 1л',
    )
    client = app.test_client()

    response = client.get('/admin/matches/?search=гель')

    body = response.get_data(as_text=True)
    assert 'Гель 1л' in body
    assert 'Мыло 500' not in body


def test_delete_match(app):
    match_id = _seed_match(app)
    client = app.test_client()

    response = client.post(f'/admin/matches/{match_id}/delete')

    assert response.status_code == 302
    with get_engine(app).connect() as conn:
        assert name_matches_repo.get_match(conn, 'мыло 500') is None

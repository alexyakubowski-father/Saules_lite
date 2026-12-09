"""CLI: уборка временных загруженных файлов."""
import click
from flask.cli import with_appcontext

from app.uploads import cleanup_uploads


@click.command('cleanup-uploads')
@click.option(
    '--hours', type=float, default=None,
    help='Удалять файлы старше N часов (по умолчанию из конфига, 24).',
)
@with_appcontext
def cleanup_uploads_command(hours):
    """Удалить брошенные загруженные файлы старше N часов."""
    removed = cleanup_uploads(ttl_hours=hours)
    click.echo(f'Удалено файлов: {removed}')


def register_cli(app):
    """Зарегистрировать команды в приложении."""
    app.cli.add_command(cleanup_uploads_command)

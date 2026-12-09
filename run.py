"""Точка запуска приложения saules_lite."""
from app import create_app


def main():
    app = create_app()
    app.run(host='127.0.0.1', port=app.config['PORT'], debug=False)


if __name__ == '__main__':
    main()

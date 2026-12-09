# Выкатка saules_lite как службы systemd

> **Внимание.** Эти файлы только подготовлены. На сервере их **не применять
> без явной команды пользователя**. Установка ниже — инструкция, а не
> автоматическое действие.

WSGI-сервер — **gunicorn** (Linux). Он добавлен в `requirements.txt`
диапазоном `gunicorn>=21.2,<24`: 21.2 — первый релиз с поддержкой Python 3.12,
верхняя граница `<24` фиксирует мажорную ветку. В `venv` разработки gunicorn
может отсутствовать — на сервере он ставится при выкатке.

## Ограничения

- **Один воркер** (`--workers 1`). SQLite в режиме WAL допускает одного
  писателя; один воркер снимает лишнюю конкуренцию за блокировки.
- **Потоки** (`--threads 4`) дают параллельную обработку запросов без второго
  процесса.
- **SQLite (WAL).** База — файл `data/saules_lite.db`. Резервное копирование
  и обновление — отдельные задачи (см. ниже).
- **Авторизации в приложении нет.** Доступ закрывается `basic_auth` на уровне
  Caddy (см. «Публичный доступ»).

## Установка

1. Создать `.env` из `.env.example` и задать `SECRET_KEY`:

   ```sh
   cd /home/admin/saules_lite
   cp .env.example .env
   # отредактировать .env: SECRET_KEY=<длинная случайная строка>
   chmod 600 .env
   ```

   Файл читается systemd как `EnvironmentFile`, поэтому формат — строки
   `KEY=value` без `export` и без подстановок оболочки. Приложение `.env`
   автоматически не читает.

2. Установить зависимости в `venv` (включая gunicorn):

   ```sh
   venv/bin/pip install -r requirements.txt
   ```

   Миграция схемы не нужна: таблицы (6 штук) создаются при старте
   `create_app()` → `init_db()`.

3. Установить юнит и запустить службу:

   ```sh
   sudo cp deploy/saules.service /etc/systemd/system/saules.service
   sudo systemctl daemon-reload
   sudo systemctl enable --now saules.service
   ```

4. Проверить, что приложение отвечает:

   ```sh
   curl -fsS http://127.0.0.1:9120/health   # ожидается: ok
   ```

5. Смотреть логи:

   ```sh
   journalctl -u saules.service -f
   ```

## Обновление

Кратко: остановить службу → резервная копия → обновить код и зависимости →
запустить → проверить `/health`. Полный порядок с откатом — в
`deploy/UPDATE.md`.

## Проверка юнит-файла

Перед установкой можно проверить синтаксис:

```sh
systemd-analyze verify deploy/saules.service
```

Предупреждения о несуществующих путях (`venv/bin/gunicorn`, `.env`) на машине
разработки ожидаемы — на сервере эти пути есть.

## Резервные копии

`deploy/backup.sh` делает безопасный снимок SQLite (`.backup`, корректно
учитывает WAL) и архив `uploads/`, затем удаляет старые пары копий. Если
`sqlite3` CLI не установлен, снимок делается через модуль `sqlite3` Python
(фолбэк). Параметры — переменные окружения:

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `DB_PATH` | `data/saules_lite.db` | База для копирования |
| `BACKUP_DIR` | `/home/admin/backups/saules_lite` | Каталог копий и `backup.log` |
| `UPLOAD_DIR` | `uploads` | Каталог загрузок для архива |
| `KEEP` | `14` | Сколько последних пар хранить |

Относительные пути считаются от корня проекта. Имена:
`saules_lite-YYYYmmdd-HHMMSS.db` и
`saules_lite-YYYYmmdd-HHMMSS-uploads.tar.gz`. Журнал —
`BACKUP_DIR/backup.log`. Права на создаваемые файлы ограничены `umask 077`.

### Установка таймера

Ежедневный запуск в 03:30 (при пропуске — сразу после включения машины):

```sh
sudo cp deploy/backup.service deploy/backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now backup.timer
```

Проверить расписание и последний запуск:

```sh
systemctl list-timers backup.timer
journalctl -u backup.service -n 50 --no-pager
```

### Ручной запуск

```sh
cd /home/admin/saules_lite
deploy/backup.sh
```

Для другого места или срока хранения:

```sh
BACKUP_DIR=/mnt/backup/saules_lite KEEP=30 deploy/backup.sh
```

### Восстановление

1. Остановить службу: `sudo systemctl stop saules.service`.
2. Сохранить текущую базу на случай отката и убрать WAL-хвосты:

   ```sh
   cd /home/admin/saules_lite
   mv data/saules_lite.db data/saules_lite.db.broken
   rm -f data/saules_lite.db-wal data/saules_lite.db-shm
   ```

3. Скопировать нужный снимок на место базы:

   ```sh
   cp /home/admin/backups/saules_lite/saules_lite-YYYYmmdd-HHMMSS.db data/saules_lite.db
   chown admin:admin data/saules_lite.db
   chmod 600 data/saules_lite.db
   ```

4. При необходимости восстановить загрузки:

   ```sh
   rm -rf uploads
   tar -xzf /home/admin/backups/saules_lite/saules_lite-YYYYmmdd-HHMMSS-uploads.tar.gz -C .
   chown -R admin:admin uploads
   ```

5. Запустить службу и проверить: `sudo systemctl start saules.service`,
   затем `curl -fsS http://127.0.0.1:9120/health` (ожидается `ok`).

## Публичный доступ

Публичный адрес закрыт `basic_auth` на уровне Caddy. Пример конфигурации —
`deploy/Caddyfile.example` (Caddy v2). Файл **не применяется автоматически**.

### Применение

1. Сгенерировать bcrypt-хэш пароля и подставить его в блок `basic_auth`
   примера вместо заглушки:

   ```sh
   caddy hash-password --plaintext 'ваш-пароль'
   ```

2. Заменить домен-заглушку `example.org` на свой, проверить конфигурацию и
   установить её:

   ```sh
   cd /home/admin/saules_lite
   caddy validate --config deploy/Caddyfile.example --adapter caddyfile
   sudo cp deploy/Caddyfile.example /etc/caddy/Caddyfile
   sudo systemctl reload caddy
   ```

### Предупреждение о HSTS

Пример включает `Strict-Transport-Security`. После первого ответа браузер
запомнит требование HTTPS для домена на срок `max-age` и будет открывать
только HTTPS. Откат к HTTP после этого затруднён — включайте осознанно.

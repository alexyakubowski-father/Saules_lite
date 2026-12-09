# Обновление saules_lite и откат

Порядок обновления работающей службы `saules.service` и возврата к
предыдущей версии. Установка службы, резервное копирование и публичный
доступ описаны в `deploy/README.md`.

Все команды выполняются из корня проекта:

```sh
cd /home/admin/saules_lite
```

## Что нужно перед обновлением

- Служба установлена по `deploy/README.md` (юнит `saules.service`,
  `EnvironmentFile=/home/admin/saules_lite/.env`, gunicorn в `venv`).
- В `.env` задан `SECRET_KEY`; файл не в репозитории.
- Свободное место под резервную копию в `BACKUP_DIR`
  (по умолчанию `/home/admin/backups/saules_lite`).
- Изменения в рабочем каталоге закоммичены или сохранены: `git pull`
  не должен затирать локальные правки.

## Порядок обновления

1. **Остановить службу.**

   ```sh
   sudo systemctl stop saules.service
   ```

   Остановка обязательна: замена файлов базы не должна идти параллельно с
   записью приложения.

2. **Сделать резервную копию (обязательно).**

   ```sh
   deploy/backup.sh
   ```

   Скрипт делает безопасный снимок SQLite (`.backup`, учитывает WAL),
   архивирует `uploads/` и пишет журнал в `BACKUP_DIR/backup.log`.
   Убедиться, что в выводе есть строки «База сохранена» и «Резервное
   копирование завершено», а в `BACKUP_DIR` появились файлы
   `saules_lite-YYYYmmdd-HHMMSS.db` и
   `saules_lite-YYYYmmdd-HHMMSS-uploads.tar.gz`.

3. **Получить новый код.**

   ```sh
   git pull
   ```

   Если `git pull` сообщает о локальных изменениях, остановиться и
   разобраться, а не сбрасывать их.

4. **Обновить зависимости.**

   ```sh
   venv/bin/pip install -r requirements.txt
   ```

5. **Запустить службу.**

   ```sh
   sudo systemctl start saules.service
   ```

   Миграция схемы не нужна: таблицы создаются при старте `create_app()`.
   Повторный запуск идемпотентен.

6. **Проверить здоровье и журнал.**

   ```sh
   curl -fsS http://127.0.0.1:9120/health   # ожидается: ok
   journalctl -u saules.service -n 50 --no-pager
   ```

   В журнале не должно быть трассировок при старте. Дополнительно можно
   посмотреть файловый лог `logs/app.log`. Для наблюдения в реальном
   времени: `journalctl -u saules.service -f`.

## Откат

Откат нужен, если новая версия не стартует или работает неверно.

1. **Остановить службу.**

   ```sh
   sudo systemctl stop saules.service
   ```

2. **Восстановить базу из резервной копии** (подробно — `deploy/README.md`,
   раздел «Восстановление»). Текущую базу сохранить на случай разбора и
   убрать WAL-хвосты:

   ```sh
   mv data/saules_lite.db data/saules_lite.db.broken
   rm -f data/saules_lite.db-wal data/saules_lite.db-shm
   cp /home/admin/backups/saules_lite/saules_lite-YYYYmmdd-HHMMSS.db data/saules_lite.db
   chown admin:admin data/saules_lite.db
   chmod 600 data/saules_lite.db
   ```

   При необходимости восстановить загрузки:

   ```sh
   rm -rf uploads
   tar -xzf /home/admin/backups/saules_lite/saules_lite-YYYYmmdd-HHMMSS-uploads.tar.gz -C .
   chown -R admin:admin uploads
   ```

3. **Вернуть предыдущий коммит.**

   ```sh
   git checkout <предыдущий-коммит>
   ```

   Коммит — тот, что работал до обновления (`git --no-pager log --oneline`
   до `git pull`). `git checkout` оставляет detached HEAD; чтобы позже
   вернуться на ветку, выполнить `git checkout main`.

4. **Привести зависимости к прежней версии** (если менялся
   `requirements.txt`):

   ```sh
   venv/bin/pip install -r requirements.txt
   ```

5. **Запустить службу и проверить.**

   ```sh
   sudo systemctl start saules.service
   curl -fsS http://127.0.0.1:9120/health   # ожидается: ok
   journalctl -u saules.service -n 50 --no-pager
   ```

## Предупреждения

- **Резервная копия обязательна.** Шаг 2 нельзя пропускать: без снимка
  базы откат к предыдущей версии неполон.
- **Один воркер.** Не увеличивать `--workers` в `deploy/saules.service`:
  SQLite в режиме WAL допускает одного писателя.
- **HSTS включать осознанно.** `Strict-Transport-Security` в
  `deploy/Caddyfile.example` заставляет браузер запомнить HTTPS для домена
  на срок `max-age`; откат к HTTP после этого затруднён.
- **gunicorn в `venv` разработки может отсутствовать.** Это ожидаемо;
  на сервере он ставится шагом 4.

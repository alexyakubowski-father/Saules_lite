# STATUS.md — saules_lite

Отмечай `[x]` после завершения блока и прохождения `pytest`.

- [x] **Блок 0.** Каркас проекта, конфиг, логирование, временные файлы и перенос ядра (`core/`, `domain/`, базовые тесты)
- [x] **Блок 1.** Упрощённая БД (6 таблиц) и справочники (Каталог, Адреса/Зоны, Соответствия)
  - `app/data/` (models, db без Alembic, репозитории), `app/services/{catalog,locations,matches}.py`
  - `app/blueprints/admin/{catalog,locations,matches}.py`, шаблоны и `app/static/css/app.css`
  - тесты: `test_db_schema`, `test_catalog_import`, `test_locations_admin`, `test_matches_admin` (18 passed)
- [x] **Блок 2.** Подключаемый AI-адаптер (OpenRouter, Pillow, pypdfium2, EAN-13, мок-тесты)
  - `app/ai/{extractor,images,pdf,prompt,ean}.py`, `is_ai_enabled()` по `AI_API_KEY`
  - тесты: `test_ai_ean`, `test_ai_images`, `test_ai_extractor` (43 passed, без реальной сети)
- [x] **Блок 3.** Загрузка заявки, разметка колонок (`map_columns`) и атомарное создание документа
  - `app/services/orders.py` (`create_order`, `_build_item`, `build_items_from_ai`, `archive_upload`)
  - `app/blueprints/orders_new.py` (`/order/new`, `/order/upload`, `/order/from-text`, `/order/create`, `/order/<id>`)
  - шаблоны `new_order.html`, `map_columns.html`, `order_stub.html`, `app/static/js/map_columns.js`
  - тесты: `test_order_create`, `test_order_upload` (15 passed)
  - известное отклонение: картинки сохраняются локальным хелпером, т.к. `app/uploads.py` не разрешает расширения изображений (вернуться в Блоке 6)
- [x] **Блок 4.** Экран доводки (таблица «Было → Стало», «Запомнить соответствие», split-view исходника, жёсткие блокеры)
  - `app/services/order_edit.py` (`_state`, правки, `confirm_candidate`, `search_products`)
  - `app/blueprints/orders.py` (`/order/<id>`, правки позиций/шапки, `/catalog`, `/source`)
  - `order_draft.html` + `order_draft.js` (split-view: img с зумом/поворотом, iframe для PDF, `<pre>` для текста)
  - тесты: `test_order_draft`, `test_order_draft_ui` (17 passed)
- [x] **Блок 5.** Архив заявок, Лист отбора (печать A4) и Экспорт Excel
  - `app/services/pick_sheet.py` (группы по зонам, «Адрес не назначен», блокеры)
  - `app/services/export.py` (xlsx, блокеры)
  - маршруты `/orders`, `/order/<id>/pick-sheet`, `/order/<id>/export`
  - шаблоны `pick_sheet.html`, `orders_list.html`, `app/static/css/print.css`
  - тесты: `test_pick_sheet`, `test_export`, `test_orders_list` (17 passed)
- [x] **Блок 6.** Деплой (`gunicorn`, `systemd`, `Caddyfile` с `basic_auth`, бэкапы) и финальная приёмка
  - `deploy/` (`saules.service`, `Caddyfile.example`, `backup.sh/.service/.timer`, `README.md`, `UPDATE.md`)
  - `.env.example`, `README.md` в корне
  - тесты: `test_deploy_files` (16 passed); полный прогон — **296 passed**
  - E2E-проверка: каталог → разбор xlsx → заявка → блокеры → лист отбора → экспорт

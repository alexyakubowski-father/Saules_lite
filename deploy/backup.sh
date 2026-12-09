#!/usr/bin/env bash
# Резервная копия saules_lite: безопасный снимок SQLite, архив uploads/, ротация.
#
# Пути и параметры задаются переменными окружения:
#   DB_PATH     — база (по умолчанию data/saules_lite.db от корня проекта)
#   BACKUP_DIR  — куда складывать копии (по умолчанию /home/admin/backups/saules_lite)
#   UPLOAD_DIR  — каталог загрузок (по умолчанию uploads от корня проекта)
#   KEEP        — сколько последних пар копий хранить (по умолчанию 14)
#   PYTHON_BIN  — интерпретатор для фолбэка (по умолчанию venv/bin/python)
#
# Относительные пути считаются от корня проекта, а не от текущей директории.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

resolve_path() {
    case "$1" in
        /*) printf '%s\n' "$1" ;;
        *) printf '%s\n' "$PROJECT_ROOT/$1" ;;
    esac
}

DB_PATH="$(resolve_path "${DB_PATH:-data/saules_lite.db}")"
UPLOAD_DIR="$(resolve_path "${UPLOAD_DIR:-uploads}")"
BACKUP_DIR="$(resolve_path "${BACKUP_DIR:-/home/admin/backups/saules_lite}")"
KEEP="${KEEP:-14}"

if ! [[ "$KEEP" =~ ^[1-9][0-9]*$ ]]; then
    printf 'Ошибка: KEEP должен быть целым числом не меньше 1, получено: %s\n' "$KEEP" >&2
    exit 1
fi

umask 077
mkdir -p "$BACKUP_DIR"
LOG_FILE="$BACKUP_DIR/backup.log"

log() {
    local message
    message="[$(date '+%Y-%m-%d %H:%M:%S')] $*"
    printf '%s\n' "$message" | tee -a "$LOG_FILE"
}

if [ ! -f "$DB_PATH" ]; then
    log "Ошибка: база не найдена: $DB_PATH"
    exit 1
fi

STAMP="$(date '+%Y%m%d-%H%M%S')"
DB_NAME="saules_lite-$STAMP.db"
TMP_DB="$BACKUP_DIR/.$DB_NAME.tmp"
trap 'rm -f "$TMP_DB"' EXIT

rm -f "$TMP_DB"

# Безопасный снимок SQLite: .backup учитывает WAL и не блокирует читателей.
if command -v sqlite3 >/dev/null 2>&1; then
    sqlite3 "$DB_PATH" ".backup '$TMP_DB'"
    log "Снимок базы создан через sqlite3 CLI."
else
    PYTHON_BIN="${PYTHON_BIN:-$PROJECT_ROOT/venv/bin/python}"
    if [ ! -x "$PYTHON_BIN" ]; then
        PYTHON_BIN="python3"
    fi
    "$PYTHON_BIN" - "$DB_PATH" "$TMP_DB" <<'PY'
import sqlite3
import sys

source_path, target_path = sys.argv[1], sys.argv[2]
source = sqlite3.connect(source_path)
target = sqlite3.connect(target_path)
try:
    source.backup(target)
finally:
    target.close()
    source.close()
PY
    log "Снимок базы создан через python sqlite3 (CLI sqlite3 не найден)."
fi

mv "$TMP_DB" "$BACKUP_DIR/$DB_NAME"
log "База сохранена: $DB_NAME"

if [ -d "$UPLOAD_DIR" ]; then
    TAR_NAME="saules_lite-$STAMP-uploads.tar.gz"
    tar -czf "$BACKUP_DIR/$TAR_NAME" -C "$(dirname "$UPLOAD_DIR")" "$(basename "$UPLOAD_DIR")"
    log "Каталог загрузок сохранён: $TAR_NAME"
else
    log "Каталог загрузок не найден ($UPLOAD_DIR), архив пропущен."
fi

# Ротация: имена содержат штамп, лексикографический порядок совпадает с хронологическим.
shopt -s nullglob
BACKUPS=( "$BACKUP_DIR"/saules_lite-*.db )
shopt -u nullglob

TOTAL=${#BACKUPS[@]}
if (( TOTAL > KEEP )); then
    REMOVE=$(( TOTAL - KEEP ))
    for ((i = 0; i < REMOVE; i++)); do
        OLD="${BACKUPS[$i]}"
        OLD_NAME="$(basename "$OLD")"
        OLD_STAMP="${OLD_NAME#saules_lite-}"
        OLD_STAMP="${OLD_STAMP%.db}"
        rm -f "$OLD"
        rm -f "$BACKUP_DIR/saules_lite-$OLD_STAMP-uploads.tar.gz"
        log "Удалён старый бэкап: $OLD_NAME"
    done
fi

log "Резервное копирование завершено. Хранится копий: $(( TOTAL < KEEP ? TOTAL : KEEP ))."

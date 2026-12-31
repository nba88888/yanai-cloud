#!/usr/bin/env bash
# 盐AI 备份：数据库 + 上传文件，一起打成带时间戳的归档。
#
# 用法：
#   sudo bash deploy/scripts/backup.sh [备份目录]      # 默认 /var/backups/yanai
#
# 建议用 systemd timer 每日执行一次（见 deploy/systemd/yanai-backup.timer）。
set -Eeuo pipefail

BACKUP_DIR="${1:-/var/backups/yanai}"
ENV_FILE="${ENV_FILE:-/etc/yanai/yanai.env}"
DATA_ROOT="${DATA_ROOT:-/var/lib/yanai}"
KEEP_DAYS="${KEEP_DAYS:-14}"

die() { printf '[盐AI 备份][失败] %s\n' "$1" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "请用 root 执行。"
[ -f "$ENV_FILE" ] || die "缺少 $ENV_FILE"
# shellcheck disable=SC1090
set -a; . "$ENV_FILE"; set +a
: "${DATABASE_URL:?DATABASE_URL 未设置}"

URL_NO_DRIVER="${DATABASE_URL/postgresql+psycopg:/postgresql:}"
STAMP="$(date +%Y%m%d-%H%M%S)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

mkdir -p "$BACKUP_DIR/db" "$BACKUP_DIR/files"

printf '[盐AI 备份] 1/3 导出数据库\n'
pg_dump --format=custom --no-owner --file "$WORK/yanai.dump" "$URL_NO_DRIVER"

printf '[盐AI 备份] 2/3 打包上传文件\n'
if [ -d "$DATA_ROOT" ]; then
  tar -C "$DATA_ROOT" -czf "$WORK/files.tar.gz" .
else
  printf '[盐AI 备份][警告] %s 不存在，跳过文件备份\n' "$DATA_ROOT"
fi

printf '[盐AI 备份] 3/3 落盘并清理过期备份\n'
install -m 600 "$WORK/yanai.dump" "$BACKUP_DIR/db/yanai-$STAMP.dump"
[ -f "$WORK/files.tar.gz" ] && install -m 600 "$WORK/files.tar.gz" "$BACKUP_DIR/files/yanai-$STAMP.tar.gz"
find "$BACKUP_DIR" -type f -mtime "+$KEEP_DAYS" -delete

printf '[盐AI 备份] 完成：%s（保留 %s 天）\n' "$BACKUP_DIR" "$KEEP_DAYS"
ls -lh "$BACKUP_DIR/db" | tail -3

#!/usr/bin/env bash
# 盐AI 恢复：把一个备份归档恢复到数据库与上传目录。
#
# 用法：
#   sudo bash deploy/scripts/restore.sh /var/backups/yanai/db/yanai-YYYYmmdd-HHMMSS.dump \
#        [/var/backups/yanai/files/yanai-YYYYmmdd-HHMMSS.tar.gz]
#
# 安全设计：
#   * 必须先停止 yanai-api（避免恢复过程中写入），恢复后自动启动
#   * 恢复前把当前状态再备份一份（yanai-pre-restore-<时间戳>）
#   * 需要显式输入 YES 才继续
#   * 只操作盐AI 自己的库、目录、服务，不触碰小贝客服网
set -Eeuo pipefail

DUMP="${1:-}"
FILES_TGZ="${2:-}"
ENV_FILE="${ENV_FILE:-/etc/yanai/yanai.env}"
DATA_ROOT="${DATA_ROOT:-/var/lib/yanai}"

die() { printf '[盐AI 恢复][失败] %s\n' "$1" >&2; exit 1; }
say() { printf '[盐AI 恢复] %s\n' "$1"; }

[ "$(id -u)" -eq 0 ] || die "请用 root 执行。"
[ -n "$DUMP" ] && [ -f "$DUMP" ] || die "用法：$0 <数据库.dump> [上传文件.tar.gz]"
[ -f "$ENV_FILE" ] || die "缺少 $ENV_FILE"
# shellcheck disable=SC1090
set -a; . "$ENV_FILE"; set +a
: "${DATABASE_URL:?DATABASE_URL 未设置}"
URL_NO_DRIVER="${DATABASE_URL/postgresql+psycopg:/postgresql:}"

cat <<WARN

即将执行恢复：
  数据库备份：$DUMP
  文件备份：  ${FILES_TGZ:-<不恢复文件>}
  目标数据库：$DATABASE_URL
  上传目录：  $DATA_ROOT

该操作会覆盖盐AI 现有数据（不会影响小贝客服网）。
确认请输入 YES：
WARN
read -r answer
[ "$answer" = "YES" ] || die "未确认，已取消。"

say "0/5 先备份当前状态"
bash "$(dirname "${BASH_SOURCE[0]}")/backup.sh" /var/backups/yanai-pre-restore

say "1/5 停止 yanai-api"
systemctl stop yanai-api || true

say "2/5 恢复数据库（--clean --if-exists）"
pg_restore --clean --if-exists --no-owner --dbname "$URL_NO_DRIVER" "$DUMP"

if [ -n "$FILES_TGZ" ]; then
  say "3/5 恢复上传文件"
  [ -f "$FILES_TGZ" ] || die "文件备份不存在：$FILES_TGZ"
  tar -C "$DATA_ROOT" -xzf "$FILES_TGZ"
  chown -R yanai:yanai "$DATA_ROOT"
else
  say "3/5 跳过文件恢复（未提供文件备份）"
fi

say "4/5 跑一次迁移，确保结构与代码一致"
sudo -u yanai env DATABASE_URL="$DATABASE_URL" SECRET_KEY="$SECRET_KEY" ENVIRONMENT="$ENVIRONMENT" \
  /opt/yanai/backend/.venv/bin/alembic -c /opt/yanai/backend/alembic.ini upgrade head

say "5/5 启动并自检"
systemctl start yanai-api
sleep 3
curl -fsS -m 10 http://127.0.0.1:8000/health && echo || die "恢复后 /health 不通，请查 journalctl -u yanai-api"
printf '[盐AI 恢复] 完成。建议再用 deploy/scripts/healthcheck.sh 校验公网入口。\n'

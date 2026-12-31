#!/usr/bin/env bash
# 盐AI 后端一次性初始化脚本（在你自己的服务器上以 root 执行）
#
# 做的事：建运行用户、建目录、装系统依赖、建 venv 装依赖、执行数据库迁移、安装 systemd 单元。
# 不做的事：不装数据库（假设你已装好 PostgreSQL）、不申请证书、不改 Nginx、不启动服务。
#
# 用法：
#   sudo bash deploy/scripts/bootstrap.sh
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
APP_USER="${APP_USER:-yanai}"
APP_ROOT="${APP_ROOT:-/opt/yanai}"
DATA_ROOT="${DATA_ROOT:-/var/lib/yanai}"
LOG_ROOT="${LOG_ROOT:-/var/log/yanai}"
ENV_FILE="${ENV_FILE:-/etc/yanai/yanai.env}"
PYTHON_BIN="${PYTHON_BIN:-python3}"

say() { printf '\n[盐AI 部署] %s\n' "$1"; }

if [ "$(id -u)" -ne 0 ]; then
  echo "请用 root 执行：sudo bash deploy/scripts/bootstrap.sh" >&2
  exit 1
fi

if [ ! -f "$ENV_FILE" ]; then
  echo "缺少环境变量文件 $ENV_FILE，请先按 deploy/README.md 第 1 步复制并填值。" >&2
  exit 1
fi

say "1/6 创建运行用户与目录"
id -u "$APP_USER" >/dev/null 2>&1 || useradd --system --home "$APP_ROOT" --shell /usr/sbin/nologin "$APP_USER"
mkdir -p "$APP_ROOT" "$DATA_ROOT/knowledge" "$DATA_ROOT/wallpaper" "$LOG_ROOT"
chown -R "$APP_USER:$APP_USER" "$APP_ROOT" "$DATA_ROOT" "$LOG_ROOT"

say "2/6 安装系统依赖（python3-venv / build-essential / libpq）"
if command -v apt-get >/dev/null 2>&1; then
  apt-get update -qq
  apt-get install -y -qq python3 python3-venv python3-dev build-essential libpq-dev curl ca-certificates
else
  echo "非 apt 系统，请手动确保已安装：python3、python3-venv、编译工具链、libpq。" >&2
fi

say "3/6 同步代码到 $APP_ROOT"
mkdir -p "$APP_ROOT"
rsync -a --delete --exclude '.venv' --exclude '__pycache__' "$REPO_DIR/backend/" "$APP_ROOT/backend/"
chown -R "$APP_USER:$APP_USER" "$APP_ROOT"

say "4/6 创建虚拟环境并安装依赖"
sudo -u "$APP_USER" "$PYTHON_BIN" -m venv "$APP_ROOT/backend/.venv"
sudo -u "$APP_USER" "$APP_ROOT/backend/.venv/bin/pip" install -q --upgrade pip
sudo -u "$APP_USER" "$APP_ROOT/backend/.venv/bin/pip" install -q -r "$APP_ROOT/backend/requirements.txt"
if [ -f "$APP_ROOT/backend/requirements-dev.txt" ]; then
  sudo -u "$APP_USER" "$APP_ROOT/backend/.venv/bin/pip" install -q -r "$APP_ROOT/backend/requirements-dev.txt"
fi

say "5/6 执行数据库迁移"
set -a
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a
sudo -u "$APP_USER" env DATABASE_URL="$DATABASE_URL" SECRET_KEY="$SECRET_KEY" ENVIRONMENT="$ENVIRONMENT" \
  "$APP_ROOT/backend/.venv/bin/alembic" -c "$APP_ROOT/backend/alembic.ini" upgrade head

say "6/6 安装 systemd 单元（不自动启动）"
install -m 0644 "$REPO_DIR/deploy/systemd/yanai-api.service" /etc/systemd/system/yanai-api.service
systemctl daemon-reload

cat <<'TIPS'

完成。下一步手动执行：
  sudo systemctl enable --now yanai-api
  sudo systemctl status yanai-api
  curl -s http://127.0.0.1:8000/health
然后按 deploy/README.md 配 Nginx 与证书，再跑 deploy/scripts/healthcheck.sh。
TIPS

#!/usr/bin/env bash
# 盐AI 后端一次性初始化脚本（在你自己的服务器上以 root 执行）
#
# 做的事：
#   0) 预检：root 权限、环境变量文件、密钥强度、必需命令、数据库连通性
#   1) 建运行用户 yanai 与目录 /opt/yanai、/var/lib/yanai、/var/log/yanai
#   2) 安装系统依赖（含 rsync —— 缺它会在动手前就报错，不会装到一半失败）
#   3) 同步代码、建 venv、装依赖
#   4) 执行数据库迁移（失败则中止，不会启动服务）
#   5) 安装 systemd 单元（不自动启动）
#
# 不做的事：不装数据库、不申请证书、不改 Nginx、不启动服务、不碰小贝客服网。
#
# 用法：
#   sudo bash deploy/scripts/bootstrap.sh
set -Eeuo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
APP_USER="${APP_USER:-yanai}"
APP_ROOT="${APP_ROOT:-/opt/yanai}"
DATA_ROOT="${DATA_ROOT:-/var/lib/yanai}"
LOG_ROOT="${LOG_ROOT:-/var/log/yanai}"
ENV_FILE="${ENV_FILE:-/etc/yanai/yanai.env}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
MIN_SECRET_LEN=32

say() { printf '\n[盐AI 部署] %s\n' "$1"; }
warn() { printf '[盐AI 部署][警告] %s\n' "$1" >&2; }
die() { printf '[盐AI 部署][失败] %s\n' "$1" >&2; exit 1; }

on_err() {
  local code=$?
  printf '[盐AI 部署][失败] 第 %s 行执行失败（退出码 %s），已中止。已完成的步骤不会自动回滚。\n' "${BASH_LINENO[0]:-?}" "$code" >&2
  exit "$code"
}
trap on_err ERR

# ---------------------------------------------------------------- 预检
say "0/6 预检"
[ "$(id -u)" -eq 0 ] || die "请用 root 执行：sudo bash deploy/scripts/bootstrap.sh"

[ -f "$ENV_FILE" ] || die "缺少环境变量文件 $ENV_FILE。请先复制 deploy/env/production.env.example 并填值（chmod 600）。"
# shellcheck disable=SC1090
set -a; . "$ENV_FILE"; set +a

: "${DATABASE_URL:?环境变量 DATABASE_URL 未设置}"
: "${SECRET_KEY:?环境变量 SECRET_KEY 未设置（生产环境必须显式配置，不允许默认值）}"
: "${ENVIRONMENT:?环境变量 ENVIRONMENT 未设置}"

[ "${#SECRET_KEY}" -ge "$MIN_SECRET_LEN" ] || die "SECRET_KEY 太短（${#SECRET_KEY} < ${MIN_SECRET_LEN} 字节），用 openssl rand -base64 48 重新生成。"
case "$SECRET_KEY" in
  change*|*placeholder*|*example*|*your*|*替换*) die "SECRET_KEY 看起来还是模板占位值，请换成真实随机串。";;
esac
[ "$ENVIRONMENT" = "production" ] || warn "ENVIRONMENT=$ENVIRONMENT 不是 production，正式上线请改成 production。"

# 必需命令：缺哪个在动手前就装/报错
missing=()
for cmd in rsync python3 openssl systemctl install curl; do
  command -v "$cmd" >/dev/null 2>&1 || missing+=("$cmd")
done
if [ "${#missing[@]}" -gt 0 ]; then
  say "预检发现缺少命令：${missing[*]}，先安装基础包"
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update -qq
    apt-get install -y -qq rsync python3 python3-venv python3-dev build-essential \
      libpq-dev curl ca-certificates openssl systemd
  else
    die "非 apt 系统：请手动安装 ${missing[*]} 后重跑。"
  fi
fi
for cmd in rsync python3 openssl systemctl curl; do
  command -v "$cmd" >/dev/null 2>&1 || die "必需命令 $cmd 仍不可用，中止。"
done
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
  || die "Python 版本过低（需要 3.11+，当前 $(python3 -V 2>&1)）。"
command -v rsync >/dev/null 2>&1 || die "rsync 不可用，代码同步步骤会失败，已中止。"

# 数据库连通性（首次部署 psycopg 还没装，则跳过，迁移阶段会真实连库）
say "预检数据库连通性"
python3 - "$DATABASE_URL" <<'PYCHK' || die "数据库连不上：请确认 PostgreSQL 已启动、库与账号已创建、DATABASE_URL 正确。"
import re, sys
url = sys.argv[1]
m = re.match(r"^postgresql\+psycopg://([^:]+):([^@]*)@([^/]+)/(.+)$", url)
if not m:
    print("DATABASE_URL 格式应为 postgresql+psycopg://user:pass@host:port/dbname")
    raise SystemExit(1)
user, pwd, hostport, db = m.groups()
host, _, port = hostport.partition(":")
try:
    import psycopg
except ModuleNotFoundError:
    print("psycopg 尚未安装（首次部署正常），跳过连通性检查，稍后迁移阶段会真实连库。")
    raise SystemExit(0)
try:
    psycopg.connect(host=host or "127.0.0.1", port=int(port or 5432), user=user,
                    password=pwd, dbname=db, connect_timeout=5).close()
except Exception as exc:  # noqa: BLE001
    print(f"连接失败：{exc}")
    raise SystemExit(1)
print("数据库连接成功")
PYCHK

# ---------------------------------------------------------------- 用户与目录
say "1/6 创建运行用户与目录"
id -u "$APP_USER" >/dev/null 2>&1 || useradd --system --home "$APP_ROOT" --shell /usr/sbin/nologin "$APP_USER"
mkdir -p "$APP_ROOT" "$DATA_ROOT/knowledge" "$DATA_ROOT/wallpaper" "$LOG_ROOT" /etc/yanai
chown -R "$APP_USER:$APP_USER" "$APP_ROOT" "$DATA_ROOT" "$LOG_ROOT"
chmod 750 "$DATA_ROOT" "$LOG_ROOT"
chmod 600 "$ENV_FILE"
chown root:root "$ENV_FILE"

# ---------------------------------------------------------------- 系统依赖
say "2/6 安装/确认系统依赖"
if command -v apt-get >/dev/null 2>&1; then
  apt-get update -qq
  apt-get install -y -qq python3 python3-venv python3-dev build-essential libpq-dev \
    curl ca-certificates rsync openssl
else
  warn "非 apt 系统：请确认 python3、python3-venv、编译工具链、libpq、rsync、openssl 均已安装。"
fi

# ---------------------------------------------------------------- 代码
say "3/6 同步代码到 $APP_ROOT"
[ -d "$REPO_DIR/backend" ] || die "在 $REPO_DIR 下找不到 backend/，请在仓库根目录执行。"
rsync -a --delete \
  --exclude '.venv' --exclude '__pycache__' --exclude '*.pyc' --exclude '.pytest_cache' \
  "$REPO_DIR/backend/" "$APP_ROOT/backend/"
chown -R "$APP_USER:$APP_USER" "$APP_ROOT"

# ---------------------------------------------------------------- 虚拟环境
say "4/6 创建虚拟环境并安装依赖"
if [ ! -x "$APP_ROOT/backend/.venv/bin/python" ]; then
  sudo -u "$APP_USER" "$PYTHON_BIN" -m venv "$APP_ROOT/backend/.venv"
fi
sudo -u "$APP_USER" "$APP_ROOT/backend/.venv/bin/pip" install -q --upgrade pip
sudo -u "$APP_USER" "$APP_ROOT/backend/.venv/bin/pip" install -q -r "$APP_ROOT/backend/requirements.txt"
if [ -f "$APP_ROOT/backend/requirements-dev.txt" ]; then
  sudo -u "$APP_USER" "$APP_ROOT/backend/.venv/bin/pip" install -q -r "$APP_ROOT/backend/requirements-dev.txt"
fi

# ---------------------------------------------------------------- 迁移
say "5/6 执行数据库迁移（失败不会启动服务）"
sudo -u "$APP_USER" env \
  DATABASE_URL="$DATABASE_URL" \
  SECRET_KEY="$SECRET_KEY" \
  ENVIRONMENT="$ENVIRONMENT" \
  PYTHONPATH="$APP_ROOT/backend" \
  "$APP_ROOT/backend/.venv/bin/alembic" -c "$APP_ROOT/backend/alembic.ini" upgrade head

# ---------------------------------------------------------------- systemd
say "6/6 安装 systemd 单元（不自动启动）"
install -m 0644 "$REPO_DIR/deploy/systemd/yanai-api.service" /etc/systemd/system/yanai-api.service
systemctl daemon-reload

cat <<'TIPS'

完成。下一步手动执行（脚本不会替你启动服务）：
  sudo systemctl enable --now yanai-api
  sudo systemctl status yanai-api
  curl -s http://127.0.0.1:8000/health
然后按 deploy/README.md 配 Nginx 与证书，再跑 deploy/scripts/healthcheck.sh。

回滚（只影响盐AI，不影响小贝客服网）：
  sudo systemctl disable --now yanai-api
  sudo rm -f /etc/systemd/system/yanai-api.service && sudo systemctl daemon-reload
TIPS

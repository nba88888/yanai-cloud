#!/usr/bin/env bash
# 盐AI 前端（Next.js）一次性初始化脚本（在你自己的服务器上以 root 执行）
#
# 做的事：
#   1) 预检 node/npm 与代码目录
#   2) 同步前端代码到 /opt/yanai/frontend（排除 node_modules、.next）
#   3) 安装前端依赖
#   4) 带 NEXT_PUBLIC_BASE_PATH=/yanai 执行生产构建 next build
#
# 不做的事：不装数据库、不申请证书、不改 Caddy、不启动服务、不碰小贝客服网。
# 后端初始化请先跑 deploy/scripts/bootstrap.sh（建用户/目录/后端依赖/迁移）。
#
# 用法：
#   sudo NEXT_PUBLIC_BASE_PATH=/yanai bash deploy/scripts/bootstrap-web.sh
set -Eeuo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
APP_USER="${APP_USER:-yanai}"
APP_ROOT="${APP_ROOT:-/opt/yanai}"
WEB_DIR="$APP_ROOT/frontend"
BASE_PATH="${NEXT_PUBLIC_BASE_PATH:-/yanai}"

say() { printf '\n[盐AI 前端部署] %s\n' "$1"; }
die() { printf '[盐AI 前端部署][失败] %s\n' "$1" >&2; exit 1; }

on_err() {
  local code=$?
  printf '[盐AI 前端部署][失败] 第 %s 行失败（退出码 %s），已中止。已完成步骤不会自动回滚。\n' "${BASH_LINENO[0]:-?}" "$code" >&2
  exit "$code"
}
trap on_err ERR

# ---------------------------------------------------------------- 预检
say "0/4 预检"
[ "$(id -u)" -eq 0 ] || die "请用 root 执行：sudo bash deploy/scripts/bootstrap-web.sh"
[ -d "$REPO_DIR/frontend" ] || die "在 $REPO_DIR 下找不到 frontend/，请在仓库根目录执行。"

command -v node >/dev/null 2>&1 || die "未找到 node，请先安装 Node.js 18.17+（推荐 20/22 LTS）。"
command -v npm  >/dev/null 2>&1 || die "未找到 npm，请随 Node 一起安装。"
node_major="$(node -p 'process.versions.node.split(".")[0]')"
[ "$node_major" -ge 18 ] || die "Node 版本过低（需要 18.17+，当前 $(node -v)）。"
say "node $(node -v) / npm $(npm -v)"

# ---------------------------------------------------------------- 同步代码
say "1/4 同步前端代码到 $WEB_DIR"
mkdir -p "$WEB_DIR"
rsync -a --delete \
  --exclude 'node_modules' --exclude '.next' --exclude 'test-results' --exclude '*.tsbuildinfo' \
  "$REPO_DIR/frontend/" "$WEB_DIR/"
chown -R "$APP_USER:$APP_USER" "$APP_ROOT"

# ---------------------------------------------------------------- 安装依赖
say "2/4 安装前端依赖"
sudo -u "$APP_USER" npm --prefix "$WEB_DIR" ci || sudo -u "$APP_USER" npm --prefix "$WEB_DIR" install

# ---------------------------------------------------------------- 生产构建
say "3/4 生产构建（basePath=$BASE_PATH）"
cd "$WEB_DIR"
sudo -u "$APP_USER" env NEXT_PUBLIC_BASE_PATH="$BASE_PATH" npm run build

# ---------------------------------------------------------------- 收尾
say "4/4 完成"
cat <<TIPS

下一步手动执行（脚本不会替你启动服务）：
  sudo cp deploy/systemd/yanai-web.service /etc/systemd/system/
  sudo systemctl daemon-reload
  sudo systemctl enable --now yanai-web
  systemctl status yanai-web
  curl -s http://127.0.0.1:3001$BASE_PATH/

回滚（只影响盐AI 前端，不影响小贝客服网）：
  sudo systemctl disable --now yanai-web
  sudo rm -f /etc/systemd/system/yanai-web.service && sudo systemctl daemon-reload
TIPS

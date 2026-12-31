#!/usr/bin/env bash
# 盐AI 子路径部署自检（Caddy 同域 /yanai/ 入口）
#
# 用法：
#   bash deploy/scripts/healthcheck-prefix.sh https://xiaobei.wang [/yanai]
#
# 退出码 0 = 全部通过；非 0 = 有一项失败，打印具体原因。
set -uo pipefail

BASE="${1:-}"
PREFIX="${2:-/yanai}"
if [ -z "$BASE" ]; then
  echo "用法: $0 https://域名 [/yanai]（不要带末尾斜杠）" >&2
  exit 2
fi
BASE="${BASE%/}"
PREFIX="${PREFIX%/}"

pass=0
fail=0
check() {
  local name="$1" expected="$2" actual="$3"
  if [ "$actual" = "$expected" ]; then
    printf '  [通过] %-36s %s\n' "$name" "$expected"; pass=$((pass + 1))
  else
    printf '  [失败] %-36s 期望 %s 实际 %s\n' "$name" "$expected" "$actual"; fail=$((fail + 1))
  fi
}

echo "== 盐AI 子路径自检: $BASE$PREFIX =="

echo "-- 1. 后端健康检查（经 /yanai/health）"
body="$(curl -sS -m 10 "$BASE$PREFIX/health" 2>/dev/null || true)"
code="$(curl -sS -m 10 -o /dev/null -w '%{http_code}' "$BASE$PREFIX/health" 2>/dev/null || echo 000)"
check "GET $PREFIX/health 状态码" "200" "$code"
case "$body" in
  *'"ok":true'*) printf '  [通过] %-36s %s\n' "GET $PREFIX/health 返回体" "包含 ok:true"; pass=$((pass + 1));;
  *)             printf '  [失败] %-36s %s\n' "GET $PREFIX/health 返回体" "未见 ok:true（实际: ${body:0:120}）"; fail=$((fail + 1));;
esac

echo "-- 2. 前端首页"
home="$(curl -sS -m 10 -o /dev/null -w '%{http_code}' "$BASE$PREFIX/" 2>/dev/null || echo 000)"
check "GET $PREFIX/ 状态码" "200" "$home"

echo "-- 3. 静态资源（从首页 HTML 提取 _next 资源）"
html="$(curl -sS -m 10 "$BASE$PREFIX/" 2>/dev/null || true)"
asset="$(printf '%s' "$html" | grep -oE "${PREFIX}/_next/[^\"']+" | head -1 || true)"
if [ -n "$asset" ]; then
  ac="$(curl -sS -m 10 -o /dev/null -w '%{http_code}' "$BASE$asset" 2>/dev/null || echo 000)"
  check "静态资源 $asset" "200" "$ac"
else
  printf '  [失败] %-36s %s\n' "首页未提取到 _next 资源" "检查前端 basePath/assetPrefix 构建"; fail=$((fail + 1))
fi

echo "-- 4. API 鉴权按预期拒绝匿名访问"
anon="$(curl -sS -m 10 -o /dev/null -w '%{http_code}' "$BASE$PREFIX/backend/api/v1/auth/me" 2>/dev/null || echo 000)"
check "GET $PREFIX/backend/api/v1/auth/me 匿名" "401" "$anon"

echo "-- 5. 流式接口可达（未登录应被拒，不应 5xx/超时）"
stream="$(curl -sS -m 20 -o /dev/null -w '%{http_code}' -X POST "$BASE$PREFIX/backend/api/v1/chat/stream" \
  -H 'Content-Type: application/json' -d '{"content":"ping"}' 2>/dev/null || echo 000)"
case "$stream" in
  401|403) printf '  [通过] %-36s %s\n' "POST /chat/stream 匿名" "$stream（按预期拒绝）"; pass=$((pass + 1));;
  *)       printf '  [失败] %-36s %s\n' "POST /chat/stream 匿名" "期望 401/403，实际 $stream"; fail=$((fail + 1));;
esac

echo
echo "结果：通过 $pass 项，失败 $fail 项"
[ "$fail" -eq 0 ] || exit 1

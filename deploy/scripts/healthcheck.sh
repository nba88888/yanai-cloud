#!/usr/bin/env bash
# 盐AI 上线自检：确认后端与域名、HTTPS、流式接口都真的可用。
#
# 用法：
#   bash deploy/scripts/healthcheck.sh https://你的域名
#
# 退出码 0 = 全部通过；非 0 = 有一项失败，会打印具体原因。
set -uo pipefail

BASE="${1:-}"
if [ -z "$BASE" ]; then
  echo "用法: $0 https://你的域名（不要带末尾斜杠）" >&2
  exit 2
fi
BASE="${BASE%/}"

pass=0
fail=0
check() {
  local name="$1" expected="$2" actual="$3" extra="${4:-}"
  if [ "$actual" = "$expected" ]; then
    printf '  [通过] %-34s %s%s\n' "$name" "$expected" "${extra:+  $extra}"
    pass=$((pass + 1))
  else
    printf '  [失败] %-34s 期望 %s 实际 %s%s\n' "$name" "$expected" "$actual" "${extra:+  $extra}"
    fail=$((fail + 1))
  fi
}

echo "== 盐AI 上线自检: $BASE =="

echo "-- 1. 健康检查"
body="$(curl -sS -m 10 "$BASE/health" 2>/dev/null || true)"
code="$(curl -sS -m 10 -o /dev/null -w '%{http_code}' "$BASE/health" 2>/dev/null || echo 000)"
check "GET /health 状态码" "200" "$code"
case "$body" in
  *'"ok":true'*) printf '  [通过] %-34s %s\n' "GET /health 返回体" "包含 ok:true"; pass=$((pass + 1));;
  *)             printf '  [失败] %-34s %s\n' "GET /health 返回体" "未见 ok:true（实际: ${body:0:120}）"; fail=$((fail + 1));;
esac

echo "-- 2. HTTPS 与证书"
tls_code="$(curl -sS -m 10 -o /dev/null -w '%{http_code}' "$BASE/health" 2>/dev/null || echo 000)"
check "TLS 握手可用" "200" "$tls_code"
expire="$(echo | openssl s_client -connect "$(echo "$BASE" | sed -E 's#^https?://##; s#/.*##'):443" -servername "$(echo "$BASE" | sed -E 's#^https?://##; s#/.*##')" 2>/dev/null | openssl x509 -noout -enddate 2>/dev/null || true)"
if [ -n "$expire" ]; then
  printf '  [通过] %-34s %s\n' "证书有效期" "$expire"; pass=$((pass + 1))
else
  printf '  [失败] %-34s %s\n' "证书有效期" "读取失败，请检查证书路径与 server_name"; fail=$((fail + 1))
fi

echo "-- 3. 鉴权接口按预期拒绝匿名访问"
anon="$(curl -sS -m 10 -o /dev/null -w '%{http_code}' "$BASE/api/v1/auth/me" 2>/dev/null || echo 000)"
check "GET /auth/me 无令牌" "401" "$anon"

echo "-- 4. 流式接口可达（未登录应被拒，不应 5xx/超时）"
stream="$(curl -sS -m 20 -o /dev/null -w '%{http_code}' -X POST "$BASE/api/v1/chat/stream" \
  -H 'Content-Type: application/json' -d '{"content":"ping"}' 2>/dev/null || echo 000)"
case "$stream" in
  401|403) printf '  [通过] %-34s %s\n' "POST /chat/stream 匿名" "$stream（按预期拒绝）"; pass=$((pass + 1));;
  *)       printf '  [失败] %-34s %s\n' "POST /chat/stream 匿名" "期望 401/403，实际 $stream（检查 Nginx SSE 配置）"; fail=$((fail + 1));;
esac

echo
echo "结果：通过 $pass 项，失败 $fail 项"
[ "$fail" -eq 0 ] || exit 1
echo "域名侧全部通过。下一步：把 GitHub 仓库变量 YANAI_API_BASE 设为 $BASE，重跑 mobile-build 出正式包。"

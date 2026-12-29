#!/usr/bin/env bash
# 第五阶段真实 HTTP 测试：长期记忆中心。需要后端已在 8000 运行。
set -u
BASE="http://127.0.0.1:8000"
A="/tmp/p5-a.cookies"; B="/tmp/p5-b.cookies"
rm -f "$A" "$B"
pass=0; fail=0
ok(){ pass=$((pass+1)); echo "  ✓ $1"; }
no(){ fail=$((fail+1)); echo "  ✗ $1"; }
check(){ [ "$2" = "$3" ] && ok "$1 ($2)" || no "$1 期望 $3 实际 $2"; }
csrf(){ grep yanai_csrf "$1" | awk '{print $7}'; }

STAMP=$(date +%s)
AE="p5a-$STAMP@example.com"; BE="p5b-$STAMP@example.com"

echo "== 注册/登录两个账号 =="
curl -s -c "$A" -X POST "$BASE/api/v1/auth/register" -H 'Content-Type: application/json' \
  -H 'X-Device-Name: %E6%B5%8B%E8%AF%95A' -d "{\"email\":\"$AE\",\"password\":\"Yanai2026pw1\"}" >/dev/null
curl -s -c "$B" -X POST "$BASE/api/v1/auth/register" -H 'Content-Type: application/json' \
  -H 'X-Device-Name: %E6%B5%8B%E8%AF%95B' -d "{\"email\":\"$BE\",\"password\":\"Yanai2026pw1\"}" >/dev/null
TA=$(csrf "$A"); TB=$(csrf "$B")
check "账号A登录" "$(curl -s -b "$A" -o /dev/null -w '%{http_code}' "$BASE/api/v1/auth/me")" "200"

CID=$(curl -s -b "$A" -X POST "$BASE/api/v1/conversations" -H 'Content-Type: application/json' -H "X-CSRF-Token: $TA" -d '{"title":"记忆测试"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
echo "== 写入一条含个人信息的消息 =="
MSG=$(curl -s -b "$A" -X POST "$BASE/api/v1/conversations/$CID/messages" -H 'Content-Type: application/json' -H "X-CSRF-Token: $TA" \
  -d '{"content":"我叫林五，正在做盐AI第五阶段。我喜欢简洁的回答风格。我的手机号是13800001111。"}')
NMEM=$(echo "$MSG" | python3 -c 'import sys,json;print(len(json.load(sys.stdin)["memories"]))')
[ "$NMEM" -ge 2 ] && ok "自动识别出 $NMEM 条记忆" || no "自动识别数量不足：$NMEM"

echo "== 列表 / 分类 / 搜索 =="
TOTAL=$(curl -s -b "$A" "$BASE/api/v1/memory" | python3 -c 'import sys,json;print(json.load(sys.stdin)["total"])')
[ "$TOTAL" -ge 1 ] && ok "记忆列表 total=$TOTAL" || no "列表为空"
PREF=$(curl -s -b "$A" "$BASE/api/v1/memory?category=preference" | python3 -c 'import sys,json;d=json.load(sys.stdin);print(d["total"])')
[ "$PREF" -ge 1 ] && ok "分类筛选 preference=$PREF" || no "分类筛选失败"
SRCH=$(curl -s -b "$A" "$BASE/api/v1/memory?q=%E7%AE%80%E6%B4%81" | python3 -c 'import sys,json;print(json.load(sys.stdin)["total"])')
[ "$SRCH" -ge 1 ] && ok "搜索命中 $SRCH 条" || no "搜索无结果"

echo "== 敏感信息待授权 =="
PEND=$(curl -s -b "$A" "$BASE/api/v1/memory?status=pending_consent" | python3 -c 'import sys,json;d=json.load(sys.stdin);print(d["total"])')
[ "$PEND" -ge 1 ] && ok "敏感信息进入待授权 $PEND 条" || no "敏感信息未被拦截"
PENDID=$(curl -s -b "$A" "$BASE/api/v1/memory?status=pending_consent" | python3 -c 'import sys,json;print(json.load(sys.stdin)["memories"][0]["id"])')
RET0=$(curl -s -b "$A" "$BASE/api/v1/memory/retrieve?q=%E6%89%8B%E6%9C%BA%E5%8F%B7" | python3 -c 'import sys,json;print(json.load(sys.stdin)["memory_count"])')
check "未授权前不参与检索" "$RET0" "0"
check "授权敏感记忆" "$(curl -s -b "$A" -o /dev/null -w '%{http_code}' -X POST "$BASE/api/v1/memory/$PENDID/approve" -H "X-CSRF-Token: $TA")" "200"
RET1=$(curl -s -b "$A" "$BASE/api/v1/memory/retrieve?q=%E6%89%8B%E6%9C%BA%E5%8F%B7" | python3 -c 'import sys,json;print(json.load(sys.stdin)["memory_count"])')
check "授权后可检索" "$RET1" "1"

echo "== 编辑 / 合并 / 删除 =="
check "编辑记忆" "$(curl -s -b "$A" -o /dev/null -w '%{http_code}' -X PATCH "$BASE/api/v1/memory/$PENDID" -H 'Content-Type: application/json' -H "X-CSRF-Token: $TA" -d '{"title":"手机号（已纠正）"}')" "200"
M1=$(curl -s -b "$A" -X POST "$BASE/api/v1/memory" -H 'Content-Type: application/json' -H "X-CSRF-Token: $TA" -d '{"category":"preference","title":"咖啡","content":"喜欢咖啡"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
M2=$(curl -s -b "$A" -X POST "$BASE/api/v1/memory" -H 'Content-Type: application/json' -H "X-CSRF-Token: $TA" -d '{"category":"preference","title":"不加糖","content":"咖啡不加糖"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
MERGED=$(curl -s -b "$A" -X POST "$BASE/api/v1/memory/merge" -H 'Content-Type: application/json' -H "X-CSRF-Token: $TA" -d "{\"ids\":[$M1,$M2],\"target_id\":$M1}" | python3 -c 'import sys,json;print(json.load(sys.stdin)["merged_count"])')
[ "$MERGED" -ge 1 ] && ok "合并后 merged_count=$MERGED" || no "合并失败"
check "被合并项已删除" "$(curl -s -b "$A" -o /dev/null -w '%{http_code}' "$BASE/api/v1/memory/$M2")" "404"
check "删除记忆" "$(curl -s -b "$A" -o /dev/null -w '%{http_code}' -X DELETE "$BASE/api/v1/memory/$M1" -H "X-CSRF-Token: $TA")" "200"
check "删除后确认真消失" "$(curl -s -b "$A" -o /dev/null -w '%{http_code}' "$BASE/api/v1/memory/$M1")" "404"

echo "== 两个账号之间隔离 =="
check "B 看不到 A 的记忆" "$(curl -s -b "$B" "$BASE/api/v1/memory" | python3 -c 'import sys,json;print(json.load(sys.stdin)["total"])')" "0"
check "B 读 A 的记忆详情" "$(curl -s -b "$B" -o /dev/null -w '%{http_code}' "$BASE/api/v1/memory/$PENDID")" "404"
check "B 删 A 的记忆" "$(curl -s -b "$B" -o /dev/null -w '%{http_code}' -X DELETE "$BASE/api/v1/memory/$PENDID" -H "X-CSRF-Token: $TB")" "404"
check "B 的检索命不中 A" "$(curl -s -b "$B" "$BASE/api/v1/memory/retrieve?q=%E6%89%8B%E6%9C%BA%E5%8F%B7" | python3 -c 'import sys,json;print(json.load(sys.stdin)["memory_count"])')" "0"

echo "== 自动记忆开关 =="
check "关闭自动记忆" "$(curl -s -b "$A" -X PATCH "$BASE/api/v1/memory/settings" -H 'Content-Type: application/json' -H "X-CSRF-Token: $TA" -d '{"auto_memory_enabled":false}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["auto_memory_enabled"])')" "False"
OFF=$(curl -s -b "$A" -X POST "$BASE/api/v1/conversations/$CID/messages" -H 'Content-Type: application/json' -H "X-CSRF-Token: $TA" -d '{"content":"我喜欢喝茶，这是我的偏好。"}' | python3 -c 'import sys,json;print(len(json.load(sys.stdin)["memories"]))')
check "关闭后不再抽取" "$OFF" "0"
curl -s -b "$A" -X PATCH "$BASE/api/v1/memory/settings" -H 'Content-Type: application/json' -H "X-CSRF-Token: $TA" -d '{"auto_memory_enabled":true}' >/dev/null

echo "== 未登录不可访问 =="
check "匿名访问记忆列表" "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/api/v1/memory")" "401"

echo
echo "通过 $pass 项，失败 $fail 项"
[ "$fail" -eq 0 ] || exit 1

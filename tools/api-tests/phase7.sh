#!/usr/bin/env bash
# 第七阶段真实 HTTP 验收：主题偏好、壁纸上传、账号隔离、鉴权
set -uo pipefail
BASE="${BASE:-http://127.0.0.1:8000}"
WORK=$(mktemp -d); PASS=0; FAIL=0
ok(){ PASS=$((PASS+1)); echo "✅ $1"; }
bad(){ FAIL=$((FAIL+1)); echo "❌ $1  -> $2"; }
check(){ [ "$2" = "$3" ] && ok "$1" || bad "$1" "期望 $3 实得 $2"; }

mk_png(){ printf '\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\x0aIDATx\x9cc\x60\x00\x00\x02\x00\x01\xff\xff\x03\x00\x00\x06\x00\x05W\xbf\xab\xd4\x00\x00\x00\x00IEND\xaeB`\x82' > "$1"; }

reg(){ # email jar -> csrf
  curl -s -c "$2" -H 'Content-Type: application/json' -H 'X-Device-Name: cli' \
    -d "{\"email\":\"$1\",\"password\":\"yanai2026pass\",\"display_name\":\"测试\"}" \
    "$BASE/api/v1/auth/register" | python3 -c 'import sys,json;print(json.load(sys.stdin)["csrf_token"])'
}
csrf(){ grep yanai_csrf "$1" | awk '{print $7}'; }

E1="p7a_$(date +%s)@example.com"; E2="p7b_$(date +%s)@example.com"
C1="$WORK/c1"; C2="$WORK/c2"
T1=$(reg "$E1" "$C1"); T2=$(reg "$E2" "$C2")
[ -n "$T1" ] && ok "账号 A 注册（拿到 CSRF）" || bad "账号 A 注册" "csrf 为空"

code=$(curl -s -o /dev/null -w '%{http_code}' "$BASE/api/v1/preferences"); check "未登录读偏好返回 401" "$code" "401"

R=$(curl -s -b "$C1" "$BASE/api/v1/preferences")
echo "$R" | python3 -c 'import sys,json;d=json.load(sys.stdin);assert d["theme"]=="deep-space" and d["wallpaper"]=="nebula" and d["brightness"]==100 and d["blur"]==0 and d["transparency"]==30, d;print("默认值正确")' \
  && ok "读取默认偏好（新建记录落库）" || bad "读取默认偏好" "$R"

R=$(curl -s -b "$C1" -X PUT -H 'Content-Type: application/json' -H "X-CSRF-Token: $T1" \
  -d '{"theme":"silver","wallpaper":"aurora","brightness":118,"blur":12,"transparency":55,"sidebar_collapsed":true}' \
  "$BASE/api/v1/preferences")
echo "$R" | python3 -c 'import sys,json;d=json.load(sys.stdin);assert (d["theme"],d["wallpaper"],d["brightness"],d["blur"],d["transparency"],d["sidebar_collapsed"])==("silver","aurora",118,12,55,True), d;print("保存成功")' \
  && ok "PUT 更新主题与背景参数" || bad "PUT 更新偏好" "$R"

R=$(curl -s -b "$C1" "$BASE/api/v1/preferences")
echo "$R" | python3 -c 'import sys,json;d=json.load(sys.stdin);assert d["theme"]=="silver" and d["blur"]==12, d;print("持久化")' \
  && ok "重新读取仍是服务端保存的值（跨设备一致）" || bad "偏好持久化" "$R"

code=$(curl -s -o /dev/null -w '%{http_code}' -b "$C2" "$BASE/api/v1/preferences")
R=$(curl -s -b "$C2" "$BASE/api/v1/preferences")
echo "$R" | python3 -c 'import sys,json;d=json.load(sys.stdin);assert d["theme"]=="deep-space", d;print("隔离生效")' \
  && ok "账号 B 读不到 A 的主题（账号隔离）" || bad "偏好隔离" "$R"

code=$(curl -s -o /dev/null -w '%{http_code}' -b "$C1" -X PUT -H 'Content-Type: application/json' -H "X-CSRF-Token: $T1" -d '{"theme":"rainbow"}' "$BASE/api/v1/preferences")
check "未知主题被拒绝 422" "$code" "422"
code=$(curl -s -o /dev/null -w '%{http_code}' -b "$C1" -X PUT -H 'Content-Type: application/json' -d '{"theme":"glass"}' "$BASE/api/v1/preferences")
check "缺少 CSRF 头返回 403" "$code" "403"

mk_png "$WORK/a.png"
code=$(curl -s -o "$WORK/up.json" -w '%{http_code}' -b "$C1" -H "X-CSRF-Token: $T1" -F "file=@$WORK/a.png;type=image/png" "$BASE/api/v1/preferences/wallpaper")
check "上传 PNG 壁纸 201" "$code" "201"
python3 -c 'import json;d=json.load(open("'"$WORK"'/up.json"));assert d["wallpaper"]=="custom" and d["has_custom_wallpaper"] is True' && ok "上传后壁纸切到自定义" || bad "自定义壁纸标记" "$(cat $WORK/up.json)"

code=$(curl -s -b "$C1" -o "$WORK/dl.png" -w '%{http_code}' "$BASE/api/v1/preferences/wallpaper")
check "下载本人壁纸 200" "$code" "200"
cmp -s "$WORK/a.png" "$WORK/dl.png" && ok "下载内容与上传字节一致" || bad "壁纸下载内容" "字节不一致"

code=$(curl -s -o /dev/null -w '%{http_code}' -b "$C2" "$BASE/api/v1/preferences/wallpaper")
check "账号 B 下载 A 的壁纸 404（隔离）" "$code" "404"
code=$(curl -s -o /dev/null -w '%{http_code}' "$BASE/api/v1/preferences/wallpaper")
check "未登录下载壁纸 401" "$code" "401"

echo "GIF89a" > "$WORK/x.gif"
code=$(curl -s -o /dev/null -w '%{http_code}' -b "$C1" -H "X-CSRF-Token: $T1" -F "file=@$WORK/x.gif;type=image/gif" "$BASE/api/v1/preferences/wallpaper")
check "GIF 扩展名被拒 415" "$code" "415"
printf 'not-an-image' > "$WORK/fake.png"
code=$(curl -s -o /dev/null -w '%{http_code}' -b "$C1" -H "X-CSRF-Token: $T1" -F "file=@$WORK/fake.png;type=image/png" "$BASE/api/v1/preferences/wallpaper")
check "伪造 PNG（文件头不符）被拒 415" "$code" "415"

code=$(curl -s -o /dev/null -w '%{http_code}' -b "$C1" -X DELETE -H "X-CSRF-Token: $T1" "$BASE/api/v1/preferences/wallpaper")
check "删除自定义壁纸 200" "$code" "200"
code=$(curl -s -o /dev/null -w '%{http_code}' -b "$C1" "$BASE/api/v1/preferences/wallpaper")
check "删除后下载 404" "$code" "404"

code=$(curl -s -o /dev/null -w '%{http_code}' -b "$C1" -X PUT -H 'Content-Type: application/json' -H "X-CSRF-Token: $T1" -d '{"wallpaper":"custom"}' "$BASE/api/v1/preferences")
check "无自定义壁纸时切 custom 返回 409" "$code" "409"

R=$(curl -s "$BASE/api/v1")
echo "$R" | python3 -c 'import sys,json;d=json.load(sys.stdin);assert d["version"]=="0.7.0" and d["stage"]=="phase7-pro-workspace", d;print("版本标识正确")' \
  && ok "版本 0.7.0 / stage phase7-pro-workspace" || bad "版本标识" "$R"

echo "----"
echo "通过 $PASS 项，失败 $FAIL 项"
rm -rf "$WORK"
[ "$FAIL" -eq 0 ]

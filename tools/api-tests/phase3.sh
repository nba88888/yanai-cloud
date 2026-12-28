#!/usr/bin/env bash
# 第三阶段真实接口验证：全部走 HTTP，不用测试客户端
set -u
B=http://127.0.0.1:8000
T=$(mktemp -d)
pass=0; fail=0
chk() { # chk 描述 期望 实际
  if [ "$2" = "$3" ]; then echo "  ✅ $1（$3）"; pass=$((pass+1));
  else echo "  ❌ $1（期望 $2，实际 $3）"; fail=$((fail+1)); fi
}
j() { python3 -c "import sys,json;d=json.load(sys.stdin);print(eval(sys.argv[1],{'d':d}))" "$1"; }

EMAIL="phase3.$(date +%s)@example.com"
PW="Yanai2026pass"
echo "== 1. 注册（Cookie 会话）=="
code=$(curl -s -c $T/a.jar -o $T/a.json -w '%{http_code}' -X POST $B/api/v1/auth/register \
  -H 'Content-Type: application/json' -H 'X-Device-Name: %E5%AE%98%E6%96%B9%E7%BD%91%E9%A1%B5' -H 'X-Device-Platform: Web' \
  -d "{\"email\":\"$EMAIL\",\"password\":\"$PW\"}")
chk "注册返回 201" 201 "$code"
CSRF_A=$(awk '/yanai_csrf/{print $7}' $T/a.jar)
grep -q "yanai_access" $T/a.jar && echo "  ✅ access cookie 已写入 jar" && pass=$((pass+1)) || { echo "  ❌ 无 access cookie"; fail=$((fail+1)); }
chk "HttpOnly cookie 数（access+refresh）" 2 "$(grep -c '#HttpOnly_127.0.0.1' $T/a.jar)"

echo "== 2. 认证与 CSRF =="
chk "GET /auth/me" 200 "$(curl -s -b $T/a.jar -o /dev/null -w '%{http_code}' $B/api/v1/auth/me)"
chk "无 CSRF 写操作被拒" 403 "$(curl -s -b $T/a.jar -o /dev/null -w '%{http_code}' -X POST $B/api/v1/conversations -H 'Content-Type: application/json' -d '{"title":"x"}')"
chk "带 CSRF 可写" 201 "$(curl -s -b $T/a.jar -H "X-CSRF-Token: $CSRF_A" -o $T/conv.json -w '%{http_code}' -X POST $B/api/v1/conversations -H 'Content-Type: application/json' -d '{"title":"第三阶段验证"}')"
CID=$(cat $T/conv.json | j "d['id']")
curl -s -b $T/a.jar -H "X-CSRF-Token: $CSRF_A" -X POST $B/api/v1/conversations/$CID/messages -H 'Content-Type: application/json' -d '{"content":"这条消息写入真实数据库"}' >/dev/null
chk "消息写入" 200 "$(curl -s -b $T/a.jar -o /dev/null -w '%{http_code}' $B/api/v1/conversations/$CID)"

echo "== 3. 第二台设备登录 + 设备列表 =="
curl -s -c $T/b.jar -o $T/b.json -X POST $B/api/v1/auth/login -H 'Content-Type: application/json' \
  -H 'X-Device-Name: iPhone%2015' -H 'X-Device-Platform: iOS' -d "{\"email\":\"$EMAIL\",\"password\":\"$PW\"}" >/dev/null
CSRF_B=$(awk '/yanai_csrf/{print $7}' $T/b.jar)
curl -s -b $T/a.jar $B/api/v1/sessions > $T/sess.json
chk "设备列表 2 台" 2 "$(cat $T/sess.json | j "len(d)")"
chk "设备名/平台已记录" "iPhone 15|iOS" "$(cat $T/sess.json | j "[s['device_name']+'|'+s['platform'] for s in d if not s['current']][0]")"
BID=$(cat $T/sess.json | j "[s['id'] for s in d if not s['current']][0]")

echo "== 4. 远程退出单设备（令牌立刻失效）=="
chk "远程退出返回 200" 200 "$(curl -s -b $T/a.jar -H "X-CSRF-Token: $CSRF_A" -o /dev/null -w '%{http_code}' -X DELETE $B/api/v1/sessions/$BID)"
chk "被退出设备 me=401" 401 "$(curl -s -b $T/b.jar -o /dev/null -w '%{http_code}' $B/api/v1/auth/me)"
chk "被退出设备 refresh=401" 401 "$(curl -s -b $T/b.jar -H "X-CSRF-Token: $CSRF_B" -o /dev/null -w '%{http_code}' -X POST $B/api/v1/auth/refresh)"
chk "原设备仍在线" 200 "$(curl -s -b $T/a.jar -o /dev/null -w '%{http_code}' $B/api/v1/auth/me)"

echo "== 5. 刷新令牌轮换与重放防护 =="
curl -s -c $T/c.jar -o /dev/null -X POST $B/api/v1/auth/login -H 'Content-Type: application/json' \
  -H 'X-Device-Name: Chrome' -d "{\"email\":\"$EMAIL\",\"password\":\"$PW\"}"
OLD_R=$(awk '/yanai_refresh/{print $7}' $T/c.jar)
CSRF_C=$(awk '/yanai_csrf/{print $7}' $T/c.jar)
chk "refresh 成功" 200 "$(curl -s -b $T/c.jar -c $T/c.jar -H "X-CSRF-Token: $CSRF_C" -o /dev/null -w '%{http_code}' -X POST $B/api/v1/auth/refresh)"
NEW_R=$(awk '/yanai_refresh/{print $7}' $T/c.jar)
[ "$OLD_R" != "$NEW_R" ] && { echo "  ✅ 刷新令牌已轮换"; pass=$((pass+1)); } || { echo "  ❌ 刷新令牌未轮换"; fail=$((fail+1)); }
CSRF_C2=$(awk '/yanai_csrf/{print $7}' $T/c.jar)
# 双提交要求 cookie 与 header 同时匹配，所以重放时要带上当前 csrf cookie
chk "旧刷新令牌重放被拒" 401 "$(curl -s -H "Cookie: yanai_refresh=$OLD_R; yanai_csrf=$CSRF_C2" -H "X-CSRF-Token: $CSRF_C2" -o /dev/null -w '%{http_code}' -X POST $B/api/v1/auth/refresh)"

echo "== 6. 多账号隔离 =="
EMAIL2="phase3b.$(date +%s)@example.com"
curl -s -c $T/u2.jar -o $T/u2.json -X POST $B/api/v1/auth/register -H 'Content-Type: application/json' \
  -H 'X-Device-Name: OtherUser' -d "{\"email\":\"$EMAIL2\",\"password\":\"$PW\"}"
CSRF_U2=$(awk '/yanai_csrf/{print $7}' $T/u2.jar)
chk "他人会话列表看不到我的设备" 1 "$(curl -s -b $T/u2.jar $B/api/v1/sessions | j "len(d)")"
chk "越权撤销他人会话=404" 404 "$(curl -s -b $T/u2.jar -H "X-CSRF-Token: $CSRF_U2" -o /dev/null -w '%{http_code}' -X DELETE $B/api/v1/sessions/$BID)"
chk "我的设备仍在" 200 "$(curl -s -b $T/a.jar -o /dev/null -w '%{http_code}' $B/api/v1/auth/me)"

echo "== 7. 5 台设备上限 =="
EMAIL3="phase3c.$(date +%s)@example.com"
curl -s -c $T/d1.jar -o /dev/null -X POST $B/api/v1/auth/register -H 'Content-Type: application/json' \
  -H 'X-Device-Name: D1' -d "{\"email\":\"$EMAIL3\",\"password\":\"$PW\"}"
for i in 2 3 4 5; do
  curl -s -c $T/d$i.jar -o /dev/null -X POST $B/api/v1/auth/login -H 'Content-Type: application/json' -H "X-Device-Name: D$i" \
    -d "{\"email\":\"$EMAIL3\",\"password\":\"$PW\"}"
done
chk "已有 5 台在线" 5 "$(curl -s -b $T/d1.jar $B/api/v1/sessions | j "len(d)")"
code6=$(curl -s -o $T/d6.json -w '%{http_code}' -X POST $B/api/v1/auth/login -H 'Content-Type: application/json' -H 'X-Device-Name: D6' -d "{\"email\":\"$EMAIL3\",\"password\":\"$PW\"}")
chk "第 6 台被拒 409" 409 "$code6"
chk "拒绝信息含上限说明" 1 "$(cat $T/d6.json | python3 -c 'import sys,json;print(1 if "5 台" in json.load(sys.stdin)["detail"] else 0)')"
D2=$(curl -s -b $T/d1.jar $B/api/v1/sessions | j "[s['id'] for s in d if s['device_name']=='D2'][0]")
CSRF_D1=$(awk '/yanai_csrf/{print $7}' $T/d1.jar)
curl -s -b $T/d1.jar -H "X-CSRF-Token: $CSRF_D1" -X DELETE $B/api/v1/sessions/$D2 >/dev/null
chk "退出 1 台后第 6 台可登录" 200 "$(curl -s -o /dev/null -w '%{http_code}' -X POST $B/api/v1/auth/login -H 'Content-Type: application/json' -H 'X-Device-Name: D6' -d "{\"email\":\"$EMAIL3\",\"password\":\"$PW\"}")"

echo "== 8. 登录失败限流 =="
EMAIL4="phase3d.$(date +%s)@example.com"
curl -s -c $T/e.jar -o /dev/null -X POST $B/api/v1/auth/register -H 'Content-Type: application/json' -H 'X-Device-Name: E1' -d "{\"email\":\"$EMAIL4\",\"password\":\"$PW\"}"
for i in 1 2 3 4 5; do curl -s -o /dev/null -X POST $B/api/v1/auth/login -H 'Content-Type: application/json' -d "{\"email\":\"$EMAIL4\",\"password\":\"wrongpass1\"}"; done
chk "第 6 次尝试 429" 429 "$(curl -s -o /dev/null -w '%{http_code}' -X POST $B/api/v1/auth/login -H 'Content-Type: application/json' -d "{\"email\":\"$EMAIL4\",\"password\":\"wrongpass1\"}")"
chk "锁定期间正确密码也 429" 429 "$(curl -s -o /dev/null -w '%{http_code}' -X POST $B/api/v1/auth/login -H 'Content-Type: application/json' -d "{\"email\":\"$EMAIL4\",\"password\":\"$PW\"}")"
chk "锁定响应带 Retry-After" 1 "$(curl -s -D - -o /dev/null -X POST $B/api/v1/auth/login -H 'Content-Type: application/json' -d "{\"email\":\"$EMAIL4\",\"password\":\"$PW\"}" | grep -ci 'retry-after')"

echo "== 9. 改密撤销其他会话 =="
chk "改密成功" 200 "$(curl -s -b $T/a.jar -H "X-CSRF-Token: $CSRF_A" -o $T/pw.json -w '%{http_code}' -X POST $B/api/v1/auth/change-password -H 'Content-Type: application/json' -d "{\"current_password\":\"$PW\",\"new_password\":\"NewYanai2026\"}")"
chk "其他会话被撤销数" 1 "$(cat $T/pw.json | j "d['revoked_others']")"
chk "其他设备已失效" 401 "$(curl -s -b $T/c.jar -o /dev/null -w '%{http_code}' $B/api/v1/auth/me)"
chk "当前设备仍在线" 200 "$(curl -s -b $T/a.jar -o /dev/null -w '%{http_code}' $B/api/v1/auth/me)"
chk "旧密码登录失败" 401 "$(curl -s -o /dev/null -w '%{http_code}' -X POST $B/api/v1/auth/login -H 'Content-Type: application/json' -d "{\"email\":\"$EMAIL\",\"password\":\"$PW\"}")"
chk "新密码登录成功" 200 "$(curl -s -o /dev/null -w '%{http_code}' -X POST $B/api/v1/auth/login -H 'Content-Type: application/json' -d "{\"email\":\"$EMAIL\",\"password\":\"NewYanai2026\"}")"

echo "== 10. 全部设备退出 =="
chk "revoke-all 200" 200 "$(curl -s -b $T/a.jar -H "X-CSRF-Token: $CSRF_A" -o /dev/null -w '%{http_code}' -X POST $B/api/v1/sessions/revoke-all)"
chk "退出后 me=401" 401 "$(curl -s -b $T/a.jar -o /dev/null -w '%{http_code}' $B/api/v1/auth/me)"

echo "== 11. 安全日志真实落库 =="
psql "postgresql://yanai:change_this_local_password@127.0.0.1:5432/yanai" -tA -c \
 "select event||':'||count(*) from security_events where user_id=(select id from users where email='$EMAIL') group by event order by event" | sed 's/^/  · /'
echo
echo "结果：$pass 通过 / $fail 失败"
rm -rf $T
[ "$fail" -eq 0 ] || exit 1

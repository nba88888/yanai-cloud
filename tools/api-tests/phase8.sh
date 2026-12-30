#!/usr/bin/env bash
# 第八阶段真实 HTTP 验收：设备配对、只读任务、写任务审批门、执行回执、撤销与隔离
# 设备端在这里由一个按协议实现的 HTTP 客户端扮演（不是模拟返回，是真的走接口）
set -uo pipefail
BASE="${BASE:-http://127.0.0.1:8000}"
PASS=0; FAIL=0
ok(){ PASS=$((PASS+1)); echo "✅ $1"; }
bad(){ FAIL=$((FAIL+1)); echo "❌ $1  -> $2"; }
check(){ [ "$2" = "$3" ] && ok "$1" || bad "$1" "期望 $3 实得 $2"; }
jget(){ python3 -c "import sys,json;d=json.load(sys.stdin);print($1)" 2>/dev/null; }

reg(){
  curl -s -c "$2" -H 'Content-Type: application/json' -H 'X-Device-Name: cli' \
    -d "{\"email\":\"$1\",\"password\":\"yanai2026pass\",\"display_name\":\"测试\"}" \
    "$BASE/api/v1/auth/register"
}
csrfc(){ grep yanai_csrf "$1" | awk '{print $7}'; }

E1="p8a_$(date +%s)@example.com"
E2="p8b_$(date +%s)@example.com"
WORK=$(mktemp -d); C1="$WORK/c1"; C2="$WORK/c2"
R=$(reg "$E1" "$C1"); T1=$(csrfc "$C1")
[ -n "$T1" ] && ok "账号 A 注册（Cookie + CSRF）" || bad "账号 A 注册" "$R"
R=$(reg "$E2" "$C2"); T2=$(csrfc "$C2")
[ -n "$T2" ] && ok "账号 B 注册" || bad "账号 B 注册" "$R"

# 1. 配对码
PC=$(curl -s -b "$C1" -X POST -H "X-CSRF-Token: $T1" "$BASE/api/v1/devices/pair-code")
CODE=$(echo "$PC" | jget 'd["code"]')
echo "$CODE" | grep -Eq '^[A-Z0-9]{4}-[A-Z0-9]{4}$' && ok "生成配对码 $CODE" || bad "生成配对码" "$PC"

# 2. 设备注册（无 Cookie，纯协议）
REG=$(curl -s -H 'Content-Type: application/json' \
  -d "{\"code\":\"$CODE\",\"name\":\"台式机\",\"platform\":\"windows\",\"agent_version\":\"0.1.0\",\"capabilities\":[\"env\",\"read_file\",\"command\"]}" \
  "$BASE/api/v1/agent/register")
DEV=$(echo "$REG" | jget 'd["device_id"]'); TOK=$(echo "$REG" | jget 'd["device_token"]')
[ -n "$DEV" ] && [ "${TOK:0:5}" = "yand_" ] && ok "设备注册成功 device_id=$DEV" || bad "设备注册" "$REG"
AUTH="Authorization: Bearer $TOK"

# 3. 配对码一次性
C2ND=$(echo "$REG" | jget 'd.get("device_id")')
CODE2=$(curl -s -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' \
  -d "{\"code\":\"$CODE\",\"name\":\"重复\",\"platform\":\"windows\"}" "$BASE/api/v1/agent/register")
check "配对码重复使用被拒" "$CODE2" "409"

# 4. 只读任务直接进队列
MK=$(curl -s -b "$C1" -X POST -H 'Content-Type: application/json' -H "X-CSRF-Token: $T1" \
  -d '{"kind":"env","title":"看机器状态","payload":{}}' "$BASE/api/v1/devices/$DEV/tasks")
UID1=$(echo "$MK" | jget 'd["task_uid"]'); ST1=$(echo "$MK" | jget 'd["status"]')
check "只读任务状态 queued" "$ST1" "queued"

# 5. 设备领取
CL=$(curl -s -X POST -H "$AUTH" "$BASE/api/v1/agent/claim")
CUID=$(echo "$CL" | jget 'd["task"]["task_uid"]'); CST=$(echo "$CL" | jget 'd["task"]["status"]')
check "设备领取到正确的任务" "$CUID" "$UID1"
check "领取后进入 running" "$CST" "running"

# 6. 回传结果
RS=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"status":"succeeded","result":"host=WIN-TEST cpu=8 mem=32GB","exit_code":0}' \
  "$BASE/api/v1/agent/tasks/$UID1/result")
check "回传执行结果" "$RS" "200"
DET=$(curl -s -b "$C1" "$BASE/api/v1/devices/tasks/$UID1")
DST=$(echo "$DET" | jget 'd["status"]'); DRES=$(echo "$DET" | jget 'd["result"]')
check "任务最终状态 succeeded" "$DST" "succeeded"
echo "$DRES" | grep -q "host=WIN-TEST" && ok "结果内容落库且可读回" || bad "结果内容" "$DRES"

# 7. 重复回传被拒
RP=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"status":"succeeded","result":"重放"}' "$BASE/api/v1/agent/tasks/$UID1/result")
check "重复回传被拒" "$RP" "409"

# 8. 写任务必须审批，未审批的领不到
W1=$(curl -s -b "$C1" -X POST -H 'Content-Type: application/json' -H "X-CSRF-Token: $T1" \
  -d '{"kind":"command","payload":{"command":"whoami"}}' "$BASE/api/v1/devices/$DEV/tasks")
WID=$(echo "$W1" | jget 'd["task_uid"]'); WST=$(echo "$W1" | jget 'd["status"]'); WRISK=$(echo "$W1" | jget 'd["risk"]')
check "命令任务停在待审批" "$WST" "pending_approval"
check "命令任务标记为写操作" "$WRISK" "write"
CL2=$(curl -s -X POST -H "$AUTH" "$BASE/api/v1/agent/claim")
WNULL=$(echo "$CL2" | jget 'd["task"]')
check "未审批的写任务领不到" "$WNULL" "None"

# 9. 审批后能领到并执行
AP=$(curl -s -o /dev/null -w '%{http_code}' -X POST -b "$C1" -H 'Content-Type: application/json' \
  -H "X-CSRF-Token: $T1" -d '{"note":"允许执行"}' "$BASE/api/v1/devices/tasks/$WID/approve")
check "审批接口返回 200" "$AP" "200"
CL3=$(curl -s -X POST -H "$AUTH" "$BASE/api/v1/agent/claim")
C3UID=$(echo "$CL3" | jget 'd["task"]["task_uid"]')
check "审批后设备拿到该命令任务" "$C3UID" "$WID"
RS2=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"status":"succeeded","result":"desktop-abc\\administrator","exit_code":0}' \
  "$BASE/api/v1/agent/tasks/$WID/result")
check "命令任务回传成功" "$RS2" "200"

# 10. 未知指令与缺字段校验
BAD1=$(curl -s -o /dev/null -w '%{http_code}' -b "$C1" -X POST -H 'Content-Type: application/json' \
  -H "X-CSRF-Token: $T1" -d '{"kind":"format_disk","payload":{}}' "$BASE/api/v1/devices/$DEV/tasks")
check "未知指令类别被拒" "$BAD1" "422"
BAD2=$(curl -s -o /dev/null -w '%{http_code}' -b "$C1" -X POST -H 'Content-Type: application/json' \
  -H "X-CSRF-Token: $T1" -d '{"kind":"read_file","payload":{}}' "$BASE/api/v1/devices/$DEV/tasks")
check "缺少 path 被拒" "$BAD2" "422"

# 11. 设备列表与在线状态
DV=$(curl -s -b "$C1" "$BASE/api/v1/devices")
ON=$(echo "$DV" | jget 'd["devices"][0]["online"]')
check "设备显示在线" "$ON" "True"

# 12. 账号隔离
X1=$(curl -s -o /dev/null -w '%{http_code}' -b "$C2" "$BASE/api/v1/devices/tasks/$UID1")
check "他人任务 404" "$X1" "404"
X2=$(curl -s -o /dev/null -w '%{http_code}' -X DELETE -b "$C2" -H "X-CSRF-Token: $T2" "$BASE/api/v1/devices/$DEV")
check "他人设备撤销 404" "$X2" "404"

# 13. 无令牌 401
NT=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$BASE/api/v1/agent/claim")
check "设备端无令牌 401" "$NT" "401"
BT=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Authorization: Bearer yand_deadbeefdeadbeef' "$BASE/api/v1/agent/claim")
check "设备端错误令牌 401" "$BT" "401"

# 15. 令牌轮换：旧令牌立刻失效，新令牌可用
ROT=$(curl -s -X POST -H "$AUTH" "$BASE/api/v1/agent/token/rotate")
NEWTOK=$(echo "$ROT" | jget 'd["device_token"]')
ROTC=$(echo "$ROT" | jget 'd.get("device_id")')
[ -n "$NEWTOK" ] && [ "$NEWTOK" != "None" ] && ok "令牌轮换返回新令牌" || bad "令牌轮换返回值" "$ROT"
OLD1=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "$AUTH" "$BASE/api/v1/agent/heartbeat")
check "轮换后旧令牌 401" "$OLD1" "401"
NEW1=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "Authorization: Bearer $NEWTOK" "$BASE/api/v1/agent/heartbeat")
check "轮换后新令牌可用" "$NEW1" "200"
AUTH="Authorization: Bearer $NEWTOK"

# 16. 破坏性指令必须单独确认
DELT=$(curl -s -b "$C1" -X POST -H 'Content-Type: application/json' -H "X-CSRF-Token: $T1" \
  -d '{"kind":"delete_file","payload":{"path":"C:\\tmp\\p8.txt"}}' "$BASE/api/v1/devices/$DEV/tasks")
DID=$(echo "$DELT" | jget 'd["task_uid"]'); DRISK=$(echo "$DELT" | jget 'd["risk"]')
check "删除文件标记为破坏性" "$DRISK" "destructive"
DNO=$(curl -s -o /dev/null -w '%{http_code}' -X POST -b "$C1" -H 'Content-Type: application/json' \
  -H "X-CSRF-Token: $T1" -d '{"note":"批准"}' "$BASE/api/v1/devices/tasks/$DID/approve")
check "未确认的破坏性指令被拒 422" "$DNO" "422"
DYES=$(curl -s -o /dev/null -w '%{http_code}' -X POST -b "$C1" -H 'Content-Type: application/json' \
  -H "X-CSRF-Token: $T1" -d '{"note":"确认删除","confirm":true}' "$BASE/api/v1/devices/tasks/$DID/approve")
check "确认后可批准 200" "$DYES" "200"

# 17. 心跳会带出正在执行的任务与超时回收结果
HB=$(curl -s -X POST -H "$AUTH" "$BASE/api/v1/agent/heartbeat")
RUNK=$(echo "$HB" | jget 'len(d["running"])')
[ "$RUNK" -ge 0 ] 2>/dev/null && ok "心跳返回执行中任务清单" || bad "心跳结构" "$HB"

echo
# 17. 命令白名单与审批门（在撤销设备之前执行）
CMDBAD=$(curl -s -o /dev/null -w '%{http_code}' -b "$C1" -X POST -H 'Content-Type: application/json' \
  -H "X-CSRF-Token: $T1" -d '{"kind":"command","payload":{"command":"rm -rf /"}}' "$BASE/api/v1/devices/$DEV/tasks")
check "白名单外命令 422" "$CMDBAD" "422"
CMDDANGER=$(curl -s -o /dev/null -w '%{http_code}' -b "$C1" -X POST -H 'Content-Type: application/json' \
  -H "X-CSRF-Token: $T1" -d '{"kind":"command","payload":{"command":"del C:\\tmp\\p8.txt"}}' "$BASE/api/v1/devices/$DEV/tasks")
check "未声明能力的危险命令 422" "$CMDDANGER" "422"
CMDMETA=$(curl -s -o /dev/null -w '%{http_code}' -b "$C1" -X POST -H 'Content-Type: application/json' \
  -H "X-CSRF-Token: $T1" -d '{"kind":"command","payload":{"command":"dir C:\\tmp | more"}}' "$BASE/api/v1/devices/$DEV/tasks")
check "命令含管道元字符 422" "$CMDMETA" "422"
CMDTOO=$(python3 - <<EOF
print("x"*280)
EOF
)
CMDLONG=$(curl -s -o /dev/null -w '%{http_code}' -b "$C1" -X POST -H 'Content-Type: application/json' \
  -H "X-CSRF-Token: $T1" -d "{\"kind\":\"command\",\"payload\":{\"command\":\"whoami $CMDTOO\"}}" "$BASE/api/v1/devices/$DEV/tasks")
check "超长命令 422" "$CMDLONG" "422"
CMDT=$(curl -s -b "$C1" -X POST -H 'Content-Type: application/json' -H "X-CSRF-Token: $T1" \
  -d '{"kind":"command","payload":{"command":"whoami"}}' "$BASE/api/v1/devices/$DEV/tasks")
CMDUID=$(echo "$CMDT" | jget 'd["task_uid"]'); CMDRISK=$(echo "$CMDT" | jget 'd["risk"]'); CMDST=$(echo "$CMDT" | jget 'd["status"]')
check "白名单只读命令标记为写操作" "$CMDRISK" "write"
check "白名单只读命令也要审批" "$CMDST" "pending_approval"
CMDCLAIM=$(curl -s -X POST -H "$AUTH" "$BASE/api/v1/agent/claim" | jget 'd["task"]["task_uid"]')
if [ "$CMDCLAIM" = "$CMDUID" ]; then
  bad "未批准的只读命令领不到" "没批准却把 $CMDUID 领走了"
else
  ok "未批准的只读命令领不到（队列里其他任务照常）"
fi

# 17.1 通用解释器与严格参数：一律 422（不能借参数执行任意脚本）
for BADC in 'powershell -c whoami' 'cmd /c whoami' 'wmic process list' 'python -c print(1)'; do
  CCODE=$(curl -s -o /dev/null -w '%{http_code}' -b "$C1" -X POST -H 'Content-Type: application/json' \
    -H "X-CSRF-Token: $T1" -d "{\"kind\":\"command\",\"payload\":{\"command\":\"$BADC\"}}" "$BASE/api/v1/devices/$DEV/tasks")
  check "解释器命令被拒：${BADC%% *}" "$CCODE" "422"
done
# 17.2 参数绕过 / 注入 / 穿越 / 危险参数
declare -a BADCMDS=(
  'tasklist /fo xml'
  'ipconfig /release'
  'shutdown /r'
  'dir C:\tmp & whoami'
  'dir C:\tmp\..\..\Windows'
  'del C:\tmp\*.txt'
  'del C:\Windows\System32\cmd.exe'
  'type ..\..\etc\passwd'
)
for BADC in "${BADCMDS[@]}"; do
  ESC=${BADC//\\/\\\\}
  CCODE=$(curl -s -o /dev/null -w '%{http_code}' -b "$C1" -X POST -H 'Content-Type: application/json' \
    -H "X-CSRF-Token: $T1" -d "{\"kind\":\"command\",\"payload\":{\"command\":\"$ESC\"}}" "$BASE/api/v1/devices/$DEV/tasks")
  check "危险命令被拒：$BADC" "$CCODE" "422"
done

# 18. 迟到回执必须被拒（deadline 已过的任务不能落库）
LATE=$(curl -s -b "$C1" -X POST -H 'Content-Type: application/json' -H "X-CSRF-Token: $T1" \
  -d '{"kind":"env","payload":{"timeout_s":5}}' "$BASE/api/v1/devices/$DEV/tasks")
LUID=$(echo "$LATE" | jget 'd["task_uid"]')
LCLAIM=$(curl -s -X POST -H "$AUTH" "$BASE/api/v1/agent/claim" | jget 'd["task"]["task_uid"]')
check "领取超时用例任务" "$LCLAIM" "$LUID"
sleep 7
LRES=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"status":"succeeded","output":"late"}' "$BASE/api/v1/agent/tasks/$LUID/result")
check "迟到回执被拒 409" "$LRES" "409"
LDETAIL=$(curl -s -b "$C1" "$BASE/api/v1/devices/tasks/$LUID")
LDST=$(echo "$LDETAIL" | jget 'd["status"]')
if [ "$LDST" = "queued" ] || [ "$LDST" = "failed" ]; then
  ok "迟到回执后任务按超时规则收尾（$LDST）"
else
  bad "迟到回执后任务状态" "期望 queued 或 failed 实得 $LDST"
fi

# 14. 撤销设备 → 令牌立即失效
RV=$(curl -s -o /dev/null -w '%{http_code}' -X DELETE -b "$C1" -H "X-CSRF-Token: $T1" "$BASE/api/v1/devices/$DEV")
check "撤销设备 200" "$RV" "200"
RV1=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "$AUTH" "$BASE/api/v1/agent/claim")
check "撤销后设备令牌 401" "$RV1" "401"
RV2=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' -H "X-CSRF-Token: $T1" \
  -d '{"kind":"env","payload":{}}' -b "$C1" "$BASE/api/v1/devices/$DEV/tasks")
check "撤销后不能下发指令" "$RV2" "409"

echo "==== phase8 结果：通过 $PASS 项，失败 $FAIL 项 ===="
rm -rf "$WORK"
[ "$FAIL" -eq 0 ]

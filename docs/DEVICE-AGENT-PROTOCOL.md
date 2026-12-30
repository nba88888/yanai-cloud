# 设备端接入协议（Device Agent Protocol v1）

这份文档是"云端如何控制我在自己电脑上的东西"的唯一契约。
盐AI 平台侧已经按它实现并通过验收；桌面端（YAN AI Bridge / 任何自研 Agent）只要实现下面 5 个接口，
就能出现在网页的「Windows 电脑助手」里，任务、审批、回执全部真实落库。

## 1. 边界先说清楚

- 平台**不主动连你的电脑**，没有反向连接、没有内网穿透、不开放任何入站端口。
- 桌面端**主动出站**调用平台接口，一次只领一条任务，执行完回传结果。
- 写类指令不会自动执行：平台先把它挂在 `pending_approval`，账号本人在网页点"批准"才进队列。
- 平台只存设备令牌的 SHA-256；令牌明文只在注册响应里出现一次，泄漏后可用 `token/rotate` 立即换掉。
- 每条任务都有回执截止时间：超时未回执的只读任务自动重排队（最多 3 次），写类任务只判失败、不自动重试。
- 命令执行走云端白名单：`command` 只接受目录内的命令名与参数模式（见第 6 节），
  命令行里的 `| & ; < > ^ %`、换行、超长参数一律 422；危险命令还要求设备声明 `dangerous_command` 能力。

### 1.1 云端协议已完成，Windows Bridge 尚未接入

这两件事必须分开看，不能互相代替：

| 层面 | 状态 | 依据 |
|---|---|---|
| 云端协议（配对、令牌、队列、审批、回执、超时、审计） | **已完成**，有真实 HTTP 与并发测试 | `backend/tests/test_phase8*.py`、`tools/api-tests/phase8.sh` |
| Windows Bridge 设备端程序（在你电脑上真执行命令） | **尚未接入** | 本机 YAN AI Bridge 未实现设备令牌层（见第 9 节） |

因此在 Bridge 接上之前，「Windows 电脑助手」只能完成"配对 + 下发 + 审批 + 回执"的协议闭环，
**不能真正远程控制电脑**。网页和设备列表里显示的"在线"只表示设备端在按协议发心跳，
不代表 Bridge 能执行任务；任务要真的跑起来，必须先有设备端程序按本协议实现 5 个接口。

## 2. 配对（一次性）

1. 用户在网页「Windows 电脑助手」点"生成配对码"，得到形如 `K7F2-9MQA` 的码，10 分钟有效、只能用一次。
2. 桌面端用这个码换自己的长期令牌：

```
POST /api/v1/agent/register
Content-Type: application/json

{"code":"K7F2-9MQA","name":"办公室台式机","platform":"windows",
 "agent_version":"0.5.0","capabilities":["env","read_file","list_dir","command"]}

201 → {"device_id":12,"device_token":"yand_<48 hex>","user_id":3,"note":"..."}
```

`device_token` 必须存在本机安全存储（Windows 用 DPAPI），**不要写进源码、日志、Git**。

## 3. 心跳

```
POST /api/v1/agent/heartbeat
Authorization: Bearer yand_...
→ {"ok":true,"queued":2,
   "running":[{"task_uid":"dt-...","kind":"env","attempts":1,"deadline_at":"..."}],
   "reaped":{"requeued":0,"failed":0},
   "server_time":"..."}
```

平台 120 秒内收到过心跳即视为在线；超时显示离线（不改数据，只改展示）。

心跳顺带做两件事：① 告诉你"你手上还有哪些任务在执行"（断线重连后据此对齐，不要重复执行）；
② 把自己超时未回执的任务收掉——只读任务会重新排队，你可以再 `claim` 到它。

## 4. 领取任务

```
POST /api/v1/agent/claim
Authorization: Bearer yand_...
→ {"task":{"task_uid":"dt-20261229103606-228eb4c6","kind":"env","payload":{},"status":"running",...}}
→ {"task":null}            # 队列空
```

平台用 `SELECT ... FOR UPDATE SKIP LOCKED` 保证同一条任务只会被领一次，
领到即置 `running`、记录 `started_at`，并把 `attempts` 加 1、写入 `deadline_at`（= 领取时间 +
`payload.timeout_s`，默认 120 秒，允许 5–900 秒）。同一条任务即使被两个进程并发领取，也只会成功一次。

## 5. 回传结果

```
POST /api/v1/agent/tasks/{task_uid}/result
Authorization: Bearer yand_...
{"status":"succeeded","result":"host=WIN-E2E cpu=8 mem=32GB","exit_code":0}
```

- `status` 只能是 `succeeded` / `failed`；失败时把原因写 `error`。
- 只有 `running` 状态的任务能回传，重复回传一律 409（防重放）。
- `result` 上限 10 万字符，超出截断；`exit_code` 必须在 -255..255。
- 超过 `deadline_at` 才回传的结果会被判为 409（任务已经按超时处理），所以设备端应在截止前重新心跳或加快回执。

## 5.1 令牌轮换

```
POST /api/v1/agent/token/rotate
Authorization: Bearer yand_<旧令牌>
200 → {"device_id":12,"device_token":"yand_<新令牌>","note":"..."}
```

- 轮换成功即刻生效：旧令牌立刻 401，新令牌马上可用；明文只在这一次响应里出现。
- 服务端按 `token_hash` 做条件更新，两个进程同时轮换只有一个成功，另一个 409——用当前令牌重试即可。
- 设备被撤销后轮换一律 401，需要重新配对。

## 6. 指令类别与权限

| kind | 含义 | risk | 是否需审批 | 必填字段 |
|---|---|---|---|---|
| `env` | 查询环境（主机名/系统/内存/磁盘） | read | 否 | — |
| `read_file` | 读文本文件（≤64KB） | read | 否 | `path` |
| `list_dir` | 列目录（≤200 条） | read | 否 | `path` |
| `command` | 执行白名单内命令 | write / destructive | **是** | `command` |
| `write_file` | 写文本文件 | write | **是** | `path`,`content` |
| `delete_file` | 删除文件 | destructive | **是（还要单独确认）** | `path` |
| `publish` | 发布结果（如写 Issue） | destructive | **是（还要单独确认）** | `target`,`summary` |

`destructive`（破坏性）指令除了审批，还必须在审批请求里带 `confirm=true`
（`POST /api/v1/devices/tasks/{uid}/approve {"note":"...","confirm":true}`），
否则直接 422。这是为了防止"顺手点一下批准"就把删除动作发出去。

平台只把白名单字段放进 payload，多余字段（例如 `{"run":"rm -rf /"}`）会被丢弃；
payload 超过 16KB 直接 413。

### 6.1 命令白名单（云端强制，不依赖设备端自觉）

`command` 不是"任意命令行"。云端只放行下表这 13 个固定动作，
命令名、参数个数、参数格式、路径范围逐项写死；**通用解释器一律不在白名单**：

| 档位 | 命令 | 参数约束 |
|---|---|---|
| read（只读，仍需审批） | `whoami` `hostname` `ver` `systeminfo` | 不允许任何参数 |
| read | `ipconfig` | 只允许 `/all`，禁止 `/release` `/renew` `/flushdns` |
| read | `tasklist` | 只允许 `/fo table` `/fo csv` `/fo list`，禁止 `/v` `/s` `/svc` |
| read | `dir` `type` | 单个绝对路径（`C:\...` 或带引号），禁通配符、禁 `..`、禁 UNC |
| dangerous（危险） | `shutdown` | 只允许 `/s` 与可选 `/t 数字`，禁止 `/r` `/a` `/h` |
| dangerous | `taskkill` | 只允许 `/pid 数字` 或 `/im 进程名`，可加 `/f` |
| dangerous | `sc` | 只允许 `query|start|stop <服务名>`，禁止 `delete` `/create` |
| dangerous | `del` `rmdir` | 单个绝对路径（`rmdir` 可加 `/s /q`），禁通配符、禁 `..`、禁系统目录 |

明确被移除、不能再下发的命令（都是"能借参数执行任意东西"的入口）：
`powershell` `cmd` `wmic` `python` `mshta` `rundll32` `cscript` `bitsadmin`
以及 `net` `reg` `format` `diskpart` `schtasks` `bcdedit` `netsh`。

拒绝规则（任何一条命中都返回 422，任务不会进入队列）：

- 命令名为空、超过 260 字符、含换行或 `| & ; < > ^ % ` $` 任一字符。
- 命令名不在上表（含上表被移除的命令）→「命令不在云端白名单内」。
- 参数整串不匹配该命令的模式，或参数个数超过上限 →「参数不符合白名单模式 / 参数过多」。
- 路径含 `..`、含 `*` `?`、以 `\\` 开头、用正斜杠、或不是盘符绝对路径。
- `del` / `rmdir` 指向系统目录（`C:\`、`C:\Windows`、`C:\Program Files`、`C:\ProgramData` 及其子路径）→「不能作用于系统目录」。
- 危险命令但设备没声明 `dangerous_command` →「设备未声明 dangerous_command 能力」。
- 即便落在 read 档，`command` 任务的风险等级也统一按 `write` 处理，**必须用户批准**才下发；
  危险命令在审批时还必须带 `confirm=true`。也就是说，`confirm=true` 只是第二道确认，
  **不能替代白名单和能力声明**。

云端还会把白名单与拒绝字符随设备列表一起返回（`GET /api/v1/devices` 的 `command_policy`），
前端展示的就是真实生效的规则，不存在"界面写一套、后端放另一套"。

## 7. 状态机

```
提交 ─┬─ read ──────────────→ queued ──claim──→ running ──result──→ succeeded / failed
      └─ write → pending_approval ─┬─ approve ─→ queued（同上）
                                   ├─ reject  ─→ rejected
                                   └─ cancel  ─→ canceled
```

- `queued` / `pending_approval` 可取消；`running` 之后用户侧不能撤，只能等回传或等超时收掉。
- 待审批超过 **30 分钟**自动作废（`canceled`），不能"攒着以后批准"；设备已撤销时再审批一律 409。
- 设备被撤销时，它的 `pending_approval`、`queued` 与 `running` 任务全部改为 `canceled`，令牌立即 401。
- 超时：只读任务重排队到 `queued`（`attempts` 最多 3 次），写类/破坏性任务直接 `failed`，绝不自动重试。

## 8. 认证与鉴权

- 设备端只认 `Authorization: Bearer yand_...`，不碰用户 Cookie，因此这些接口不做 CSRF 双提交。
- 令牌错误、设备已撤销、令牌前缀不对，一律 401，不区分原因。
- 领取任务、审批、撤销、下发、回执都在数据库事务内对设备行/任务行加 `FOR UPDATE`，
  加锁顺序统一为「设备行 → 任务行」：撤销先拿到锁时领取直接 401、审批直接 409，
  不会出现"撤销后又被领走一条"或并发回执都成功的情况。
- 用户侧接口（`/api/v1/devices*`）走网页会话，按 `user_id` 过滤，越权一律 404。

## 9. 现有 Windows 端如何接上

本机已有的 YAN AI Bridge（`C:\Users\Administrator\YAN-AI-Agent`）已经具备同等能力
（六工具 MCP、异步任务队列、`pending_approval` 审批、审计轮转），但没有实现上面的
"设备令牌"这一层——它目前用 admin/bridge 令牌 + 本机回环。

**必须说清楚的三件事：**

1. 云端**不执行**任何命令。平台侧只有配对、排队、审批、回执、超时和审计，
   真正的命令执行发生在设备端程序里，云端一行代码都跑不到你的电脑上。
2. Windows Bridge **尚未接入**设备令牌协议，所以现在「Windows 电脑助手」只能完成
   "配对 → 下发 → 审批 → 回执"的协议闭环，**不能远程控制电脑**；
   设备列表里显示"在线"只代表它在按协议发心跳，不代表它能执行任务。
3. 接口自查字段可直接验证：`GET /api/v1/devices` 返回
   `executor.cloud_protocol = "ready"`、`executor.windows_bridge = "not_implemented"`、
   `executor.can_control_computer = false`。等 Bridge 真的按本协议实现并自报 `ready` 之前，
   任何"电脑控制已可用"的说法都是不成立的。

设备端程序接上之后，命令还需要过两道本机闸门：Bridge 侧的**本机白名单**（只允许它自己声明支持的
命令族）和系统的**权限边界**（不该用它所在账户能做的事一律拒绝）。云端白名单只是第一道闸，
它保证"下发的不是任意脚本"，不能保证"设备端一定安全执行"。

要接进平台，Bridge 侧只需增加一个适配器：

1. 新增 `DeviceAgentClient`：读 DPAPI 里的 `device_token`，实现 `heartbeat / claim / result` 三个调用；
2. 把平台 payload 映射到 Bridge 已有的六个工具（`env→yan_env`、`read_file→yan_read_file`、
   `list_dir` 需新增、`command` 走 Bridge 的命令白名单）；
3. 回传时把 Bridge 的 `result` 与 `exit_code` 原样上报，审批已经在平台侧完成，Bridge 侧不再二次审批。

平台侧不需要任何改动即可接收，因为接口契约就是按上面这份文档实现的，并由
`tools/api-tests/phase8.sh`（28 项真 HTTP）与 `tools/e2e-phase8.mjs`（30 项真点击）覆盖，
`backend/tests/test_phase8_hardening.py`（22 项加固用例）与 `frontend/e2e/device-center.spec.ts`（3 项真点击）覆盖本轮加固。

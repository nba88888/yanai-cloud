# 设备端接入协议（Device Agent Protocol v1）

这份文档是"云端如何控制我在自己电脑上的东西"的唯一契约。
盐AI 平台侧已经按它实现并通过验收；桌面端（YAN AI Bridge / 任何自研 Agent）只要实现下面 5 个接口，
就能出现在网页的「Windows 电脑助手」里，任务、审批、回执全部真实落库。

## 1. 边界先说清楚

- 平台**不主动连你的电脑**，没有反向连接、没有内网穿透、不开放任何入站端口。
- 桌面端**主动出站**调用平台接口，一次只领一条任务，执行完回传结果。
- 写类指令不会自动执行：平台先把它挂在 `pending_approval`，账号本人在网页点"批准"才进队列。
- 平台只存设备令牌的 SHA-256；令牌明文只在注册响应里出现一次。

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
→ {"ok":true,"queued":2,"server_time":"..."}
```

平台 120 秒内收到过心跳即视为在线；超时显示离线（不改数据，只改展示）。

## 4. 领取任务

```
POST /api/v1/agent/claim
Authorization: Bearer yand_...
→ {"task":{"task_uid":"dt-20261229103606-228eb4c6","kind":"env","payload":{},"status":"running",...}}
→ {"task":null}            # 队列空
```

平台用 `SELECT ... FOR UPDATE SKIP LOCKED` 保证同一条任务只会被领一次，
领到即置 `running` 并记录 `started_at`。

## 5. 回传结果

```
POST /api/v1/agent/tasks/{task_uid}/result
Authorization: Bearer yand_...
{"status":"succeeded","result":"host=WIN-E2E cpu=8 mem=32GB","exit_code":0}
```

- `status` 只能是 `succeeded` / `failed`；失败时把原因写 `error`。
- 只有 `running` 状态的任务能回传，重复回传一律 409（防重放）。
- `result` 上限 10 万字符，超出截断。

## 6. 指令类别与权限

| kind | 含义 | risk | 是否需审批 | 必填字段 |
|---|---|---|---|---|
| `env` | 查询环境（主机名/系统/内存/磁盘） | read | 否 | — |
| `read_file` | 读文本文件（≤64KB） | read | 否 | `path` |
| `list_dir` | 列目录（≤200 条） | read | 否 | `path` |
| `command` | 执行命令 | write | **是** | `command` |
| `write_file` | 写文本文件 | write | **是** | `path`,`content` |
| `delete_file` | 删除文件 | write | **是** | `path` |
| `publish` | 发布结果（如写 Issue） | write | **是** | `target`,`summary` |

平台只把白名单字段放进 payload，多余字段（例如 `{"run":"rm -rf /"}`）会被丢弃；
payload 超过 16KB 直接 413。

## 7. 状态机

```
提交 ─┬─ read ──────────────→ queued ──claim──→ running ──result──→ succeeded / failed
      └─ write → pending_approval ─┬─ approve ─→ queued（同上）
                                   ├─ reject  ─→ rejected
                                   └─ cancel  ─→ canceled
```

- `queued` / `pending_approval` 可取消；`running` 之后不能撤，只能等回传。
- 设备被撤销时，它的 `pending_approval` 与 `queued` 任务全部改为 `canceled`，令牌立即 401。

## 8. 认证与鉴权

- 设备端只认 `Authorization: Bearer yand_...`，不碰用户 Cookie，因此这些接口不做 CSRF 双提交。
- 令牌错误、设备已撤销、令牌前缀不对，一律 401，不区分原因。
- 用户侧接口（`/api/v1/devices*`）走网页会话，按 `user_id` 过滤，越权一律 404。

## 9. 现有 Windows 端如何接上

本机已有的 YAN AI Bridge（`C:\Users\Administrator\YAN-AI-Agent`）已经具备同等能力
（六工具 MCP、异步任务队列、`pending_approval` 审批、审计轮转），但没有实现上面的
"设备令牌"这一层——它目前用 admin/bridge 令牌 + 本机回环。

要接进平台，Bridge 侧只需增加一个适配器：

1. 新增 `DeviceAgentClient`：读 DPAPI 里的 `device_token`，实现 `heartbeat / claim / result` 三个调用；
2. 把平台 payload 映射到 Bridge 已有的六个工具（`env→yan_env`、`read_file→yan_read_file`、
   `list_dir` 需新增、`command` 走 Bridge 的命令白名单）；
3. 回传时把 Bridge 的 `result` 与 `exit_code` 原样上报，审批已经在平台侧完成，Bridge 侧不再二次审批。

平台侧不需要任何改动即可接收，因为接口契约就是按上面这份文档实现的，并由
`tools/api-tests/phase8.sh`（28 项真 HTTP）与 `tools/e2e-phase8.mjs`（30 项真点击）覆盖。

# 盐AI YAN AI — 云端平台

Next.js + TypeScript 前端、Python FastAPI 后端、PostgreSQL 数据库。当前进度：**第二阶段（PostgreSQL 真正接入）**。

- v0.1.0：第一阶段起步工程骨架（静态界面 + 健康检查）
- v0.2.0：第二阶段（数据库、迁移、鉴权、对话与消息云端保存）

## 技术栈

- Web：Next.js 14.2.21 + TypeScript（App Router，响应式 / 手机适配）
- API：FastAPI 0.115.6 + SQLAlchemy 2.0 + Alembic
- 数据库：PostgreSQL（本地开发用系统安装的 14/16，生产建议 16）
- 鉴权：bcrypt 密码哈希 + JWT（Bearer）
- 推理：由服务端模型适配层接云端 API；**不在本地跑大模型**（本阶段尚未接入模型）

## 目录

```
backend/    FastAPI 应用、Alembic 迁移、pytest 测试
frontend/   Next.js 工作台
docker-compose.yml   PostgreSQL 16（可选，需 Docker）
运行报告.md   各阶段真实执行结果
```

## 启动数据库（二选一）

Docker：

```bash
docker compose up -d db
```

本机已装 PostgreSQL（Ubuntu 示例）：

```bash
sudo pg_ctlcluster 14 main start
sudo -u postgres psql -c "CREATE ROLE yanai LOGIN PASSWORD '你的密码';"
sudo -u postgres createdb -O yanai yanai
```

## 启动后端

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate     Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env      # 然后填入真实 DATABASE_URL 与 SECRET_KEY
alembic upgrade head      # 建表（真实执行迁移，不靠 create_all）
uvicorn app.main:app --reload --port 8000
```

`SECRET_KEY` 生成方式：`openssl rand -hex 32` 或 `python -c "import secrets;print(secrets.token_hex(32))"`。
**`.env` 不入库**（已在 `.gitignore` 中排除），任何密钥都不要提交。

健康检查：

- `GET http://localhost:8000/health`
- `GET http://localhost:8000/api/v1/health/db` → 返回真实连接状态与四张表的行数

## 启动前端

```bash
cd frontend
npm install
cp .env.local.example .env.local
npm run dev        # 开发：http://localhost:3000
# 生产：npm run build && npm start
```

前端默认通过 Next 同源代理 `/backend/*` 转发到 `http://127.0.0.1:8000`，避免浏览器跨域；要直连后端则设置
`API_PROXY_TARGET`（代理）或 `NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000`（并把该来源加入后端 `CORS_ORIGINS`）。

## 数据库结构（Alembic 迁移生成）

| 表 | 关键字段 | 说明 |
|---|---|---|
| `users` | id PK、email UNIQUE 索引、password_hash、display_name、created_at | 邮箱唯一；密码只存 bcrypt 哈希 |
| `conversations` | id PK、user_id FK→users(CASCADE)、title、created_at、updated_at | 复合索引 (user_id, updated_at) |
| `messages` | id PK、conversation_id FK→conversations(CASCADE)、role、content、model_slug、created_at | 复合索引 (conversation_id, created_at) |
| `user_devices` | id PK、user_id FK→users(CASCADE)、device_name、platform、created_at、last_active_at | 第二阶段遗留的设备记录表，第三阶段起设备/会话以 `user_sessions` 为准 |
| `user_sessions` | id PK、user_id FK→users(CASCADE)、token_hash(64)、device_name、platform、user_agent、ip_address、created_at、last_active_at、expires_at、revoked_at、revoked_reason | 登录会话表；只存 refresh token 的 SHA-256，撤销即写入 revoked_at |
| `login_throttle` | key PK(email+IP)、failures、locked_until、updated_at | 登录失败计数与锁定 |
| `security_events` | id PK、user_id FK→users(SET NULL)、event、detail、ip_address、user_agent、created_at | 安全日志 |
| `alembic_version` | version_num | 迁移版本 |

所有外键均为 `ON DELETE CASCADE`：删用户连带删对话/消息/设备，删对话连带删消息。

## API

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| GET | `/health` | 否 | 服务存活 |
| GET | `/api/v1/health/db` | 否 | 数据库连接检测 + 表行数 |
| POST | `/api/v1/auth/register` | 否 | 注册，写入 HttpOnly Cookie（access/refresh）并返回 CSRF token |
| POST | `/api/v1/auth/login` | 否 | 登录发 Cookie；`X-Device-Name` / `X-Device-Platform` 记录设备（中文名需 URL 编码） |
| POST | `/api/v1/auth/refresh` | Cookie | 用 refresh cookie 换新令牌，同时轮换 refresh（旧值立刻失效） |
| POST | `/api/v1/auth/logout` | 是 | 退出当前设备（撤销会话 + 清 Cookie） |
| POST | `/api/v1/auth/change-password` | 是 | 改密，自动撤销其他所有会话 |
| GET | `/api/v1/auth/me` | 是 | 当前用户 |
| GET | `/api/v1/sessions` | 是 | 我的登录设备（设备名、平台、登录时间、最后活动） |
| DELETE | `/api/v1/sessions/{id}` | 是 | 远程退出指定设备（含当前设备）；他人会话返回 404 |
| POST | `/api/v1/sessions/revoke-others` | 是 | 退出其他全部设备 |
| POST | `/api/v1/sessions/revoke-all` | 是 | 全部设备退出（含当前） |
| GET | `/api/v1/sessions/events` | 是 | 本人最近安全事件 |
| GET | `/api/v1/conversations` | 是 | 我的对话列表 |
| POST | `/api/v1/conversations` | 是 | 新建对话 |
| GET | `/api/v1/conversations/{id}` | 是 | 对话详情 + 消息 |
| DELETE | `/api/v1/conversations/{id}` | 是 | 删除对话（级联删消息） |
| POST | `/api/v1/conversations/{id}/messages` | 是 | 写入一条用户消息 |

越权访问他人对话/会话统一返回 **404**（不泄露资源是否存在），未登录或会话被撤销返回 **401**。

**鉴权方式（第三阶段变更）**：不再使用 `Authorization: Bearer`，改为服务端会话 + HttpOnly Cookie。

- `yanai_access`（HttpOnly，30 分钟）与 `yanai_refresh`（HttpOnly，30 天）由服务端签发，网页脚本读不到。
- `yanai_csrf`（非 HttpOnly，供 JS 读取）配合请求头 `X-CSRF-Token` 做双提交校验；所有 `POST/PUT/PATCH/DELETE`
  在 `/api/v1/*` 下除 `login`、`register` 外都必须同时带上两者，否则 403。
- Cookie 为 `SameSite=Lax`；`ENVIRONMENT=production` 时自动加 `Secure`。
- access token 里带 `sid`，每次请求都会回查 `user_sessions`：会话被撤销或过期即 401，所以撤销是**立即生效**的。

## 测试

```bash
cd backend
source .venv/bin/activate
python -m compileall -q app tests migrations   # 编译检查
python -m pytest -q                            # 39 项（14 项第二阶段回归 + 25 项第三阶段安全测试）
```

测试使用独立库 `yanai_test`（见 `tests/conftest.py`，可用 `TEST_DATABASE_URL` 覆盖），每次会话开始会
`alembic downgrade base` → `alembic upgrade head`，确保测的是真实迁移而不是 `create_all`。

## 安全约定

- API Key 只允许放服务端；前端不持有任何模型密钥。
- 数据库密码、`SECRET_KEY` 只来自环境变量 / `.env`。
- CORS 只放行配置中的来源，不使用 `*`。
- 密码先 SHA-256 预哈希再 bcrypt（cost 12）：bcrypt 只处理 72 字节，预哈希后任意长度密码都不会被截断；
  旧格式哈希仍可登录（兼容回退），实现见 `app/security.py`。
- 登录失败不区分"邮箱不存在"和"密码错误"；同一 (邮箱, IP) 连续失败 5 次锁定 5 分钟，期间正确密码也拒绝。
- 生产环境 `SECRET_KEY` 缺失或短于 32 字符时**直接拒绝启动**（`app/config.py` 校验器）。
- 刷新令牌只存 SHA-256；每次 refresh 轮换，旧值重放 401。
- 同时最多 5 台设备在线，超出返回 409 并提示先退出其他设备。
- 改密后自动撤销其他会话；所有登录/失败/撤销/改密写入 `security_events`。
- 未认证时数据接口一律 401；用户数据按 `user_id` 过滤，不能靠前端隐藏。

## 当前边界（未实现，勿当成已完成）

- AI 模型尚未接入：发消息只做云端保存，不产生回复（接口会返回明确提示）。
- 邮箱验证码、找回密码尚未实现（无 SMTP 凭据）。
- 设备管理已完成（列表/远程退出/退出其他/全部退出/5 台上限），`user_devices` 是第二阶段遗留表，未删除但不再作为设备来源。
- 长期记忆、文件解析、联网搜索、多 AI 协作、PWA 尚未实现。
- 前端仍是单页工作台，无对话搜索、无消息编辑。

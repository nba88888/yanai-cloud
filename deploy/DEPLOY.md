# 盐AI 公网部署手册（v0.7.0 基线）

## 0. 现状结论（2026-12-29 实测）

| 方案 | 是否可行 | 原因 |
| --- | --- | --- |
| 本机（云主机）直接跑 + 内网穿透 | ❌ 不可行 | 本沙箱网络无法建立稳定隧道：cloudflared quick tunnel 连续 7 次 `provisioning failed with status 503`；serveo.net 边缘持续 `upstream connect error`；tunnelmole 仅首屏 200、随后全 503；localtunnel 无法拿到地址。且沙箱会在空闲后回收后台进程，服务无法长期存活。 |
| Render 免费 Web Service + 免费 PostgreSQL | ✅ 推荐（需一次 GitHub 授权登录） | 无需信用卡，自动 HTTPS，单容器同时跑 Next.js 与 FastAPI。 |
| Hugging Face Spaces（Docker） | ✅ 可行（需 HF 账号 + Write Token） | 免费 CPU Basic，HTTPS，磁盘临时（重启即清空），因此数据库必须外接。 |
| 自有 VPS / 家庭 Windows 电脑 + 隧道 | ✅ 可行 | 不受沙箱限制，但要自己维护常开与证书。 |

## 1. Render 部署（推荐，零费用）

1. 用 GitHub 账号登录 https://render.com （免费，不绑卡）。
2. New → Blueprint，选择仓库 `nba88888/yanai-cloud`，分支选部署分支，Render 会读取 `render.yaml`。
3. 蓝图会创建：
   - `yanai-cloud`：Docker Web Service，`plan: free`，新加坡区，健康检查 `/backend/api/v1`；
   - `yanai-db`：免费 PostgreSQL。
4. 环境变量由 `render.yaml` 注入：`SECRET_KEY` 由 Render 随机生成、`DATABASE_URL` 取自数据库、`ENVIRONMENT=production`、`COOKIE_SECURE=true`。
5. 容器启动脚本 `deploy/start.sh` 会自动执行 `alembic upgrade head`，然后分别拉起 uvicorn(127.0.0.1:8000) 与 `next start -p $PORT`，只对外暴露一个端口。
6. 首次部署后访问 `https://<service>.onrender.com`，注册即可；注册/登录 Cookie 为 HttpOnly + Secure，走 HTTPS 正常。

免费额度与限制（官方口径，会变动，以控制台为准）：
- Web Service 免费实例：512 MB 内存 / 0.1 CPU，**15 分钟无请求会休眠**，冷启动约 30–60 秒；每月 750 实例小时。
- 免费 PostgreSQL：256 MB 存储，**创建后 30 天到期删除**；到期前需导出数据或升级（升级会产生费用，需你明确同意）。
- 自动 HTTPS 证书、`onrender.com` 子域名，无需域名与备案。

## 1.1 迁移到长期免费的数据库（可选）

Render 免费库 30 天到期后，可把 `DATABASE_URL` 换成任意免费 PostgreSQL（Neon / Supabase 免费层），然后：
```bash
DATABASE_URL=postgresql+psycopg://... alembic upgrade head   # 在容器内或本地对目标库执行
```
后端代码不依赖任何 Render 专有特性。

## 2. Hugging Face Spaces 部署（备选）

```bash
# 1) 创建 Docker Space（Private 或 Public 均可）
# 2) 推送本仓库内容（含 Dockerfile，SDK=docker）
# 3) 在 Space 设置里加 Secrets：DATABASE_URL / SECRET_KEY / ENVIRONMENT=production / COOKIE_SECURE=true
```
注意：Space 免费磁盘是临时的，**必须**外接 PostgreSQL；否则每次重启账号数据全丢。

## 3. 自有服务器 / 家用电脑

```bash
git clone https://github.com/nba88888/yanai-cloud.git && cd yanai-cloud
cp deploy/env.example backend/.env.production   # 填 DATABASE_URL 与 SECRET_KEY
docker build -t yanai:v070 . && docker run -d --name yanai -p 3000:3000 --env-file backend/.env.production yanai:v070
```
前面挂 Nginx/Caddy 做 TLS；`COOKIE_SECURE=true` 时**必须**是 HTTPS，否则浏览器不会保存会话 Cookie。

## 4. 安全清单

- `SECRET_KEY` 只在平台环境变量里，仓库内 `.env*` 已被 `.gitignore` 排除；`.dockerignore` 也排除了 `backend/.env*`。
- 不写入任何厂商 API Key；模型仍显示"未配置"。
- 前端所有请求走同源 `/backend/*`，浏览器侧无跨域，CSRF 双提交 Cookie 正常工作。
- 自定义壁纸/知识库上传：8 MB 上限 + 魔数校验 + 按 user_id 目录隔离。

## 5. 本地复现（生产模式、无 TLS）

```bash
# 后端
cd backend && ENVIRONMENT=production SECRET_KEY=$(openssl rand -hex 32) COOKIE_SECURE=false \
  DATABASE_URL=postgresql+psycopg://yanai:***@127.0.0.1:5432/yanai uvicorn app.main:app --port 8000
# 前端
cd frontend && API_PROXY_TARGET=http://127.0.0.1:8000 npx next start -p 3000
```
`COOKIE_SECURE=false` 仅用于本地 http 调试；线上必须 true。

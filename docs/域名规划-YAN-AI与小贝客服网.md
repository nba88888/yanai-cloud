# YAN AI 与 小贝客服网 域名架构规划（仅代码与配置预留，未部署）

## 1. 规划域名与职责

| 域名 | 归属 | 用途 | 反代上游（本机回环，可由 Caddy 环境变量覆盖） | HTTPS |
| --- | --- | --- | --- | --- |
| `yanai.xiaobei.wang` | 盐AI | Web 前台（`/`）、API（`/api/v1/*`）、Web 同源代理（`/backend/*`）、健康检查（`/health*`） | 前台 `127.0.0.1:3001`（`YANAI_WEB_UPSTREAM`）；后端 `127.0.0.1:8000`（`YANAI_BACKEND_UPSTREAM`） | Caddy 独立证书，HTTP 自动跳 HTTPS |
| `kf.xiaobei.wang` | 小贝客服网 | 小贝前台与业务 API、WebSocket、文件上传，原样转发不改路径 | `127.0.0.1:3000`（`KF_UPSTREAM`） | Caddy 独立证书 |
| `admin.yanai.xiaobei.wang` | 盐AI后台 | 只暴露 `/api/v1/founder/*` 与最小登录刷新接口白名单，其余一律 404 | `127.0.0.1:8000` | Caddy 独立证书 |
| `admin.kf.xiaobei.wang` | 小贝后台 | 转发到小贝服务，由小贝自身 `admin_path` 秘密路径与密码/限流校验 | `127.0.0.1:3000`（`KF_UPSTREAM`） | Caddy 独立证书 |

四个域名的站点地址本身也支持用 Caddy 进程环境变量覆盖：
`YANAI_PUBLIC_DOMAIN`、`YANAI_ADMIN_DOMAIN`、`KF_PUBLIC_DOMAIN`、`KF_ADMIN_DOMAIN`。

## 2. 检查结论：仓库现状哪些需要调整

1. 后端 `CORS_ORIGINS` 已是环境变量（`Settings.cors_origins`），不需要改逻辑；但此前模板只给了 `https://xiaobei.wang` 子路径形态，本次补齐独立子域名的 `CORS_ORIGINS` 示例，并明确不要把 `*` 或小贝前台域名默认放进盐AI 跨域白名单。
2. Cookie 此前固定 `path="/"` 且未显式声明 `domain`（默认 host-only）。host-only 本来就安全，但新增 `COOKIE_DOMAIN`（默认空）、`COOKIE_PATH`（默认 `/`）后语义显式、可配置；文档与测试同时锁定“默认绝不设共享父域 `.xiaobei.wang`”，防止盐AI Cookie 被带往 `kf.xiaobei.wang`。
3. 邮件登录链接此前默认写死 `https://app.yanai.local/auth/link`，若生产漏配会把 `.local` 链接发给用户。现改为：优先 `MAGIC_LINK_BASE_URL`，其次 `PUBLIC_WEB_URL` 派生 `<PUBLIC_WEB_URL>/auth/link`，最后才是本地开发默认值；生产环境若拼出的链接不是 `https://`，直接返回 503 并在签发 token 之前拦截。
4. 移动端与 YAN FITNESS 的 API 基地址早已是构建期 `EXPO_PUBLIC_API_BASE` 注入、正式包强制公网 HTTPS 闸门（`scripts/gate_api_base.py`），无硬编码生产域名。Caddy 前台域把 `/api/v1/*` 与 `/health*` 直连后端后，原生客户端直接填 `https://yanai.xiaobei.wang` 即可同时满足“原生请求 `/api/v1/...` 与 `/health`”。
5. 前端 Next.js 已支持 `NEXT_PUBLIC_BASE_PATH` 与 `NEXT_PUBLIC_API_BASE_URL` 环境变量，独立子域部署时 `NEXT_PUBLIC_BASE_PATH` 留空即可，无需重构。
6. 小贝客服网代码不在 `yanai-cloud` 仓库中（位于独立服务器与本机 `XiaoBeiKF_pkg`），本仓库只提供反向代理模板与隔离边界说明，不改动小贝 `app.py`、`config.json` 或任何数据。仓库与模板中严禁出现小贝后台秘密路径（`w-...`）或管理凭据。

## 3. 独立性与安全边界

- 独立项目/进程/端口：盐AI 后端 `127.0.0.1:8000`、盐AI Web `127.0.0.1:3001`；小贝 `127.0.0.1:3000`。端口都只监听回环，外部只经 Caddy 443/80 进入。
- 独立数据库与密钥：盐AI `DATABASE_URL` 指向独立库 `yanai`（专用 PG 账号），`SECRET_KEY` 独立生成；小贝数据库与密钥留在小贝本地配置。Cookie 名前缀为 `yanai_` 且默认 host-only。
- CSRF 与后台权限：写操作继续强制 `X-CSRF-Token` 双提交（Bearer 设备令牌与设备迁移专用接口按既有豁免规则）。`admin.yanai.xiaobei.wang` 只是反代白名单收敛，真正权限仍由后端 `is_founder`（`role=founder`）+ 登录会话校验决定，不依赖“隐藏 URL”。
- 后台防暴露：仓库不存放任何后台秘密路径、IP 白名单真实地址或口令；`admin.*` 模板带 `X-Robots-Tag: noindex, nofollow`，并附注释形式的 Caddy IP 白名单示例供服务器本地启用。
- HTTPS：Caddy 基于四个站点块自动申请与续期各自独立证书（不与小贝根域证书互相覆盖）。正式生效前提是 DNS 已将子域 A 记录指向服务器并开放 80/443。

## 4. 以后统一接入 `xiaobei.wang` 的方式

不改动现有 `xiaobei.wang` 根域站点块。需要统一入口时：
1. 继续沿用 `deploy/caddy/yanai-path-prefix.caddy`（`https://xiaobei.wang/yanai/` 页面 + `https://xiaobei.wang/yanai/backend/api/v1/...` API，Smooth reload）。
2. 盐AI 环境改为 `CORS_ORIGINS=https://xiaobei.wang`、`PUBLIC_WEB_URL=https://xiaobei.wang/yanai`，前端构建改为 `NEXT_PUBLIC_BASE_PATH=/yanai`（或 `NEXT_PUBLIC_API_BASE_URL=https://xiaobei.wang/yanai/backend`）。
3. `kf.xiaobei.wang` 与 `yanai.xiaobei.wang` 两套站点块彼此独立，可继续并行保留，也可按需在 DNS/服务器上停用，互不影响。

## 5. 本次未执行的事项

- 未修改 DNS，未在服务器上安装/启用 Caddy 片段，未执行 `caddy reload` 或 `systemctl`，未签发真实证书。
- 未修改任何 `.env`，未生成或提交任何真实密钥；未触碰小贝服务器与 `xiaobei.wang` 现有线上服务。

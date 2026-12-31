# 盐AI · Caddy 同域子路径部署说明（/yanai/）

适用场景：小贝客服网（Caddy，gunicorn 127.0.0.1:3000）与盐AI 共用同一台 VPS、同一域名
`https://xiaobei.wang`，盐AI 挂在子路径 `/yanai/`。两套系统独立用户、独立目录、独立数据库、
独立 systemd 单元，互不影响。

> 配置文件存在 ≠ 已经上线。本文所有"上线自检"项都需在服务器上真实执行并留存结果。

## 一、端口与进程约定（均只监听 127.0.0.1）

```
小贝客服网（既有，保持不动）
  单元        xiaobei.service
  监听        127.0.0.1:3000
  目录        /opt/xiaobei

盐AI 后端
  单元        yanai-api.service（deploy/systemd/yanai-api.service）
  监听        127.0.0.1:8000
  目录        /opt/yanai/backend
  运行用户    yanai:yanai

盐AI 前端
  单元        yanai-web.service（deploy/systemd/yanai-web.service）
  监听        127.0.0.1:3001   （刻意避开小贝占用的 3000）
  目录        /opt/yanai/frontend
  运行用户    yanai:yanai
```

## 二、目录、用户与数据隔离

```
系统用户      yanai（nologin），与小贝运行用户不同
代码目录      /opt/yanai/backend、/opt/yanai/frontend
上传目录      /var/lib/yanai/knowledge、/var/lib/yanai/wallpaper
日志目录      /var/log/yanai
后端配置      /etc/yanai/yanai.env（600，root:root，不含任何填值后的密钥入库）
数据库        独立库 yanai、独立账号 yanai，只授本库权限（scripts/create-database.sql）
```

禁止：与小贝共用 systemd 单元、运行用户、Python 虚拟环境、上传目录、数据库账号。

## 三、版本要求

```
Python      3.11+（后端 requirements.txt 已锁定版本，实测 3.12）
Node.js      18.17+（推荐 20/22 LTS），npm 随 Node 安装
PostgreSQL  14+（Alembic 迁移）
Next.js     14.2.21（前端 package.json 锁定）
```

## 四、环境变量

### 后端 `/etc/yanai/yanai.env`（模板见 env/production.env.example）

```
ENVIRONMENT=production
DATABASE_URL=postgresql+psycopg://yanai:强密码@127.0.0.1:5432/yanai
SECRET_KEY=openssl rand -base64 48 生成的 ≥32 字节随机串
CORS_ORIGINS=https://xiaobei.wang
KNOWLEDGE_STORAGE_ROOT=/var/lib/yanai/knowledge
WALLPAPER_STORAGE_ROOT=/var/lib/yanai/wallpaper
BIND_HOST=127.0.0.1
BIND_PORT=8000
# 模型厂商 Key 可选；留空则对应模型显示"未连接"，不阻断启动
# OPENAI_API_KEY= / ANTHROPIC_API_KEY= / GEMINI_API_KEY= ...
```

生产强制：`ENVIRONMENT=production` 下 SECRET_KEY 为空、默认值或短于 32 字节，后端直接拒绝启动。

### 前端构建期变量（不是后端 env）

```
NEXT_PUBLIC_BASE_PATH=/yanai
```

该变量在 `next build` 阶段内联进前端产物；`next start` 运行期无需再读。未设置时前端按根路径部署。

## 五、初始化与迁移顺序

```bash
# 0. 拉代码（只拉本分支）
git clone -b product/mobile-foundation https://github.com/nba88888/yanai-cloud.git
cd yanai-cloud

# 1. 建独立数据库与账号（密码自行设定，不要提交入库）
sudo -u postgres psql -v app_password="'你的强密码'" -f deploy/scripts/create-database.sql

# 2. 后端初始化：预检 → 用户/目录 → 后端依赖 → Alembic 迁移（失败即中止，不启动服务）
sudo cp deploy/env/production.env.example /etc/yanai/yanai.env
sudo vi /etc/yanai/yanai.env && sudo chmod 600 /etc/yanai/yanai.env
sudo bash deploy/scripts/bootstrap.sh

# 3. 前端初始化：装依赖 → 带 basePath 生产构建
sudo NEXT_PUBLIC_BASE_PATH=/yanai bash deploy/scripts/bootstrap-web.sh

# 4. 启动两个服务（脚本本身不自动启动）
sudo systemctl daemon-reload
sudo systemctl enable --now yanai-api yanai-web
```

迁移由 `alembic upgrade head` 完成；后端单元 `After=network-online.target postgresql.service`。
回滚迁移不在本脚本范围；生产删除/覆盖式迁移必须先备份并单独批准。

## 六、Caddy 反向代理接入

片段文件：`deploy/caddy/yanai-path-prefix.caddy`。

1. 先备份现有 Caddy 配置（在改动前）：
   ```bash
   sudo cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.bak.$(date +%Y%m%d_%H%M%S)
   ```
2. 把片段内容粘贴到对外站点块内（`xiaobei.wang { ... }`）；不要新建独立站点块，
   不覆盖小贝已有的反代、安全头、压缩配置。
3. 路由认领关系：
   ```
   /yanai/backend/*   → 127.0.0.1:8000，剥离 /yanai/backend 前缀，后端收到 /api/v1/...
   /yanai/health/*   → 127.0.0.1:8000（后端 /health）
   /yanai/*          → 127.0.0.1:3001（Next，保留完整 /yanai/ 路径）
   /yanai            → 301 /yanai/
   ```
4. 验证再平滑重载（不断开小贝现有连接）：
   ```bash
   sudo caddy validate --config /etc/caddy/Caddyfile
   sudo systemctl reload caddy
   ```

小贝原有 `/`、`/api/visitor/*`、`/uploads/*`、`/emojis/*` 等路由不受影响；盐AI 只认领
`/yanai` 与 `/yanai/backend` 前缀，不会误代理到小贝。

## 七、公网验收（脚本）

```bash
# 后端健康、前端首页、静态资源、匿名鉴权 401、SSE 入口可达
bash deploy/scripts/healthcheck-prefix.sh https://xiaobei.wang /yanai
```

人工复核项（部署后真实执行并留证）：
```
登录/注册      账号密码登录、会话保持、刷新页面后会话与上次对话恢复
API            /yanai/backend/api/v1/... 正常返回，不落到小贝服务
文件上传       知识库/壁纸上传成功，按 user_id 目录隔离
文件下载       已上传文件可正常下载
深层路由       带 ?c=<id> 直达对话，刷新不 404
SSE 流式       对话逐块输出，不攒到最后一次性吐出
HTTPS          全站 HTTPS，Cookie 为 Secure + HttpOnly
```

## 八、回滚（只影响盐AI，不动小贝）

```bash
# 停盐AI 两个单元
sudo systemctl disable --now yanai-api yanai-web
sudo rm -f /etc/systemd/system/yanai-api.service /etc/systemd/system/yanai-web.service
sudo systemctl daemon-reload

# 还原 Caddy 配置（用改动前备份），validate 后 reload
sudo cp /etc/caddy/Caddyfile.bak.<时间戳> /etc/caddy/Caddyfile
sudo caddy validate --config /etc/caddy/Caddyfile && sudo systemctl reload caddy
```

数据与上传目录保留便于排查；小贝的单元、端口、目录、证书、业务代码全程不动。

## 九、边界与未做声明

```
未部署到任何服务器；未申请/购买域名、证书、服务器；未产生付费模型调用
未修改 main；未合并、未发布
仓库内不含填值后的数据库密码、SECRET_KEY、厂商 Key
本台为 Caddy 环境，nginx/ 下旧配置仅作隔离参考，线上以本 Caddy 片段为准
```

## 十、已知差异与待确认

```
Cookie 域：本方案同域路径，Cookie 名 yanai_access / yanai_refresh / yanai_csrf，
           与小贝 Cookie 不同名；未设置宽域 Domain，不会串到小贝。
旧隔离文档原设计为独立子域名；若后续改回独立子域名，前端 basePath 与 Caddy 片段需相应调整。
模型真实对话所需厂商 Key 由用户提供；缺失时模型显示"未连接"，不替代为付费模型。
```

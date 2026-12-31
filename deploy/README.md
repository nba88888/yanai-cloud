# 盐AI 后端正式部署准备（方案 2）

本目录只包含部署所需的**配置与脚本**，不含任何密钥、证书或真实域名，也没有被执行过部署。
所有文件都在 `product/mobile-foundation` 分支，未改动 `main`。

> 配置文件存在 ≠ 服务器已经上线。本文所有"上线自检"项目都需要你在自己的服务器上真实执行。

## 一、目录结构

```
deploy/
├── README.md                        本文件：前置条件、步骤、验收、回滚
├── env/production.env.example       生产变量模板（数据库/密钥/上传目录/CORS）
├── systemd/yanai-api.service        后端服务单元（uvicorn，只监听 127.0.0.1:8000）
├── systemd/yanai-backup.service     备份任务单元
├── systemd/yanai-backup.timer       每日 03:30 备份
├── nginx/yanai-api.conf             反向代理 + HTTPS + SSE 不缓冲
├── nginx/ISOLATION-xiaobei.md       与小贝客服网共用服务器的隔离要求
└── scripts/
    ├── create-database.sql          建独立库 yanai 与独立账号 yanai（只授本库）
    ├── bootstrap.sh                 一次性初始化：预检→用户目录→依赖→代码→venv→迁移→systemd
    ├── backup.sh                    备份：pg_dump + 上传文件打包，保留 14 天
    ├── restore.sh                   恢复：先停服务→再备份当前→恢复→迁移→启动→自检
    └── healthcheck.sh               公网自检：/health、证书、匿名鉴权、SSE 入口
```

## 二、上线前置条件（还缺什么）

```
1  一台有公网 IP 的 Linux 服务器（Ubuntu 22.04 / 24.04）
2  一个正式域名（A 记录指向该服务器公网 IP），例如 ai.你的域名
3  HTTPS 证书：Let's Encrypt 免费签发，或你已有的商业证书
4  ICP 备案：域名解析到中国大陆服务器必须先备案，否则 80/443 会被拦
5  PostgreSQL 14+（本机即可）：库 yanai、账号 yanai，用 scripts/create-database.sql 创建
6  SECRET_KEY：≥32 字节随机串（openssl rand -base64 48），只在服务器上保存
7  仓库变量 YANAI_API_BASE = https://你的域名（供 iOS/Android 正式包内置地址）
```

第 1–4 项我无法代办：不买服务器、不买域名、不备案、不签证书，也不擅自部署。

## 三、部署步骤

```bash
# 0. 拉代码（只拉这个分支）
git clone -b product/mobile-foundation https://github.com/nba88888/yanai-cloud.git
cd yanai-cloud

# 1. 建独立数据库与账号（密码自己定，不要提交到仓库）
sudo -u postgres psql -v app_password="'你的强密码'" -f deploy/scripts/create-database.sql

# 2. 生成环境变量文件
sudo mkdir -p /etc/yanai
sudo cp deploy/env/production.env.example /etc/yanai/yanai.env
sudo vi /etc/yanai/yanai.env          # 填 DATABASE_URL / SECRET_KEY / CORS_ORIGINS
sudo chmod 600 /etc/yanai/yanai.env

# 3. 初始化（会先做预检：root、密钥强度、必需命令含 rsync、数据库连通性）
sudo bash deploy/scripts/bootstrap.sh

# 4. 启动服务
sudo systemctl enable --now yanai-api
sudo systemctl status yanai-api
curl -s http://127.0.0.1:8000/health

# 5. Nginx + 证书
sudo cp deploy/nginx/yanai-api.conf /etc/nginx/sites-available/yanai-api.conf
#    改 server_name 与证书路径，然后：
sudo ln -sf /etc/nginx/sites-available/yanai-api.conf /etc/nginx/sites-enabled/yanai-api.conf
sudo nginx -t && sudo systemctl reload nginx

# 6. 备份定时任务
sudo cp deploy/systemd/yanai-backup.* /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now yanai-backup.timer

# 7. 公网自检
bash deploy/scripts/healthcheck.sh https://你的域名
```

## 四、逐项核对（对应要求）

```
独立数据库与账号   scripts/create-database.sql：库 yanai + 账号 yanai，REVOKE PUBLIC，
                   只 GRANT 本库；不复用小贝或任何其他业务的库/账号
SECRET_KEY 强制    backend/app/config.py:35-37 —— production 缺 SECRET_KEY 或长度 < 32 直接抛错；
                   bootstrap.sh 预检也会拒掉空值、模板占位值和过短密钥
上传与日志持久化   /var/lib/yanai/{knowledge,wallpaper}、/var/log/yanai，
                   systemd 单元 ProtectSystem=strict + ReadWritePaths 只放开这两个目录
HTTPS 与证书       nginx/yanai-api.conf：80→443 跳转、TLS1.2/1.3、HSTS；证书路径需改成本机实际路径
DNS 与反向代理     server_name 必须是你的真实域名；upstream 只指 127.0.0.1:8000
SSE 不被缓冲       location /api/v1/chat/stream：proxy_buffering off、proxy_cache off、
                   proxy_read_timeout 300s、chunked_transfer_encoding on
迁移与启动顺序     bootstrap.sh 先 alembic upgrade head（失败即中止），再装 systemd；
                   服务单元 After=network-online.target postgresql.service
崩溃自动重启       Restart=always、RestartSec=3、KillSignal=SIGINT、TimeoutStopSec=20
健康检查           /health 由 Nginx 单独透传；healthcheck.sh 校验 200 + ok:true + 证书 + 匿名 401
备份与恢复         backup.sh（pg_dump 自定义格式 + 上传目录 tar，保留 14 天）；
                   restore.sh（停服务→先备份当前→恢复→迁移→启动→/health 自检）
生产安全配置       运行用户 yanai（nologin）、NoNewPrivileges、PrivateTmp、ProtectHome、
                   ProtectSystem=strict、LimitNOFILE=65535；env 文件 600 root:root
```

## 五、部署完成后必须做的事

```
1  仓库 Variables 里设置 YANAI_API_BASE = https://你的域名
2  重跑 mobile-build（正式模式），得到内置正式地址的 IPA / APK
3  用全能签签名安装 IPA：打开即"正在连接盐AI 服务器"→ 登录页，不再出现填网址的框
4  真机验收：注册、登录、流式聊天、断网后重试、上传文件
```

## 六、回滚（不影响小贝客服网）

```
sudo systemctl disable --now yanai-api
sudo rm -f /etc/systemd/system/yanai-api.service && sudo systemctl daemon-reload
sudo rm -f /etc/nginx/sites-enabled/yanai-api.conf && sudo nginx -t && sudo systemctl reload nginx
# 数据与上传目录保留便于排查；小贝客服网的 unit/端口/库/证书全程不动
```

## 七、明确没有做的事

```
未部署到任何服务器           未申请/购买域名、证书、服务器
未修改 main                  未合并、未发布
未内置任何示例域名           未生成"内置正式地址"的正式安装包（等你的域名）
未改动小贝客服网配置         只写了隔离要求文档
```

## 第十四阶段新增：邮件登录与免费额度

生产环境必须补齐的环境变量（模板已写入 `deploy/env/production.env.example`）：

```
SMTP_HOST / SMTP_PORT / SMTP_USERNAME / SMTP_PASSWORD / SMTP_FROM / SMTP_STARTTLS
MAGIC_LINK_BASE_URL    邮件里登录链接的落地地址，必须是你自己的正式 HTTPS 域名
EMAIL_CODE_TTL_SECONDS 验证码有效期，默认 600
EMAIL_SEND_MAX_PER_WINDOW 同一邮箱 15 分钟内最多发送封数，默认 5
```

不配置 SMTP 时生产环境会直接拒绝发信（HTTP 503），不会出现"显示已发送但用户收不到"的假成功。

免费额度默认值（`backend/app/quota.py` 的 `FREE_TIER`，直接改代码即可调整）：

```
每日 Token 120,000 / 每日调用 300 次
存储 500MB / 文件 200 个 / 记忆 2000 条
```

额度用尽只返回中文提示并在次日 0 点自动恢复，不自动购买、不切换到付费模型。

数据库迁移新增一张表结构变更（`b3f7c2d81e4a`）：users 允许无邮箱无密码 + is_guest，
新增 email_login_codes、email_magic_links。bootstrap.sh 里的 `alembic upgrade head` 会自动带上。

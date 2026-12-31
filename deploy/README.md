# 盐AI 后端正式部署准备（方案 2）

本目录只包含部署所需的**配置与脚本**，不含任何密钥、证书或真实域名，也没有被执行过部署。
所有文件都在 `product/mobile-foundation` 分支，未改动 `main`。

## 一、目录结构

```
deploy/
├── README.md                     本文件：上线清单与还缺什么
├── env/production.env.example    生产环境变量模板（复制成 /etc/yanai/yanai.env 后填值）
├── systemd/yanai-api.service     后端服务单元（uvicorn，仅监听 127.0.0.1:8000）
├── nginx/yanai-api.conf          Nginx 反向代理 + HTTPS + SSE 配置
├── nginx/ISOLATION-xiaobei.md    与小贝客服网共用服务器时的隔离要求
└── scripts/
    ├── bootstrap.sh              一次性初始化：用户、目录、venv、依赖、数据库迁移
    └── healthcheck.sh            上线后健康检查（/health + 鉴权接口）
```

## 二、部署前置条件（还缺什么才能正式上线）

```
1  一台有公网 IP 的 Linux 服务器（Ubuntu 22.04/24.04），你自己持有或已有
2  一个正式域名，例如 ai.example.com，A 记录指向该服务器公网 IP
3  HTTPS 证书（Let's Encrypt 免费签发，或你已有的商业证书）
4  ICP 备案：域名解析到中国大陆服务器的，必须先完成备案，否则 80/443 会被拦
5  数据库：服务器本机 PostgreSQL 14+，库名/账号/密码由你定
6  仓库变量 YANAI_API_BASE：在 GitHub 仓库 Settings → Variables 里设为 https://你的域名
   —— iOS/Android 正式包构建时读取它，内置进安装包
7  密钥：SECRET_KEY（≥32 字节随机串），由你在服务器上生成，不要提交到仓库
```

上述 1–4 我无法代办：不能替你买服务器、买域名、做备案、签证书，也不会擅自部署。

## 三、部署步骤（你在自己服务器上执行）

```bash
# 0. 拉代码（只拉这个分支）
git clone -b product/mobile-foundation https://github.com/nba88888/yanai-cloud.git
cd yanai-cloud

# 1. 生成环境变量文件（先改里面的数据库密码、SECRET_KEY、域名）
sudo mkdir -p /etc/yanai
sudo cp deploy/env/production.env.example /etc/yanai/yanai.env
sudo vi /etc/yanai/yanai.env
sudo chmod 600 /etc/yanai/yanai.env

# 2. 初始化：系统依赖、运行用户、venv、依赖安装
sudo bash deploy/scripts/bootstrap.sh

# 3. 数据库迁移（脚本会执行，也可单独重跑）
sudo -u yanai env $(grep -v '^#' /etc/yanai/yanai.env | xargs) \
  /opt/yanai/backend/.venv/bin/alembic -c /opt/yanai/backend/alembic.ini upgrade head

# 4. 启动服务
sudo systemctl daemon-reload
sudo systemctl enable --now yanai-api
sudo systemctl status yanai-api

# 5. Nginx + 证书
sudo cp deploy/nginx/yanai-api.conf /etc/nginx/sites-available/yanai-api.conf
#    把 server_name 改成你的域名，把证书路径改成实际路径
sudo ln -sf /etc/nginx/sites-available/yanai-api.conf /etc/nginx/sites-enabled/yanai-api.conf
sudo nginx -t && sudo systemctl reload nginx

# 6. 上线自检
bash deploy/scripts/healthcheck.sh https://你的域名
```

## 四、部署完成后必须做的事

```
1  在 GitHub 仓库 Variables 里设置 YANAI_API_BASE = https://你的域名
2  重跑 mobile-build 工作流，得到内置正式地址的 IPA / APK
3  用全能签签名安装 IPA，确认打开后直接进登录页（不再出现服务器配置页）
4  真机验收：注册、登录、流式聊天、历史、断网重试
```

## 五、Nginx 关键点（已写进配置，供核对）

```
SSE 流式：proxy_buffering off、proxy_cache off、proxy_read_timeout 300s、HTTP/1.1
上传体积：client_max_body_size 50m（知识库/视频上传）
安全头：  X-Content-Type-Options、X-Frame-Options、Referrer-Policy、HSTS
真实域名：只接受你自己的域名，不写任何示例/虚构域名到 App 代码里
```

## 六、明确没有做的事

```
未部署到任何服务器           未申请或购买域名、证书
未修改 main                  未合并、未发布
未生成"内置正式地址"的安装包  —— 等你的域名与服务器就位
未改动小贝客服网任何配置      —— 只写了隔离要求文档
```

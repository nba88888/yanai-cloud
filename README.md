# 盐AI YAN AI — 云端平台起步工程

这是盐AI云端版的第一阶段工程骨架。当前交付包含前端工作台、FastAPI 后端、PostgreSQL 配置、基础健康检查和开发说明。

## 技术栈
- Web：Next.js + TypeScript
- API：Python FastAPI
- 数据库：PostgreSQL（Docker Compose）
- 推理：通过服务端模型适配层接入云端 API；不在用户电脑运行本地大模型

## 启动前提
安装 Node.js 20+、Python 3.11+、Docker Desktop。

## 启动数据库
```bash
docker compose up -d db
```

## 启动后端
```bash
cd backend
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload --port 8000
```
访问 http://localhost:8000/health

## 启动前端
```bash
cd frontend
npm install
copy .env.local.example .env.local
npm run dev
```
访问 http://localhost:3000

## 当前范围与边界
- 这是可继续开发的工程起点，不是已部署的线上服务。
- 当前健康检查可运行；聊天 UI 是基础界面，尚未接入真实模型。
- 注册登录、邮件验证码、真实多模型调用、长期记忆、设备会话管理将在后续阶段实现。
- 不要把 API Key 放入前端环境变量或浏览器代码。
- 任何收费模型调用必须先经过用户明确确认；未实现成本确认前不得启用收费模型。

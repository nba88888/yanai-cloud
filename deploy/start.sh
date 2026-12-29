#!/bin/bash
# 容器入口：迁移数据库 -> 起 FastAPI -> 起 Next.js（前台）
set -e

# Render/Neon 给的连接串是 postgres:// 或 postgresql://，SQLAlchemy 需要 psycopg 方言
if [ -n "$DATABASE_URL" ]; then
  case "$DATABASE_URL" in
    postgres://*) DATABASE_URL="postgresql+psycopg://${DATABASE_URL#postgres://}" ;;
    postgresql://*) DATABASE_URL="postgresql+psycopg://${DATABASE_URL#postgresql://}" ;;
  esac
  export DATABASE_URL
fi

cd /app/backend
echo "[yanai] running migrations..."
alembic upgrade head

echo "[yanai] starting api on 127.0.0.1:8000"
uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 2 > /tmp/uvicorn.log 2>&1 &
API_PID=$!

# 等后端就绪，避免首屏请求打到未启动的 API
for i in $(seq 1 40); do
  if curl -fsS http://127.0.0.1:8000/api/v1 > /dev/null 2>&1; then echo "[yanai] api ready"; break; fi
  sleep 1
done

cd /app/frontend
echo "[yanai] starting web on 0.0.0.0:${PORT}"
npx next start -p "${PORT}" -H 0.0.0.0 > /tmp/next.log 2>&1 &
WEB_PID=$!

term() { kill -TERM "$API_PID" "$WEB_PID" 2>/dev/null || true; }
trap term TERM INT
wait "$WEB_PID"

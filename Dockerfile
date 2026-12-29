# 盐AI 单容器镜像：Next.js 14（前端） + FastAPI（后端） + PostgreSQL 外部库
# 一个容器只暴露一个端口，前端同源 /backend/* 反向代理到 uvicorn，手机浏览器无需处理跨域。

FROM node:20-bookworm-slim AS frontend-build
WORKDIR /build/frontend
ENV NEXT_TELEMETRY_DISABLED=1
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci || npm install
COPY frontend/ ./
# 同源代理前缀，编译期固定为 /backend
ENV NEXT_PUBLIC_API_BASE_URL=/backend
RUN npx next build

FROM node:20-bookworm-slim AS runtime
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NEXT_TELEMETRY_DISABLED=1
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 python3-venv python3-pip curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
# 后端
COPY backend/requirements.txt backend/requirements.txt
RUN python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir -U pip \
 && /opt/venv/bin/pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
# 前端（生产产物 + 运行期依赖）
COPY --from=frontend-build /build/frontend/.next frontend/.next
COPY --from=frontend-build /build/frontend/package.json frontend/package.json
COPY --from=frontend-build /build/frontend/package-lock.json* frontend/
COPY --from=frontend-build /build/frontend/public frontend/public
COPY --from=frontend-build /build/frontend/node_modules frontend/node_modules
COPY deploy/start.sh /app/start.sh
RUN chmod +x /app/start.sh && mkdir -p /app/backend/storage

ENV PORT=3000 \
    ENVIRONMENT=production \
    API_PROXY_TARGET=http://127.0.0.1:8000 \
    PATH="/opt/venv/bin:$PATH"
EXPOSE 3000
CMD ["/app/start.sh"]

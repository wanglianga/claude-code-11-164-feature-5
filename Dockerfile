# 星桥门店排班与换班办理 —— 一键镜像
# 多阶段：Node 构建 React+TS 前端 → Python 运行 FastAPI 并同源托管静态产物 + SQLite。

# ---------- 阶段 1：构建前端 ----------
FROM node:22-alpine AS web-build
WORKDIR /web
# 先拷依赖清单以利用层缓存；.npmrc 指定 npmmirror 源
COPY frontend/package.json frontend/package-lock.json* ./
COPY frontend/.npmrc ./.npmrc
RUN npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------- 阶段 2：FastAPI 运行时 ----------
FROM python:3.12-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
    SCHED_DATA_DIR=/data
WORKDIR /app

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY scripts ./scripts
# 前端构建产物放到 FastAPI 默认查找的 /app/frontend/dist
COPY --from=web-build /web/dist ./frontend/dist

RUN mkdir -p /data
VOLUME ["/data"]

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=8s --retries=5 --start-period=12s \
  CMD python -c "import urllib.request,sys; r=urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=5); sys.exit(0 if r.status==200 else 1)"

# 单进程同时提供 /api 与前端静态页面；SQLite 文件位于 /data/app.db（卷持久化）
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

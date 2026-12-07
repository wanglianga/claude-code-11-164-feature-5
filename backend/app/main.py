"""FastAPI 应用入口。

开发：uvicorn app.main:app --reload --port 8000（前端 Vite 5173 代理 /api）。
容器：先构建前端到 /app/frontend/dist，本应用在同源 / 托管静态文件，/api 为业务接口。
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .db import connect, init_schema
from .seed import seed_all
from .routers import auth, clock, catalog, schedule, swaps, site, audit, demo, availability

APP_DIR = Path(__file__).resolve().parent
FRONTEND_DIST = Path(os.environ.get("FRONTEND_DIST", str(APP_DIR.parent.parent / "frontend" / "dist")))


def create_app() -> FastAPI:
    app = FastAPI(
        title="星桥门店排班与换班办理 API",
        version="1.0.0",
        description=(
            "门店员工排班、个人承诺、代班/双向换班征询、主管复核与现场接班的演示后端。"
            "所有时间以服务端整数分钟保存（锚点 2026-12-07 周一 00:00），区间左闭右开。"
            "规则为题目虚构规则，不代表真实劳动法规。"
        ),
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.on_event("startup")
    def _startup_seed() -> None:
        conn = connect()
        try:
            init_schema(conn)
            empty = conn.execute("SELECT COUNT(*) AS c FROM employees").fetchone()["c"] == 0
            if empty:
                seed_all(conn)
                conn.commit()
        finally:
            conn.close()

    @app.get("/api/health", tags=["meta"])
    def health():
        conn = connect()
        try:
            n = conn.execute("SELECT COUNT(*) AS c FROM employees").fetchone()["c"]
            from . import services
            return {"ok": True, "employees": n, "clock_min": services.get_now(conn)}
        finally:
            conn.close()

    app.include_router(auth.router)
    app.include_router(clock.router)
    app.include_router(catalog.router)
    app.include_router(catalog.skill_router)
    app.include_router(schedule.router)
    app.include_router(schedule.commit_router)
    app.include_router(swaps.router)
    app.include_router(site.router)
    app.include_router(audit.router)
    app.include_router(audit.dash_router)
    app.include_router(demo.router)
    app.include_router(availability.router)

    # 生产/容器形态：托管 React 构建产物（SPA 回退到 index.html）
    if FRONTEND_DIST.exists():
        assets = FRONTEND_DIST / "assets"
        if assets.exists():
            app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str):
            if full_path.startswith("/api/"):
                return {"detail": "Not Found"}
            target = FRONTEND_DIST / full_path
            if full_path and target.is_file():
                return FileResponse(str(target))
            return FileResponse(str(FRONTEND_DIST / "index.html"))

    return app


app = create_app()

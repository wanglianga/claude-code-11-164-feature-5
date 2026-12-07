"""演示数据管理：重置与一键剧本（供前端演示面板与验证脚本使用）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from .. import services
from .. import availability
from ..db import connect
from ..deps import require_roles

router = APIRouter(prefix="/api/demo", tags=["demo"])


@router.post("/reset")
def reset(emp=Depends(require_roles("scheduler", "supervisor"))):
    conn = connect()
    try:
        services.reseed(conn)
        return {"ok": True, "clock": services.clock_state(conn)}
    finally:
        conn.close()


@router.post("/showcase")
def showcase(emp=Depends(require_roles("scheduler", "supervisor"))):
    conn = connect()
    try:
        return services.run_showcase(conn)
    finally:
        conn.close()


@router.post("/availability-showcase")
def availability_showcase(emp=Depends(require_roles("scheduler", "supervisor"))):
    conn = connect()
    try:
        return availability.run_availability_showcase(conn)
    finally:
        conn.close()

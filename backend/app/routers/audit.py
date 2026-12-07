"""审计追溯与仪表盘。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from .. import services
from ..deps import current_employee, get_conn

router = APIRouter(prefix="/api/audit", tags=["audit"])
dash_router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("")
def audit(request_id: str | None = None, shift_id: str | None = None,
          limit: int = Query(100, ge=1, le=500),
          conn=Depends(get_conn), emp=Depends(current_employee)):
    return {"events": services.audit_list(conn, request_id, shift_id, limit)}


@dash_router.get("")
def dashboard(conn=Depends(get_conn), emp=Depends(current_employee)):
    return services.dashboard(conn)

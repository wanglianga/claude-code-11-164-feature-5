"""换班征询：创建、同意/撤回、主管批准/拒绝、关闭、列表与详情。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from .. import services
from ..deps import current_employee, get_conn, require_roles
from ..schemas import ConsentIn, ReasonIn, SwapCreateIn

router = APIRouter(prefix="/api/swaps", tags=["swaps"])


@router.get("")
def list_swaps(conn=Depends(get_conn), emp=Depends(current_employee)):
    return {"requests": services.list_requests(conn)}


@router.get("/{request_id}")
def get_swap(request_id: str, conn=Depends(get_conn), emp=Depends(current_employee)):
    req = conn.execute("SELECT * FROM swap_requests WHERE id=?", (request_id,)).fetchone()
    if not req:
        raise services.error(404, "REQUEST_NOT_FOUND", "换班申请不存在")
    return services.request_detail(conn, req)


@router.post("", status_code=201)
def create_swap(body: SwapCreateIn, conn=Depends(get_conn), emp=Depends(current_employee)):
    return services.create_swap(conn, emp, body.model_dump())


@router.post("/{request_id}/consent")
def consent(request_id: str, body: ConsentIn, conn=Depends(get_conn),
            emp=Depends(current_employee)):
    return services.consent_swap(conn, emp, request_id, body.decision, body.note)


@router.post("/{request_id}/approve")
def approve(request_id: str, body: ReasonIn, conn=Depends(get_conn),
           emp=Depends(require_roles("supervisor"))):
    return services.approve_swap(conn, emp, request_id, body.note or body.reason)


@router.post("/{request_id}/reject")
def reject(request_id: str, body: ReasonIn, conn=Depends(get_conn),
           emp=Depends(require_roles("supervisor"))):
    return services.reject_swap(conn, emp, request_id, body.reason or body.note)


@router.post("/{request_id}/cancel")
def cancel(request_id: str, body: ReasonIn, conn=Depends(get_conn),
          emp=Depends(current_employee)):
    return services.cancel_swap(conn, emp, request_id, body.reason or body.note)

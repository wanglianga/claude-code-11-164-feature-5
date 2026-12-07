"""排班编辑、周表查询、员工承诺、发布与班次追溯。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from .. import services
from ..deps import current_employee, get_conn, require_roles
from ..schemas import ConfirmIn, PublishIn, ShiftCreateIn, ShiftUpdateIn

router = APIRouter(prefix="/api/schedule", tags=["schedule"])
commit_router = APIRouter(prefix="/api/commitments", tags=["commitments"])


@router.get("/week")
def week(week: int = Query(0, ge=0, le=20), conn=Depends(get_conn), emp=Depends(current_employee)):
    return services.week_payload(conn, week)


@router.post("/shifts", status_code=201)
def create_shift(body: ShiftCreateIn, conn=Depends(get_conn),
                 emp=Depends(require_roles("scheduler"))):
    result = services.create_shift(conn, emp, body.model_dump())
    conn.commit()
    return result


@router.patch("/shifts/{shift_id}")
def update_shift(shift_id: str, body: ShiftUpdateIn, conn=Depends(get_conn),
                 emp=Depends(require_roles("scheduler"))):
    result = services.update_shift(conn, emp, shift_id, body.model_dump(exclude_unset=True))
    conn.commit()
    return result


@router.delete("/shifts/{shift_id}")
def delete_shift(shift_id: str, conn=Depends(get_conn),
                 emp=Depends(require_roles("scheduler"))):
    result = services.delete_shift(conn, emp, shift_id)
    conn.commit()
    return result


@router.post("/publish")
def publish(body: PublishIn, conn=Depends(get_conn), emp=Depends(require_roles("scheduler"))):
    ids = body.shift_ids
    if not ids and body.week_index is not None:
        # 按周发布：取该周所有 draft 且当前承担人已承诺的班次
        from ..timeutil import WEEK_MIN
        ws = body.week_index * WEEK_MIN
        we = ws + WEEK_MIN
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM shifts WHERE status='draft' AND start_min < ? AND end_min > ?", (we, ws))]
    if not ids:
        raise services.error(422, "NO_SHIFTS", "请选择要发布的班次")
    result = services.publish_shifts(conn, emp, ids)
    conn.commit()
    return result


@router.get("/shifts/{shift_id}/trace")
def shift_trace(shift_id: str, conn=Depends(get_conn), emp=Depends(current_employee)):
    return services.shift_trace(conn, shift_id)


@commit_router.get("/me")
def my_commitments(conn=Depends(get_conn), emp=Depends(current_employee)):
    from ..serializers import load_maps
    maps = load_maps(conn)
    rows = conn.execute(
        "SELECT * FROM shifts WHERE assignee_id=? ORDER BY start_min", (emp["id"],)).fetchall()
    items = [services.shift_with_refs(conn, r, maps) for r in rows]
    return {"employee": {"id": emp["id"], "name": emp["name"], "role": emp["role"]}, "shifts": items}


@commit_router.post("/{shift_id}/confirm")
def confirm(shift_id: str, body: ConfirmIn, conn=Depends(get_conn), emp=Depends(current_employee)):
    result = services.confirm_commitment(conn, emp, shift_id, body.note)
    conn.commit()
    return result

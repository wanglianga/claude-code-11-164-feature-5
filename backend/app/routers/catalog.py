"""基础目录：门店/岗位/员工/技能。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from .. import services
from ..deps import current_employee, get_conn, require_roles
from ..schemas import SkillIn, SkillUpdateIn
from ..db import new_id
from ..serializers import skill_dict

router = APIRouter(prefix="/api/catalog", tags=["catalog"])
skill_router = APIRouter(prefix="/api/skills", tags=["skills"])


@router.get("")
def catalog(conn=Depends(get_conn), emp=Depends(current_employee)):
    return services.catalog_payload(conn)


@skill_router.post("")
def create_skill(body: SkillIn, conn=Depends(get_conn), emp=Depends(require_roles("scheduler"))):
    if not conn.execute("SELECT 1 FROM employees WHERE id=?", (body.employee_id,)).fetchone():
        raise services.error(404, "EMPLOYEE_NOT_FOUND", "员工不存在")
    if not conn.execute("SELECT 1 FROM posts WHERE id=?", (body.post_id,)).fetchone():
        raise services.error(404, "POST_NOT_FOUND", "岗位不存在")
    sid = new_id("sk-")
    now = services.get_now(conn)
    conn.execute(
        "INSERT INTO skills(id,employee_id,post_id,valid_from_min,valid_to_min,note,created_clock_min) "
        "VALUES(?,?,?,?,?,?,?)",
        (sid, body.employee_id, body.post_id, body.valid_from_min, body.valid_to_min, body.note, now),
    )
    row = conn.execute("SELECT * FROM skills WHERE id=?", (sid,)).fetchone()
    services.add_event(conn, type_="catalog.skill_added", actor=emp,
                       message=f"{emp['name']} 登记技能有效期：{body.employee_id} / {body.post_id}",
                       payload={"skill_id": sid})
    conn.commit()
    return skill_dict(row)


@skill_router.patch("/{skill_id}")
def update_skill(skill_id: str, body: SkillUpdateIn, conn=Depends(get_conn),
                 emp=Depends(require_roles("scheduler"))):
    row = conn.execute("SELECT * FROM skills WHERE id=?", (skill_id,)).fetchone()
    if not row:
        raise services.error(404, "SKILL_NOT_FOUND", "技能记录不存在")
    fields = body.model_dump(exclude_unset=True)
    if not fields:
        raise services.error(422, "NO_CHANGE", "没有可更新字段")
    sets = ", ".join(f"{k}=?" for k in fields)
    conn.execute(f"UPDATE skills SET {sets} WHERE id=?", (*fields.values(), skill_id))
    services.add_event(conn, type_="catalog.skill_updated", actor=emp,
                       message=f"{emp['name']} 更新技能有效期 {skill_id}：{fields}",
                       payload={"fields": fields})
    conn.commit()
    return skill_dict(conn.execute("SELECT * FROM skills WHERE id=?", (skill_id,)).fetchone())


@skill_router.delete("/{skill_id}")
def delete_skill(skill_id: str, conn=Depends(get_conn), emp=Depends(require_roles("scheduler"))):
    conn.execute("DELETE FROM skills WHERE id=?", (skill_id,))
    services.add_event(conn, type_="catalog.skill_deleted", actor=emp,
                       message=f"{emp['name']} 删除技能记录 {skill_id}")
    conn.commit()
    return {"ok": True}

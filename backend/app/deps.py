"""FastAPI 依赖：请求级 SQLite 连接与登录身份/角色校验。"""
from __future__ import annotations

from typing import Callable

from fastapi import Depends, Header, HTTPException, Request

from .db import db


def get_conn():
    with db() as conn:
        yield conn


def _bearer_token(authorization: str | None) -> str:
    if not authorization:
        return ""
    parts = authorization.split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return authorization.strip()


def current_employee(
    authorization: str | None = Header(default=None),
    conn=Depends(get_conn),
) -> dict:
    token = _bearer_token(authorization)
    if not token:
        raise HTTPException(status_code=401, detail={"code": "UNAUTHENTICATED", "message": "未登录"})
    row = conn.execute(
        "SELECT e.* FROM sessions s JOIN employees e ON e.id = s.employee_id "
        "WHERE s.token = ? AND e.active = 1",
        (token,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=401, detail={"code": "BAD_TOKEN", "message": "登录已失效，请重新登录"})
    return dict(row)


def require_roles(*roles: str) -> Callable:
    def dep(emp: dict = Depends(current_employee)) -> dict:
        if emp["role"] not in roles:
            raise HTTPException(
                status_code=403,
                detail={"code": "FORBIDDEN_ROLE",
                        "message": f"该操作需要角色：{'/'.join(roles)}，当前为 {emp['role']}"},
            )
        return emp
    return dep


def error(status: int, code: str, message: str, **extra) -> HTTPException:
    detail = {"code": code, "message": message}
    detail.update(extra)
    return HTTPException(status_code=status, detail=detail)

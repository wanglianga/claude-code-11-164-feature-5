"""认证路由：演示账号登录、当前身份。"""
from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends

from ..db import verify_password
from ..deps import current_employee, error, get_conn
from ..schemas import LoginIn
from ..serializers import employee_brief
from .. import services

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login")
def login(body: LoginIn, conn=Depends(get_conn)):
    row = conn.execute("SELECT * FROM employees WHERE employee_no=?", (body.employee_no.strip(),)).fetchone()
    if not row or not verify_password(body.password, row["password_hash"]):
        raise error(401, "LOGIN_FAILED", "工号或密码错误（演示账号密码均为 demo1234）")
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO sessions(token,employee_id,created_clock_min) VALUES(?,?,?)",
        (token, row["id"], services.get_now(conn)),
    )
    conn.commit()  # 响应发出前落盘，保证客户端立即带 token 访问时会话已可见
    return {"token": token, "employee": employee_brief(row)}


@router.get("/me")
def me(emp=Depends(current_employee)):
    return employee_brief(emp)

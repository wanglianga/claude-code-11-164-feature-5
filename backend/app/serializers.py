"""行 -> API 字典的序列化与同意范围哈希。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from .timeutil import fmt, fmt_full, range_text


def scope_hash(store_id: str, post_id: str, start_min: int, end_min: int) -> str:
    """员工同意所针对的“具体地点岗位与时段”指纹。

    只覆盖业务范围四要素；班次行 id、版本号不参与，因此同一范围的重复确认幂等，
    而地点/岗位/起止任一变化都会使旧同意指纹失效。
    """
    raw = f"{store_id}|{post_id}|{int(start_min)}|{int(end_min)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def load_maps(conn: sqlite3.Connection) -> dict[str, Any]:
    employees = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM employees")}
    posts = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM posts")}
    stores = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM stores")}
    return {"employees": employees, "posts": posts, "stores": stores}


def employee_brief(row: sqlite3.Row | dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    return {"id": d["id"], "employee_no": d["employee_no"], "name": d["name"], "role": d["role"]}


def skill_dict(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    return {
        "id": d["id"],
        "employee_id": d["employee_id"],
        "post_id": d["post_id"],
        "valid_from_min": d["valid_from_min"],
        "valid_to_min": d.get("valid_to_min"),
        "valid_from_text": fmt(d["valid_from_min"]),
        "valid_to_text": fmt(d["valid_to_min"]) if d.get("valid_to_min") is not None else "长期有效",
        "note": d.get("note", ""),
    }


def shift_dict(row: sqlite3.Row | dict[str, Any], maps: dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    emp = maps["employees"].get(d["assignee_id"])
    post = maps["posts"].get(d["post_id"])
    store = maps["stores"].get(d["store_id"])
    return {
        "id": d["id"],
        "code": d["code"],
        "store_id": d["store_id"],
        "store_name": store["name"] if store else d["store_id"],
        "post_id": d["post_id"],
        "post_name": post["name"] if post else d["post_id"],
        "assignee_id": d["assignee_id"],
        "assignee_name": emp["name"] if emp else d["assignee_id"],
        "assignee_no": emp["employee_no"] if emp else None,
        "start_min": d["start_min"],
        "end_min": d["end_min"],
        "start_text": fmt(d["start_min"]),
        "end_text": fmt(d["end_min"]),
        "range_text": range_text(d["start_min"], d["end_min"]),
        "duration_min": d["end_min"] - d["start_min"],
        "status": d["status"],
        "version": d["version"],
        "created_clock_min": d["created_clock_min"],
        "updated_clock_min": d["updated_clock_min"],
    }


def responsibility_dict(row: sqlite3.Row | dict[str, Any], maps: dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    emp = maps["employees"].get(d["assignee_id"])
    post = maps["posts"].get(d["post_id"])
    store = maps["stores"].get(d["store_id"])
    return {
        "shift_id": d["shift_id"],
        "store_id": d["store_id"],
        "store_name": store["name"] if store else d["store_id"],
        "post_id": d["post_id"],
        "post_name": post["name"] if post else d["post_id"],
        "assignee_id": d["assignee_id"],
        "assignee_name": emp["name"] if emp else d["assignee_id"],
        "start_min": d["start_min"],
        "end_min": d["end_min"],
        "range_text": range_text(d["start_min"], d["end_min"]),
        "source": d["source"],
        "source_ref": d.get("source_ref"),
        "published_clock_min": d["published_clock_min"],
        "published_text": fmt_full(d["published_clock_min"]),
    }


def audit_dict(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    try:
        payload = json.loads(d.get("payload_json") or "{}")
    except json.JSONDecodeError:
        payload = {}
    return {
        "id": d["id"],
        "operation_id": d["operation_id"],
        "clock_min": d["clock_min"],
        "clock_text": fmt_full(d["clock_min"]),
        "actor_id": d.get("actor_id"),
        "actor_name": d.get("actor_name", ""),
        "type": d["type"],
        "request_id": d.get("request_id"),
        "shift_id": d.get("shift_id"),
        "message": d["message"],
        "payload": payload,
    }


def json_dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))

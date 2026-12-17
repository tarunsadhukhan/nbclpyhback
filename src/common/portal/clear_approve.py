"""Tenant Admin > User Management Portal > Clear Approve.

Portal users (user_mst) who may modify an APPROVED daily attendance record, each
with a clear-approve password kept bcrypt-hashed in the tenant's `clear_approve`
table. The attendance Modify popup checks it (src/hrms/attendance.py,
_verify_clear_approve).

A user may hold only one ACTIVE row; inactive rows stay as history.

Endpoints (registered under /api/admin/PortalData):
    GET  /clear_approve_list
    POST /clear_approve_create
    POST /clear_approve_update
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_password_hash, verify_access_token
from src.common.utils import now_ist
from src.config.db import get_tenant_db

router = APIRouter()

MIN_PASSWORD_LENGTH = 4


class ClearApproveCreate(BaseModel):
    user_id: int
    password: str


class ClearApproveUpdate(BaseModel):
    clear_approve_id: int
    # Blank keeps the current password.
    password: Optional[str] = None
    active: bool = True


def _check_password(password: Optional[str]) -> str:
    pw = (password or "").strip()
    if len(pw) < MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Password must be at least {MIN_PASSWORD_LENGTH} characters",
        )
    return pw


def _check_no_active_duplicate(db: Session, user_id: int, exclude_id: Optional[int] = None):
    sql = "SELECT clear_approve_id FROM clear_approve WHERE user_id = :user_id AND active = 1"
    params = {"user_id": user_id}
    if exclude_id is not None:
        sql += " AND clear_approve_id <> :exclude_id"
        params["exclude_id"] = exclude_id
    if db.execute(text(sql + " LIMIT 1"), params).fetchone():
        raise HTTPException(
            status_code=400,
            detail="This user already has an active Clear Approve entry",
        )


def _check_portal_user(db: Session, user_id: int):
    row = db.execute(
        text("SELECT active FROM user_mst WHERE user_id = :user_id"),
        {"user_id": user_id},
    ).fetchone()
    if not row:
        raise HTTPException(status_code=400, detail="User not found")
    if not row.active:
        raise HTTPException(status_code=400, detail="User is not active")


@router.get("/clear_approve_list")
def clear_approve_list(
    token_data: dict = Depends(verify_access_token),
    tenant_session: Session = Depends(get_tenant_db),
):
    """Clear Approve entries plus the active portal users for the add form."""
    try:
        rows = tenant_session.execute(text("""
            SELECT ca.clear_approve_id, ca.user_id, ca.active, ca.updated_date_time,
                   COALESCE(u.name, '') AS name, COALESCE(u.email_id, '') AS email_id
            FROM clear_approve ca
            LEFT JOIN user_mst u ON u.user_id = ca.user_id
            ORDER BY ca.active DESC, u.name, ca.clear_approve_id DESC
        """)).fetchall()
        users = tenant_session.execute(text("""
            SELECT user_id, COALESCE(name, '') AS name, COALESCE(email_id, '') AS email_id
            FROM user_mst
            WHERE active = 1
            ORDER BY name
        """)).fetchall()
        return {
            "data": [dict(r._mapping) for r in rows],
            "users": [dict(r._mapping) for r in users],
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/clear_approve_create")
def clear_approve_create(
    body: ClearApproveCreate,
    token_data: dict = Depends(verify_access_token),
    tenant_session: Session = Depends(get_tenant_db),
):
    try:
        password = _check_password(body.password)
        _check_portal_user(tenant_session, body.user_id)
        _check_no_active_duplicate(tenant_session, body.user_id)
        result = tenant_session.execute(text("""
            INSERT INTO clear_approve (user_id, password, active, updated_date_time)
            VALUES (:user_id, :password, 1, :now)
        """), {
            "user_id": body.user_id,
            "password": get_password_hash(password),
            "now": now_ist(),
        })
        tenant_session.commit()
        return {"message": "Clear Approve user added", "clear_approve_id": result.lastrowid}
    except HTTPException:
        tenant_session.rollback()
        raise
    except Exception as e:
        tenant_session.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/clear_approve_update")
def clear_approve_update(
    body: ClearApproveUpdate,
    token_data: dict = Depends(verify_access_token),
    tenant_session: Session = Depends(get_tenant_db),
):
    """Change the password and/or active flag of an entry."""
    try:
        row = tenant_session.execute(
            text("SELECT user_id FROM clear_approve WHERE clear_approve_id = :id"),
            {"id": body.clear_approve_id},
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Clear Approve entry not found")

        if body.active:
            _check_portal_user(tenant_session, int(row.user_id))
            _check_no_active_duplicate(
                tenant_session, int(row.user_id), exclude_id=body.clear_approve_id
            )

        sets = ["active = :active", "updated_date_time = :now"]
        params = {"id": body.clear_approve_id, "active": 1 if body.active else 0,
                  "now": now_ist()}
        if body.password:
            params["password"] = get_password_hash(_check_password(body.password))
            sets.append("password = :password")
        tenant_session.execute(
            text(f"UPDATE clear_approve SET {', '.join(sets)} WHERE clear_approve_id = :id"),
            params,
        )
        tenant_session.commit()
        return {"message": "Clear Approve entry updated",
                "clear_approve_id": body.clear_approve_id}
    except HTTPException:
        tenant_session.rollback()
        raise
    except Exception as e:
        tenant_session.rollback()
        raise HTTPException(status_code=500, detail=str(e))

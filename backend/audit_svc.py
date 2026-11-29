"""审计日志只读。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from auth import current_user
from db import connect, rows_to_list

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("")
def list_audit(
    user=Depends(current_user),
    action: str | None = Query(None),
    target: str | None = Query(None),
    limit: int = Query(200, le=500),
):
    with connect() as conn:
        q = "SELECT * FROM audit_logs WHERE 1=1"
        args: list = []
        if action:
            q += " AND action LIKE ?"
            args.append(f"%{action}%")
        if target:
            q += " AND target=?"
            args.append(target)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return rows_to_list(conn.execute(q, args).fetchall())


@router.get("/void-pairs")
def list_void_pairs(user=Depends(current_user), limit: int = Query(100, le=500)):
    """退样证废对照：复检单与原正式证成对列出，供交班作废审计截屏。"""
    with connect() as conn:
        return rows_to_list(
            conn.execute(
                "SELECT r.code reject_code, r.status reject_status, r.opened_at, r.opened_by, "
                "s.code sample_code, g.code cert_code, g.cert_kind cert_kind, g.status cert_status "
                "FROM reject_reasays r "
                "JOIN sample_seals s ON s.id=r.sample_id "
                "LEFT JOIN grade_certs g ON g.id=r.voided_cert_id "
                "WHERE r.voided_cert_id IS NOT NULL "
                "ORDER BY r.id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        )

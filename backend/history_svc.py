"""变更时间线。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from auth import current_user
from db import connect, rows_to_list

router = APIRouter(prefix="/api/history", tags=["history"])


@router.get("/timeline")
def timeline(user=Depends(current_user), limit: int = Query(100, le=500)):
    with connect() as conn:
        changes = rows_to_list(
            conn.execute(
                "SELECT * FROM change_history ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        )
        audits = rows_to_list(
            conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        )
        void_pairs = rows_to_list(
            conn.execute(
                "SELECT r.code reject_code, r.opened_at, s.code sample_code, "
                "g.code cert_code, g.status cert_status "
                "FROM reject_reasays r "
                "JOIN sample_seals s ON s.id=r.sample_id "
                "LEFT JOIN grade_certs g ON g.id=r.voided_cert_id "
                "WHERE r.voided_cert_id IS NOT NULL ORDER BY r.id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        )
        return {"changes": changes, "audits": audits, "void_pairs": void_pairs}


@router.get("/entity/{entity_type}/{entity_id}")
def entity_history(entity_type: str, entity_id: int, user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(
            conn.execute(
                "SELECT * FROM change_history WHERE entity_type=? AND entity_id=? ORDER BY id",
                (entity_type, entity_id),
            ).fetchall()
        )


@router.get("/reject-dossier/{reject_code}")
def reject_dossier(reject_code: str, user=Depends(current_user)):
    """退样卷宗：复检单、原证作废、字段变更同卷勾销，不借闭批句。"""
    with connect() as conn:
        row = conn.execute(
            "SELECT r.*, s.code sample_code FROM reject_reasays r "
            "JOIN sample_seals s ON s.id=r.sample_id WHERE r.code=?",
            (reject_code,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "复检单不存在")
        dossier = dict(row)
        cert = None
        changes = []
        if row["voided_cert_id"]:
            cert = conn.execute(
                "SELECT * FROM grade_certs WHERE id=?", (row["voided_cert_id"],)
            ).fetchone()
            changes = rows_to_list(
                conn.execute(
                    "SELECT * FROM change_history WHERE entity_type='grade_certs' "
                    "AND entity_id=? ORDER BY id",
                    (row["voided_cert_id"],),
                ).fetchall()
            )
        audits = rows_to_list(
            conn.execute(
                "SELECT * FROM audit_logs WHERE target=? ORDER BY id", (reject_code,)
            ).fetchall()
        )
        return {
            "reject": dossier,
            "original_cert": dict(cert) if cert else None,
            "cert_changes": changes,
            "audits": audits,
        }

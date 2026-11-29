"""化验台总览。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from auth import current_user
from db import PRODUCT_META, connect
from models import H3_CANDIDATES, SKELETON

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("")
def dashboard(user=Depends(current_user)):
    with connect() as conn:
        def c(sql: str, args=()) -> int:
            return conn.execute(sql, args).fetchone()[0]

        lots_by = {
            r["status"]: r["c"]
            for r in conn.execute("SELECT status, COUNT(*) c FROM ore_lots GROUP BY status").fetchall()
        }
        samples_sealed = c("SELECT COUNT(*) FROM sample_seals WHERE status='sealed'")
        samples_draft = c("SELECT COUNT(*) FROM sample_seals WHERE status='draft'")
        official_certs = c(
            "SELECT COUNT(*) FROM grade_certs WHERE cert_kind='official' AND status='active'"
        )
        voided_certs = c(
            "SELECT COUNT(*) FROM grade_certs WHERE cert_kind='voided' AND status='voided'"
        )
        moisture_locked = c("SELECT COUNT(*) FROM moisture_cuts WHERE status='locked'")
        settle_posted = c("SELECT COUNT(*) FROM settle_tonnes WHERE status='posted'")
        ship_released = c("SELECT COUNT(*) FROM ship_releases WHERE status='released'")
        pending_assay = c("SELECT COUNT(*) FROM assay_runs WHERE status='running'")

        lot_readiness = []
        for lot in conn.execute("SELECT id, code, status FROM ore_lots ORDER BY id").fetchall():
            official = conn.execute(
                "SELECT COUNT(*) c FROM grade_certs gc "
                "JOIN sample_seals ss ON ss.id=gc.sample_id "
                "WHERE ss.lot_id=? AND gc.cert_kind='official' AND gc.status='active'",
                (lot["id"],),
            ).fetchone()["c"]
            sealed = conn.execute(
                "SELECT COUNT(*) c FROM sample_seals WHERE lot_id=? AND status='sealed'",
                (lot["id"],),
            ).fetchone()["c"]
            rejected = conn.execute(
                "SELECT COUNT(*) c FROM sample_seals WHERE lot_id=? AND status='rejected'",
                (lot["id"],),
            ).fetchone()["c"]
            if official > 0:
                reason = ""
            elif rejected > 0:
                reason = "退样复检已作废原正式品位证，须待复检升正"
            elif sealed > 0:
                reason = "已封样但未出具正式品位证"
            else:
                reason = "未封样，正式品位证零增"
            lot_readiness.append(
                {
                    "lot_id": lot["id"],
                    "lot_code": lot["code"],
                    "lot_status": lot["status"],
                    "official_active": official,
                    "sealed_samples": sealed,
                    "rejected_samples": rejected,
                    "ready": official > 0,
                    "reason": reason,
                }
            )

        return {
            "product": PRODUCT_META["name"],
            "domain": PRODUCT_META["domain"],
            "sub": PRODUCT_META["sub"],
            "skeleton": SKELETON,
            "h3_candidates": list(H3_CANDIDATES),
            "mines": c("SELECT COUNT(*) FROM mines"),
            "ore_lots": c("SELECT COUNT(*) FROM ore_lots"),
            "lots_by_status": lots_by,
            "samples_sealed": samples_sealed,
            "samples_draft": samples_draft,
            "official_grade_certs": official_certs,
            "voided_grade_certs": voided_certs,
            "moisture_locked": moisture_locked,
            "settle_posted": settle_posted,
            "ship_released": ship_released,
            "assay_running": pending_assay,
            "open_rejects": c("SELECT COUNT(*) FROM reject_reasays WHERE status='open'"),
            "lab_benches": c("SELECT COUNT(*) FROM lab_benches"),
            "lot_readiness": lot_readiness,
        }

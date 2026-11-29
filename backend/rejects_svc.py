"""退样复检 — 复检必作废原正式品位证（甲路径，同事务勾销）。

正确性口径（退样证废）：退样复检未作废正式证则整笔回滚，证册正式行零新增；
不采用影子作废草案（乙路径）。并发占位键固定为「退样证废互斥」。
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list, record_change
from locks import record_denied, release, try_acquire

router = APIRouter(prefix="/api/rejects", tags=["rejects"])

VOID_LOCK_KEY = "退样证废互斥"


class RejectBody(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    sample_id: int
    reason: str
    note: str = ""


def _void_note(old_note: str, reject_code: str, cert_code: str) -> str:
    tail = f"退样复检 {reject_code} 作废原证 {cert_code}"
    return f"{old_note}；{tail}" if old_note else tail


def _void_official_cert(conn, cert, reject_code: str, actor: str) -> None:
    """正式证作废栏：同事务改状态，并写复检号与原证号。"""
    conn.execute(
        "UPDATE grade_certs SET status='voided', cert_kind='voided', note=? WHERE id=?",
        (_void_note(cert["note"], reject_code, cert["code"]), cert["id"]),
    )
    record_change(conn, "grade_certs", cert["id"], "status", "active", "voided", actor)
    record_change(conn, "grade_certs", cert["id"], "void_ref", cert["code"], reject_code, actor)


def _impacted(conn, cert_id: int) -> dict:
    """原证已下游占用的交割/发运，作废后须在交班对照里显式列出，不静默带过。"""
    settles = conn.execute(
        "SELECT id, code, status FROM settle_tonnes WHERE grade_cert_id=? ORDER BY id",
        (cert_id,),
    ).fetchall()
    settle_ids = [s["id"] for s in settles]
    ships = []
    if settle_ids:
        marks = ",".join("?" for _ in settle_ids)
        ships = conn.execute(
            f"SELECT id, code, status FROM ship_releases WHERE settle_id IN ({marks}) ORDER BY id",
            settle_ids,
        ).fetchall()
    return {
        "settlements": [dict(s) for s in settles],
        "shipments": [dict(s) for s in ships],
    }


def _record_contention(conn, holder: str, reason: str, status: int) -> None:
    """争用/回滚失败记入锁表；404 与重复单号类前置校验不记争用痕。"""
    if status == 404 or reason == "复检单号重复":
        return
    record_denied(conn, VOID_LOCK_KEY, holder, reason)
    conn.commit()


def _lock_holder(actor: str, code: str) -> str:
    """占位持有者须请求唯一，禁同账号双工靠重入双双成功。"""
    return f"{actor}#reject:{code}"


def _precheck(conn, body: "RejectBody") -> None:
    """事务外前置校验：只读，不含争用判定，失败不落退样行。"""
    if conn.execute("SELECT id FROM reject_reasays WHERE code=?", (body.code,)).fetchone():
        raise HTTPException(409, "复检单号重复")
    sample = conn.execute("SELECT * FROM sample_seals WHERE id=?", (body.sample_id,)).fetchone()
    if not sample:
        raise HTTPException(404, "矿样不存在")
    if sample["status"] not in ("sealed", "draft"):
        raise HTTPException(409, "样品已退样，须待复检签章升正")
    cert = conn.execute(
        "SELECT * FROM grade_certs WHERE sample_id=? AND cert_kind='official' "
        "AND status='active' ORDER BY id DESC LIMIT 1",
        (body.sample_id,),
    ).fetchone()
    if not cert:
        raise HTTPException(409, "无有效正式品位证可作废，退样复检不予立项")
    impact = _impacted(conn, cert["id"])
    if impact["shipments"]:
        raise HTTPException(409, "原证已发运放行，须先撤放行再退样作废")


@router.get("")
def list_rejects(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(
            conn.execute(
                "SELECT r.*, s.code sample_code, g.code voided_cert_code "
                "FROM reject_reasays r "
                "JOIN sample_seals s ON s.id=r.sample_id "
                "LEFT JOIN grade_certs g ON g.id=r.voided_cert_id "
                "ORDER BY r.id DESC"
            ).fetchall()
        )


@router.post("")
def reject_reassay(body: RejectBody, user=Depends(require_roles("assayer", "admin"))):
    """退样复检立项：复检单与正式证作废栏同事务勾销。

    双工争用须先读后判占位键「退样证废互斥」，故事务外持独立连接加锁，
    再以 BEGIN IMMEDIATE 落账；败者零正式改，痕留锁表。
    """
    actor = user["username"]
    holder = _lock_holder(actor, body.code)
    with connect() as lock_conn:
        _precheck(lock_conn, body)
        # 抢占位键须原子：BEGIN IMMEDIATE 串行读判，防双工同时读到空闲。
        lock_conn.execute("BEGIN IMMEDIATE")
        if not try_acquire(lock_conn, VOID_LOCK_KEY, holder, f"退样复检 {body.code}"):
            lock_conn.rollback()
            _record_contention(lock_conn, holder, "退样证废互斥占用中，退样复检败者零正式改", 409)
            raise HTTPException(409, "退样证废互斥占用中，退样复检败者零正式改")
        lock_conn.commit()
        try:
            return _commit_reject(body, actor)
        finally:
            # 释放须尽力而为，勿掩盖退样落账的真实异常
            try:
                with connect() as rel_conn:
                    release(rel_conn, VOID_LOCK_KEY, holder)
                    rel_conn.commit()
            except Exception:
                pass


def _commit_reject(body: "RejectBody", actor: str) -> dict:
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            # 加锁后重查，防读到过期快照
            sample = conn.execute(
                "SELECT * FROM sample_seals WHERE id=?", (body.sample_id,)
            ).fetchone()
            if not sample or sample["status"] not in ("sealed", "draft"):
                raise HTTPException(409, "样品已退样，退样证废互斥下禁止重复开单")
            cert = conn.execute(
                "SELECT * FROM grade_certs WHERE sample_id=? AND cert_kind='official' "
                "AND status='active' ORDER BY id DESC LIMIT 1",
                (body.sample_id,),
            ).fetchone()
            if not cert:
                raise HTTPException(409, "无有效正式品位证可作废，退样复检不予立项")
            impact = _impacted(conn, cert["id"])
            _void_official_cert(conn, cert, body.code, actor)
            conn.execute(
                "UPDATE sample_seals SET status='rejected' WHERE id=?", (body.sample_id,)
            )
            record_change(
                conn,
                "sample_seals",
                body.sample_id,
                "status",
                sample["status"],
                "rejected",
                actor,
            )
            cur = conn.execute(
                "INSERT INTO reject_reasays(code,sample_id,voided_cert_id,reason,status,opened_at,opened_by,note) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    body.code,
                    body.sample_id,
                    cert["id"],
                    body.reason,
                    "open",
                    time.time(),
                    actor,
                    body.note,
                ),
            )
            audit(
                conn,
                actor,
                "reject.open",
                body.code,
                f"复检单 {body.code} 作废原证 {cert['code']}；"
                f"影响交割 {len(impact['settlements'])} 笔；{body.reason}",
            )
            conn.commit()
            result = row_to_dict(
                conn.execute(
                    "SELECT * FROM reject_reasays WHERE id=?", (cur.lastrowid,)
                ).fetchone()
            )
            result["impacted_settlements"] = impact["settlements"]
            return result
        except HTTPException:
            conn.rollback()
            raise
        except Exception:
            conn.rollback()
            raise HTTPException(500, "证册作废失败，退样整笔回滚")

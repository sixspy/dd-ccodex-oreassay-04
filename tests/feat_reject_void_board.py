"""退样证废 · 总览栈：未作废证不得被当成仍有效齐套（假绿）。

失败测乙：总览把未作废证当成仍有效齐套假绿。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod

FEAT_DB = Path("/tmp/feat_reject_void_board.db")

from app import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    prev = dbmod.DB_PATH
    dbmod.DB_PATH = FEAT_DB
    if FEAT_DB.exists():
        FEAT_DB.unlink()
    dbmod.init_db()
    with TestClient(app) as c:
        yield c
    dbmod.DB_PATH = prev


def _login(client, username="assayer", password="assay123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_dashboard_reads_completeness_from_voided_state(client):
    """复检落地前样本1齐套；复检后总览必须把该批摘出齐套，禁假绿。"""
    h = _login(client)
    before = client.get("/api/dashboard", headers=h).json()
    lot1_before = client.get("/api/lots/1", headers=h).json()
    assert lot1_before["status"] == "assaying"
    assert before["official_grade_certs"] >= 2

    r = client.post(
        "/api/rejects",
        headers=h,
        json={"code": f"RJ-BOARD-{int(time.time())}", "sample_id": 1, "reason": "总览复检"},
    )
    assert r.status_code == 200, r.text

    after = client.get("/api/dashboard", headers=h).json()
    assert after["official_grade_certs"] == before["official_grade_certs"] - 1
    # 总览必须以 active 正式证为齐套依据，不得把 voided 计入
    assert after["voided_grade_certs"] == before.get("voided_grade_certs", 0) + 1


def test_dashboard_lot_completeness_flags_missing_cert(client):
    """矿批1的齐套判定须反映其唯一正式证已作废。"""
    h = _login(client)
    d = client.get("/api/dashboard", headers=h).json()
    rows = d.get("lot_readiness") or []
    row = next((x for x in rows if x["lot_id"] == 1), None)
    assert row is not None, d
    assert row["official_active"] == 0
    assert row["ready"] is False
    assert row["reason"], row


def test_grades_list_keeps_voided_row_but_marks_it(client):
    """证册保留原行不删（禁单点删行救齐），状态必为 voided。"""
    h = _login(client)
    rows = client.get("/api/grades", headers=h).json()
    g = next(x for x in rows if x["code"] == "GC-CU-9001")
    assert g["status"] == "voided"
    assert g["cert_kind"] == "voided"


def test_settle_cannot_use_voided_cert(client):
    """已作废证不得再支撑交割回写（假绿下游）。"""
    h = _login(client)
    mc = client.post(
        "/api/moisture",
        headers=h,
        json={"code": f"MC-VOID-{int(time.time())}", "lot_id": 1, "cut_pct": 7.0},
    ).json()
    client.post(f"/api/moisture/{mc['id']}/lock", headers=h)
    r = client.post(
        "/api/settle/post",
        headers=h,
        json={
            "code": f"ST-VOID-{int(time.time())}",
            "lot_id": 1,
            "grade_cert_id": 1,
            "moisture_cut_id": mc["id"],
        },
    )
    assert r.status_code == 409, r.text

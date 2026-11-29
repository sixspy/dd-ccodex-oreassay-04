"""退样证废 · 五页核对：接口字段须喂得动总览/沿革/退样/品位证/封样。"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod

FEAT_DB = Path("/tmp/feat_reject_void_pages.db")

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


def _login(client):
    r = client.post("/api/auth/login", json={"username": "assayer", "password": "assay123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture(scope="module")
def rejected(client):
    h = _login(client)
    code = f"RJ-PAGES-{int(time.time())}"
    r = client.post(
        "/api/rejects",
        headers=h,
        json={"code": code, "sample_id": 1, "reason": "五页核对"},
    )
    assert r.status_code == 200, r.text
    return h, code


def test_dashboard_page_fields(client, rejected):
    h, _ = rejected
    d = client.get("/api/dashboard", headers=h).json()
    for key in ("official_grade_certs", "voided_grade_certs", "lot_readiness"):
        assert key in d, d
    row = next(x for x in d["lot_readiness"] if x["lot_id"] == 1)
    for key in ("official_active", "rejected_samples", "ready", "reason"):
        assert key in row, row
    assert row["ready"] is False


def test_history_page_fields(client, rejected):
    h, code = rejected
    t = client.get("/api/history/timeline", headers=h).json()
    assert "void_pairs" in t
    pair = next(p for p in t["void_pairs"] if p["reject_code"] == code)
    assert pair["cert_code"] == "GC-CU-9001"
    assert pair["cert_status"] == "voided"
    dossier = client.get(f"/api/history/reject-dossier/{code}", headers=h).json()
    assert dossier["reject"]["code"] == code
    assert dossier["original_cert"]["code"] == "GC-CU-9001"
    assert any(c["field_name"] == "void_ref" for c in dossier["cert_changes"])


def test_reject_page_fields(client, rejected):
    h, code = rejected
    rows = client.get("/api/rejects", headers=h).json()
    row = next(r for r in rows if r["code"] == code)
    assert row["sample_code"] == "SMP-CU-001"
    assert row["voided_cert_code"] == "GC-CU-9001"


def test_grades_page_fields(client, rejected):
    h, code = rejected
    rows = client.get("/api/grades", headers=h).json()
    g = next(r for r in rows if r["code"] == "GC-CU-9001")
    assert g["voided_by_reject"] == code
    assert g["status"] == "voided"


def test_samples_page_fields(client, rejected):
    h, code = rejected
    row = client.get("/api/samples/1", headers=h).json()
    assert row["reject_code"] == code
    assert row["voided_cert_code"] == "GC-CU-9001"
    assert row["status"] == "rejected"


def test_audit_void_pairs_screen(client, rejected):
    h, code = rejected
    pairs = client.get("/api/audit/void-pairs", headers=h).json()
    assert any(p["reject_code"] == code and p["cert_code"] == "GC-CU-9001" for p in pairs), pairs
    audits = client.get("/api/audit", headers=h, params={"target": code}).json()
    assert audits and all(a["target"] == code for a in audits)

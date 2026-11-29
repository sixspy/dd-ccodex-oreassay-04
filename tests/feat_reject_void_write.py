"""退样证废 · 写路径栈：复检必作废原正式证（甲路径），未废证整笔回滚。

现场复现：`SMP-CU-001 reject 复检未 void GC-CU-9001`。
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

FEAT_DB = Path("/tmp/feat_reject_void_write.db")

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


def _cert(client, h, cert_id):
    r = client.get(f"/api/grades/{cert_id}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _active_official(client, h, sample_id):
    rows = client.get("/api/grades", headers=h).json()
    return [
        g
        for g in rows
        if g["sample_id"] == sample_id
        and g["cert_kind"] == "official"
        and g["status"] == "active"
    ]


def test_reject_voids_official_grade(client):
    """甲测：SMP-CU-001 复检后 GC-CU-9001 必须 void，不得静默有效。"""
    h = _login(client)
    before = _cert(client, h, 1)
    assert before["code"] == "GC-CU-9001"
    assert before["status"] == "active"

    code = f"RJ-W-{int(time.time())}"
    r = client.post(
        "/api/rejects",
        headers=h,
        json={"code": code, "sample_id": 1, "reason": "封签破损复检"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["voided_cert_id"] == 1

    after = _cert(client, h, 1)
    assert after["code"] == "GC-CU-9001"
    assert after["status"] == "voided", after
    assert after["cert_kind"] == "voided", after
    assert _active_official(client, h, 1) == []


def test_reject_records_reject_code_and_original_cert(client):
    """作废须写复检号与原证号：审计、沿革、证书备注三处都落。"""
    h = _login(client)
    code = f"RJ-TRACE-{int(time.time())}"
    r = client.post(
        "/api/rejects",
        headers=h,
        json={"code": code, "sample_id": 3, "reason": "精矿复查"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["voided_cert_id"] == 2

    audits = client.get("/api/audit", headers=h, params={"action": "reject"}).json()
    mine = [a for a in audits if a["target"] == code]
    assert mine, audits
    assert any("GC-FE-9002" in a["detail"] and code in a["detail"] for a in mine), mine

    timeline = client.get("/api/history/timeline", headers=h).json()
    void_changes = [
        c
        for c in timeline["changes"]
        if c["entity_type"] == "grade_certs"
        and c["entity_id"] == 2
        and c["field_name"] == "void_ref"
    ]
    assert void_changes, timeline["changes"]
    assert any(code in c["new_value"] and "GC-FE-9002" in c["old_value"] for c in void_changes), void_changes

    cert = _cert(client, h, 2)
    assert code in cert["note"], cert["note"]
    assert "GC-FE-9002" in cert["note"], cert["note"]


def _fresh_certified_sample(client, h, tag):
    lot = client.post(
        "/api/lots",
        headers=h,
        json={
            "code": f"LOT-RB-{tag}",
            "mine_id": 1,
            "ore_kind": "铜精矿",
            "gross_tonnes": 900,
        },
    ).json()
    sample = client.post(
        "/api/samples",
        headers=h,
        json={"code": f"SMP-RB-{tag}", "lot_id": lot["id"], "weight_kg": 2.0},
    ).json()
    client.post(f"/api/samples/{sample['id']}/seal", headers=h)
    assay = client.post(
        "/api/assays",
        headers=h,
        json={"code": f"ASY-RB-{tag}", "sample_id": sample["id"], "bench_id": 1},
    ).json()
    client.post(
        f"/api/assays/{assay['id']}/complete",
        headers=h,
        json={"cu_pct": 21.0},
    )
    cert = client.post(
        "/api/grades/official",
        headers=h,
        json={
            "code": f"GC-RB-{tag}",
            "sample_id": sample["id"],
            "assay_run_id": assay["id"],
        },
    ).json()
    assert cert["status"] == "active", cert
    return sample, cert


def test_reject_rolls_back_when_void_fails(client, monkeypatch):
    """甲侧整笔回滚：证废写失败则退样立项不得落地，正式行零改动。"""
    h = _login(client)
    import rejects_svc

    tag = str(int(time.time() * 1000))
    sample, cert = _fresh_certified_sample(client, h, tag)

    def boom(*args, **kwargs):
        raise RuntimeError("证册作废写失败")

    monkeypatch.setattr(rejects_svc, "_void_official_cert", boom, raising=True)
    rejects_before = client.get("/api/rejects", headers=h).json()
    code = f"RJ-RB-{tag}"

    r = client.post(
        "/api/rejects",
        headers=h,
        json={"code": code, "sample_id": sample["id"], "reason": "回滚演练"},
    )
    assert r.status_code >= 500, r.text

    rejects_after = client.get("/api/rejects", headers=h).json()
    assert len(rejects_after) == len(rejects_before)
    assert not any(x["code"] == code for x in rejects_after)

    after_cert = _cert(client, h, cert["id"])
    assert after_cert["status"] == "active", after_cert
    row = client.get(f"/api/samples/{sample['id']}", headers=h).json()
    assert row["status"] == "sealed", row


def test_reject_without_official_cert_is_rejected(client):
    """无原正式证可作废时，退样复检不得静默开单（甲路径零增正式行）。"""
    h = _login(client)
    before = _active_official(client, h, 5)
    assert before == []
    r = client.post(
        "/api/rejects",
        headers=h,
        json={"code": f"RJ-NOCERT-{int(time.time())}", "sample_id": 5, "reason": "无证退样"},
    )
    assert r.status_code == 409, r.text
    assert _active_official(client, h, 5) == []


def test_auth_still_required_and_login_intact(client):
    """鉴权登录链路保持：未登录退样 401，登录仍拿 token。"""
    r = client.post("/api/rejects", json={"code": "RJ-ANON", "sample_id": 1, "reason": "x"})
    assert r.status_code == 401
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200
    assert r.json()["token"]

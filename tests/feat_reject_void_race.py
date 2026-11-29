"""退样证废 · 争用栈：双工抢「退样证废互斥」，败者不得成功审计，痕留锁表。

争用失败测：双工抢「退样证废互斥」无锁双成。
用例用事件把赢家卡在临界区内，确保败者确在「持有中」发起，判据可复现。
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod

FEAT_DB = Path("/tmp/feat_reject_void_race.db")

from app import app  # noqa: E402

LOCK_KEY = "退样证废互斥"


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


def _cert_id_for(client, h, sample_id: int) -> int:
    rows = client.get("/api/grades", headers=h).json()
    return next(
        g["id"]
        for g in rows
        if g["sample_id"] == sample_id and g["cert_kind"] == "official" and g["status"] == "active"
    )


def _post_reject(client, h, code, sample_id):
    return client.post(
        "/api/rejects",
        headers=h,
        json={"code": code, "sample_id": sample_id, "reason": "双工争用"},
    )


@pytest.mark.parametrize("winner_sample,loser_sample", [(1, 3)])
def test_duel_single_winner_while_key_held(client, monkeypatch, winner_sample, loser_sample):
    """赢家持「退样证废互斥」临界区内，双工另一路必败：零正式改、零成功审计。"""
    import rejects_svc

    h = _login(client)
    tag = str(int(time.time() * 1000))
    winner_cert = _cert_id_for(client, h, winner_sample)
    loser_cert = _cert_id_for(client, h, loser_sample)

    entered = threading.Event()
    allow_finish = threading.Event()
    original = rejects_svc._commit_reject

    def held_commit(body, actor):
        entered.set()
        # 等败者打完再提交，确保败者确实撞在持有窗口内
        assert allow_finish.wait(timeout=5), "败者未在持有窗口内发起"
        return original(body, actor)

    monkeypatch.setattr(rejects_svc, "_commit_reject", held_commit)

    results: dict[str, object] = {}
    errors: list[BaseException] = []

    def winner() -> None:
        # 每线程独立 client，避免单 portal 串行把败者卡死
        with TestClient(app) as c:
            try:
                results["winner"] = _post_reject(c, h, f"RJ-WIN-{tag}", winner_sample)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
                allow_finish.set()

    def loser() -> None:
        with TestClient(app) as c:
            try:
                assert entered.wait(timeout=5), "赢家未进入临界区"
                results["loser"] = _post_reject(c, h, f"RJ-LOSE-{tag}", loser_sample)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                allow_finish.set()

    tw = threading.Thread(target=winner)
    tl = threading.Thread(target=loser)
    tw.start()
    tl.start()
    tw.join(timeout=10)
    tl.join(timeout=10)
    assert not tw.is_alive(), "赢家未在时限内返回"
    assert not tl.is_alive(), "败者未在时限内返回"
    assert not errors, errors

    win, lose = results["winner"], results["loser"]
    assert win.status_code == 200, win.text
    assert lose.status_code == 409, lose.text
    assert "退样证废互斥" in lose.text

    # 胜者单卷落地
    rejects = client.get("/api/rejects", headers=h).json()
    duel_rows = [r for r in rejects if r["code"] in (f"RJ-WIN-{tag}", f"RJ-LOSE-{tag}")]
    assert len(duel_rows) == 1, duel_rows
    assert duel_rows[0]["code"] == f"RJ-WIN-{tag}"
    assert duel_rows[0]["voided_cert_id"] == winner_cert

    # 败者零正式改：其证仍 active，样品未被改 rejected
    assert client.get(f"/api/grades/{loser_cert}", headers=h).json()["status"] == "active"
    assert client.get(f"/api/samples/{loser_sample}", headers=h).json()["status"] != "rejected"

    # 败者不得写成功审计
    audits = client.get("/api/audit", headers=h).json()
    assert [a for a in audits if a["target"] == f"RJ-LOSE-{tag}"] == []

    # 痕留锁表：占位 acquire 与败者 deny 均有
    rows = client.get("/api/locks", headers=h).json()
    key_rows = [r for r in rows if r["resource_key"] == LOCK_KEY]
    assert any(r["action"] == "acquire" for r in key_rows), key_rows
    deny = [r for r in key_rows if r["action"] == "deny"]
    assert deny, key_rows
    assert any("退样证废互斥" in r["reason"] for r in deny), deny


def _fresh_certified_sample(client, h, tag):
    lot = client.post(
        "/api/lots",
        headers=h,
        json={"code": f"LOT-RACE-{tag}", "mine_id": 1, "ore_kind": "铜精矿", "gross_tonnes": 500},
    ).json()
    sample = client.post(
        "/api/samples",
        headers=h,
        json={"code": f"SMP-RACE-{tag}", "lot_id": lot["id"], "weight_kg": 2.0},
    ).json()
    client.post(f"/api/samples/{sample['id']}/seal", headers=h)
    assay = client.post(
        "/api/assays",
        headers=h,
        json={"code": f"ASY-RACE-{tag}", "sample_id": sample["id"], "bench_id": 1},
    ).json()
    client.post(f"/api/assays/{assay['id']}/complete", headers=h, json={"cu_pct": 20.0})
    cert = client.post(
        "/api/grades/official",
        headers=h,
        json={"code": f"GC-RACE-{tag}", "sample_id": sample["id"], "assay_run_id": assay["id"]},
    ).json()
    assert cert["status"] == "active", cert
    return sample["id"], cert["id"]


def test_preheld_key_denies_reject_and_leaves_no_change(client):
    """键已被他人持有时，退样复检直接败退：证零改、无退样行、锁表留 deny。"""
    h = _login(client)
    other = _login(client)  # 另一会话占位
    r = client.post(
        "/api/locks/acquire",
        headers=other,
        json={"resource_key": LOCK_KEY, "reason": "交班占位"},
    )
    assert r.status_code == 200, r.text

    sample_id, cert_id = _fresh_certified_sample(client, h, str(int(time.time() * 1000)))
    code = f"RJ-HELD-{int(time.time() * 1000)}"
    denied = _post_reject(client, h, code, sample_id)
    assert denied.status_code == 409, denied.text
    assert "退样证废互斥" in denied.text

    assert client.get(f"/api/grades/{cert_id}", headers=h).json()["status"] == "active"
    assert client.get(f"/api/samples/{sample_id}", headers=h).json()["status"] == "sealed"
    assert not any(r["code"] == code for r in client.get("/api/rejects", headers=h).json())

    try:
        rows = client.get("/api/locks", headers=h).json()
        deny = [x for x in rows if x["resource_key"] == LOCK_KEY and x["action"] == "deny"]
        assert deny, rows
    finally:
        client.post("/api/locks/release", headers=other, json={"resource_key": LOCK_KEY})


def test_duel_never_leaves_double_official_state(client):
    """复检班长签章后不得双证并存：同一矿样至多一张有效正式证。"""
    h = _login(client)
    rows = client.get("/api/grades", headers=h).json()
    by_sample: dict[int, int] = {}
    for g in rows:
        if g["cert_kind"] == "official" and g["status"] == "active":
            by_sample[g["sample_id"]] = by_sample.get(g["sample_id"], 0) + 1
    assert all(n <= 1 for n in by_sample.values()), by_sample

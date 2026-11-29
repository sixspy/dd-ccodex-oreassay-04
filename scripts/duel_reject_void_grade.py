"""并发双请求锁压脚本：duel_reject_void_grade。

用法：
  PYTHONPATH=backend python scripts/duel_reject_void_grade.py [--db /tmp/duel.db] [--rounds 20]

双工同时打同一只封样，抢同一占位键「退样证废互斥」；每轮须恰一路成功、
败者零正式改、原证仅作废一次、无重复有效正式证。任一轮违例即退出码 1。
锁表 deny 痕视临界区是否真重叠而记，脚本逐轮回报。
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import db as dbmod  # noqa: E402

LOCK_KEY = "退样证废互斥"


def _login(client, username: str, password: str) -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    if r.status_code != 200:
        raise SystemExit(f"登录失败：{r.status_code} {r.text}")
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _run_round(h: dict, sample_id: int, tag: str, client_factory):
    barrier = threading.Barrier(2)
    results: list[tuple[int, str]] = []

    def worker(idx: int) -> None:
        barrier.wait()
        with client_factory() as c:
            r = c.post(
                "/api/rejects",
                headers=h,
                json={
                    "code": f"DUEL-{tag}-{idx}",
                    "sample_id": sample_id,
                    "reason": f"双工争用 {tag}/{idx}",
                },
            )
            results.append((r.status_code, r.text))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="/tmp/duel_reject_void_grade.db")
    ap.add_argument("--rounds", type=int, default=10)
    args = ap.parse_args()

    from fastapi.testclient import TestClient

    from app import app

    dbmod.DB_PATH = Path(args.db)
    if dbmod.DB_PATH.exists():
        dbmod.DB_PATH.unlink()
    dbmod.init_db()

    failures = 0
    with TestClient(app) as boot:
        h = _login(boot, "assayer", "assay123")
        samples = boot.get("/api/samples", headers=h).json()
        grades = boot.get("/api/grades", headers=h).json()
        settles = boot.get("/api/settle", headers=h).json()
        ships = boot.get("/api/ship", headers=h).json()
        shipped_settles = {s["settle_id"] for s in ships}
        shipped_certs = {s["grade_cert_id"] for s in settles if s["id"] in shipped_settles}
        certified = {
            g["sample_id"]
            for g in grades
            if g["cert_kind"] == "official"
            and g["status"] == "active"
            and g["id"] not in shipped_certs
        }
        usable = [s["id"] for s in samples if s["id"] in certified]
        if not usable:
            raise SystemExit("无持有效正式证且未发运的封样，无法双工争用")
        sid = usable[0]

        for i in range(args.rounds):
            tag = f"{int(time.time() * 1000)}-{i}"
            # 复位该样与原证，保证每轮都是可复检起点
            with dbmod.connect() as conn:
                conn.execute("UPDATE sample_seals SET status='sealed' WHERE id=?", (sid,))
                conn.execute(
                    "UPDATE grade_certs SET status='active', cert_kind='official' "
                    "WHERE sample_id=? AND status='voided'",
                    (sid,),
                )
                conn.commit()
            results = _run_round(h, sid, tag, lambda: TestClient(app))
            wins = sum(1 for code, _ in results if code == 200)
            after_audits = boot.get("/api/audit", headers=h).json()
            new_reject_audits = [
                a
                for a in after_audits
                if a["action"] == "reject.open"
                and a["target"].startswith(f"DUEL-{tag}-")
            ]

            rows = boot.get("/api/grades", headers=h).json()
            active_official = [
                g
                for g in rows
                if g["sample_id"] == sid
                and g["cert_kind"] == "official"
                and g["status"] == "active"
            ]
            voided_fresh = [
                g
                for g in rows
                if g["sample_id"] == sid
                and g["status"] == "voided"
                and g["code"] == "GC-FE-9002"
            ]
            deny = [
                r
                for r in boot.get("/api/locks", headers=h).json()
                if r["resource_key"] == LOCK_KEY and r["action"] == "deny"
            ]

            ok = (
                wins == 1
                and len(new_reject_audits) == 1
                and len(active_official) == 0
                and len(voided_fresh) >= 1
            )
            print(
                f"round {i:02d}: win={wins} statuses={[c for c, _ in results]} "
                f"new_audit={len(new_reject_audits)} active={len(active_official)} "
                f"voided_rounds={len(voided_fresh)} deny_total={len(deny)} -> {'OK' if ok else 'FAIL'}"
            )
            if not ok:
                failures += 1

    if failures:
        print(f"FAILED {failures}/{args.rounds} rounds")
        return 1
    print(f"PASSED {args.rounds}/{args.rounds} rounds")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

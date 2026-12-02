#!/usr/bin/env python3
"""kilnfire-06 并发双请求：两路抢「釉料装窑互斥」。

用法（不依赖 pytest 运行器亦可单独跑）：
    python3 scripts/race_kf_f06_glaze.py [--db PATH] [--tag TAG]

两个独立进程（基于 multiprocessing spawn）同时 acquire 同一把锁：
- 只允许一个 winners；
- 落败方正式装窑位禁写（formal_rows_by_loser 恒为 0）；
- 落败方只留 contention_traces 痕。

stdout 最后一行固定为 JSON 报告，便于测试断言。
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK_KEY = "釉料装窑互斥"

# 允许以 -I（隔离模式）运行：显式把仓库根加入 import 路径
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _actor_flow(db_file: str, actor: str, cart_id: int, glaze_id: int, firing_id: int,
                start_gate, result_queue) -> None:
    os.environ["KILNFIRE_DB"] = db_file
    from fastapi.testclient import TestClient

    from backend import auth, db
    from app import create_app, seed_if_empty

    conn = db.connect()
    db.init_schema(conn)
    auth.ensure_users(conn)
    seed_if_empty(conn)
    conn.commit()
    conn.close()

    client = TestClient(create_app())
    headers = {"Authorization": f"Bearer kiln-{actor}"}
    outcome = {"actor": actor, "acquired": False, "formal_ok": False, "detail": ""}

    try:
        start_gate.wait(10)
        r = client.post(
            "/api/locks/acquire",
            headers=headers,
            json={"lock_key": LOCK_KEY, "ttl_seconds": 180},
        )
        outcome["acquired"] = r.status_code == 200
        outcome["detail"] = "" if r.status_code == 200 else r.json().get("detail", "")

        # 无论持锁与否都尝试正式确认；未持锁/未绑定必须被拒且不落正式行
        c = client.post(
            f"/api/carts/{cart_id}/confirm-load",
            headers=headers,
            json={
                "glaze_batch_id": glaze_id,
                "firing_id": firing_id,
                "rows": [{"sagger_code": "SG-方12", "tier": 1, "piece_count": 4}],
                "lock_key": LOCK_KEY,
                "mode": "formal",
            },
        )
        outcome["formal_ok"] = c.status_code == 200
        if c.status_code != 200:
            outcome["confirm_detail"] = c.json().get("detail", "")
    except Exception:  # noqa: BLE001
        outcome["error"] = traceback.format_exc()
    finally:
        result_queue.put(outcome)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="")
    ap.add_argument("--tag", default="race-kf06")
    args = ap.parse_args()

    tmpdir = tempfile.mkdtemp(prefix="kf06-race-")
    db_file = args.db or os.path.join(tmpdir, f"{args.tag}.db")

    from fastapi.testclient import TestClient

    from backend import auth, db
    from app import create_app, seed_if_empty

    os.environ["KILNFIRE_DB"] = db_file
    conn = db.connect()
    db.init_schema(conn)
    auth.ensure_users(conn)
    seed_if_empty(conn)
    conn.commit()
    conn.close()

    client = TestClient(create_app())
    h = {"Authorization": "Bearer kiln-chief"}
    cart = client.post("/api/carts", headers=h, json={"code": "C-KF06-RACE", "shelf_tiers": 6}).json()
    glaze = client.post(
        "/api/glazes",
        headers=h,
        json={"batch_no": "G-KF06-RACE-2406", "formula": "长石45/高岭28/石英19/釉果8", "note": ""},
    ).json()
    firing = client.post(
        "/api/firings",
        headers=h,
        json={
            "kiln_id": 1,
            "cart_id": cart["id"],
            "glaze_batch_id": glaze["id"],
            "run_no": "F-KF06-RACE",
            "target_peak_c": 1250,
        },
    ).json()
    bind = client.post(
        f"/api/glazes/{glaze['id']}/bind",
        headers=h,
        json={"cart_id": cart["id"], "firing_id": firing["id"]},
    )
    if bind.status_code != 200:
        print(json.dumps({"error": f"fixture bind failed: {bind.text}"}))
        return 1

    ctx = mp.get_context("spawn")
    gate = ctx.Event()
    q = ctx.Queue()
    procs = [
        ctx.Process(target=_actor_flow, args=(db_file, actor, cart["id"], glaze["id"], firing["id"], gate, q))
        for actor in ("chief", "firer")
    ]
    for p in procs:
        p.start()
    gate.set()
    for p in procs:
        p.join(30)

    outcomes = []
    while not q.empty():
        outcomes.append(q.get())
    for p in procs:
        if p.is_alive():
            p.terminate()
    if len(outcomes) != 2:
        print(json.dumps({"error": "actors did not report", "outcomes": outcomes}))
        return 1

    conn = db.connect()
    try:
        traces = db.rows(conn, "SELECT * FROM contention_traces WHERE lock_key=?", (LOCK_KEY,))
        rows = db.rows(conn, "SELECT * FROM loading_lines WHERE cart_id=?", (cart["id"],))
    finally:
        conn.close()

    winners = sum(1 for o in outcomes if o["acquired"])
    formal_writes_by_loser = sum(1 for o in outcomes if not o["acquired"] and o["formal_ok"])
    formal_rows_by_loser = len(rows) if formal_writes_by_loser else 0
    report = {
        "tag": args.tag,
        "lock_key": LOCK_KEY,
        "winners": winners,
        "losers": 2 - winners,
        "loser_traces": sum(1 for t in traces if t["result"] == "lost"),
        "formal_rows_total": len(rows),
        "formal_writes_from_loser": formal_writes_by_loser,
        "formal_rows_by_loser": formal_rows_by_loser,
        "outcomes": outcomes,
    }
    print(json.dumps(report, ensure_ascii=False))
    ok = winners == 1 and formal_writes_by_loser == 0 and report["loser_traces"] >= 1
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

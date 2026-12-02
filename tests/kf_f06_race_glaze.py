from __future__ import annotations

"""kilnfire-06 并发段：两路抢「釉料装窑互斥」，落败方只记争用痕。

失败测：两路抢锁无锁双成 -> 红灯。
钉死：成功路径持锁写正式装窑行；落败方 409 且正式装窑位禁写，只在 contention_traces 留痕。
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _acquire(client, headers, actor_headers=None, lock_key="釉料装窑互斥"):
    return client.post(
        "/api/locks/acquire",
        headers=actor_headers or headers,
        json={"lock_key": lock_key, "ttl_seconds": 180},
    )


def _confirm(client, headers, cart_id, glaze_id, firing_id, rows, lock_key="釉料装窑互斥"):
    return client.post(
        f"/api/carts/{cart_id}/confirm-load",
        headers=headers,
        json={
            "glaze_batch_id": glaze_id,
            "firing_id": firing_id,
            "rows": rows,
            "lock_key": lock_key,
            "mode": "formal",
        },
    )


def test_two_paths_race_glaze_load_mutex_only_one_wins(
    kf_client, kf_headers, kf_headers_firer, kf_incident, kf_firing
):
    cart = kf_incident["cart"]
    glaze = kf_incident["glaze"]
    firing = kf_firing(cart["id"], glaze["id"], "F-KF06-RACE-INPROC")
    bind = kf_client.post(
        f"/api/glazes/{glaze['id']}/bind",
        headers=kf_headers,
        json={"cart_id": cart["id"], "firing_id": firing["id"]},
    )
    assert bind.status_code == 200, bind.text

    rows = [{"sagger_code": "SG-方12", "tier": 1, "piece_count": 4}]
    # 窑长先持锁，司炉随后争用 -> 落败
    win = _acquire(kf_client, kf_headers)
    assert win.status_code == 200, win.text
    lose = _acquire(kf_client, kf_headers, actor_headers=kf_headers_firer)
    assert lose.status_code == 409, lose.text

    ok = _confirm(kf_client, kf_headers, cart["id"], glaze["id"], firing["id"], rows)
    assert ok.status_code == 200, ok.text

    # 落败方即使拿到“绑定点亮”也不能写正式装窑位
    denied = _confirm(
        kf_client, kf_headers_firer, cart["id"], glaze["id"], firing["id"], rows
    )
    assert denied.status_code == 409, denied.text
    assert "未持锁" in denied.json()["detail"]

    traces = kf_client.get("/api/locks", headers=kf_headers).json()["traces"]
    assert any(
        t["lock_key"] == "釉料装窑互斥" and t["actor"] == "firer" and t["result"] == "lost"
        for t in traces
    )
    # 正式装窑行只来自胜者那一次，不是两路双写
    lines = kf_client.get(
        "/api/loading", headers=kf_headers, params={"cart_id": cart["id"]}
    ).json()["items"]
    assert len(lines) == len(rows)


def test_race_script_across_clients_reports_single_winner():
    """并发双请求脚本：两个独立进程抢同一把「釉料装窑互斥」。"""
    script = ROOT / "scripts" / "race_kf_f06_glaze.py"
    assert script.exists()
    proc = subprocess.run(
        [sys.executable, "-I", str(script), "--tag", "pytest-invocation"],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=str(ROOT),
    )
    assert proc.returncode in (0, 1), proc.stderr
    report = json.loads(proc.stdout.strip().splitlines()[-1])
    assert report["lock_key"] == "釉料装窑互斥"
    assert report["winners"] == 1, report
    assert report["formal_writes_from_loser"] == 0, report
    assert report["loser_traces"] >= 1, report

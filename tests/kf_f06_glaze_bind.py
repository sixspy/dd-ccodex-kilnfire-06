from __future__ import annotations

"""kilnfire-06 甲路径：绑定校验与正式装窑同事务。

失败测甲：未绑定仍插入 formal 装窑行 -> 红灯。
钉死甲路径：未绑定（或窑次戳错位）时正式装窑表零新行；绑定校验与正式行同一事务提交。
"""

import pytest


def _formal_rows(client, headers, cart_id):
    return client.get("/api/loading", headers=headers, params={"cart_id": cart_id}).json()["items"]


def _acquire(client, headers, lock_key="釉料装窑互斥"):
    return client.post("/api/locks/acquire", headers=headers, json={"lock_key": lock_key, "ttl_seconds": 180})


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


def test_unbound_glaze_formal_confirm_inserts_no_loading_rows(
    kf_client, kf_headers, kf_incident, kf_firing
):
    cart = kf_incident["cart"]
    glaze = kf_incident["glaze"]
    firing = kf_firing(cart["id"], glaze["id"], "F-KF06-JIA-UNBOUND")

    assert _acquire(kf_client, kf_headers).status_code == 200

    r = _confirm(
        kf_client,
        kf_headers,
        cart["id"],
        glaze["id"],
        firing["id"],
        [{"sagger_code": "SG-方12", "tier": 1, "piece_count": 4}],
    )
    assert r.status_code == 409, r.text
    assert "釉料未绑定" in r.json()["detail"]

    # 甲路径定死：正式装窑表不得新增任何行
    assert _formal_rows(kf_client, kf_headers, cart["id"]) == []
    # 也不得偷偷补一条绑定记录来给正式行背书
    bindings = kf_client.get("/api/glazes/bindings", headers=kf_headers).json()["items"]
    assert [b for b in bindings if b["cart_id"] == cart["id"]] == []


def test_bound_confirm_writes_rows_and_cross_reads_glaze_batch(
    kf_client, kf_headers, kf_incident, kf_firing
):
    cart = kf_incident["cart"]
    glaze = kf_incident["glaze"]
    firing = kf_firing(cart["id"], glaze["id"], "F-KF06-JIA-BOUND")

    bind = kf_client.post(
        f"/api/glazes/{glaze['id']}/bind",
        headers=kf_headers,
        json={"cart_id": cart["id"], "firing_id": firing["id"]},
    )
    assert bind.status_code == 200, bind.text
    assert _acquire(kf_client, kf_headers).status_code == 200

    rows = [
        {"sagger_code": "SG-方12", "tier": 1, "piece_count": 4},
        {"sagger_code": "SG-方15", "tier": 2, "piece_count": 6},
    ]
    r = _confirm(kf_client, kf_headers, cart["id"], glaze["id"], firing["id"], rows)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["line_count"] == 2
    assert body["glaze_batch_no"] == glaze["batch_no"]
    assert body["run_no"] == firing["run_no"]

    lines = _formal_rows(kf_client, kf_headers, cart["id"])
    assert len(lines) == 2
    # 缝针：釉批号与装窑行分册对读（load 行须能回指同一窑批/窑次戳）
    for line in lines:
        assert line["glaze_batch_id"] == glaze["id"]
        assert line["firing_id"] == firing["id"]

    audit = kf_client.get("/api/audit?limit=200", headers=kf_headers).json()["items"]
    assert any(a["action"] == "load.formal.confirm" and a["entity"] == f"cart:{cart['id']}" for a in audit)


def test_confirm_is_atomic_when_row_validation_fails(
    kf_client, kf_headers, kf_incident, kf_firing
):
    cart = kf_incident["cart"]
    glaze = kf_incident["glaze"]
    firing = kf_firing(cart["id"], glaze["id"], "F-KF06-JIA-ATOMIC")
    assert kf_client.post(
        f"/api/glazes/{glaze['id']}/bind",
        headers=kf_headers,
        json={"cart_id": cart["id"], "firing_id": firing["id"]},
    ).status_code == 200
    assert _acquire(kf_client, kf_headers).status_code == 200

    # 层位超过窑车层数：任一行非法则整笔拒绝，前面的合法行也不得先落库
    rows = [
        {"sagger_code": "SG-方12", "tier": 1, "piece_count": 4},
        {"sagger_code": "SG-方12", "tier": 9, "piece_count": 4},
    ]
    r = _confirm(kf_client, kf_headers, cart["id"], glaze["id"], firing["id"], rows)
    assert r.status_code == 400, r.text
    assert _formal_rows(kf_client, kf_headers, cart["id"]) == []


def test_glaze_batch_and_loading_row_mismatch_blocked(
    kf_client, kf_headers, kf_incident, kf_firing
):
    cart = kf_incident["cart"]
    glaze = kf_incident["glaze"]
    stamp_a = kf_firing(cart["id"], glaze["id"], "F-KF06-JIA-STAMP-A")
    stamp_b = kf_firing(cart["id"], glaze["id"], "F-KF06-JIA-STAMP-B")

    assert kf_client.post(
        f"/api/glazes/{glaze['id']}/bind",
        headers=kf_headers,
        json={"cart_id": cart["id"], "firing_id": stamp_a["id"]},
    ).status_code == 200
    assert _acquire(kf_client, kf_headers).status_code == 200

    # 绑定戳 A，装窑行却拿戳 B：只改窑车页提示不算，服务端必须拒绝错位
    r = _confirm(
        kf_client,
        kf_headers,
        cart["id"],
        glaze["id"],
        stamp_b["id"],
        [{"sagger_code": "SG-方12", "tier": 1, "piece_count": 4}],
    )
    assert r.status_code == 409, r.text
    assert "错位" in r.json()["detail"]
    assert _formal_rows(kf_client, kf_headers, cart["id"]) == []


def test_p6_pressure_over_110_rows_is_all_or_nothing(
    kf_client, kf_headers, kf_incident, kf_firing
):
    """P6 压迫目标大于 110：111 行整笔同事务，末行非法时零新行。"""
    cart = kf_incident["cart"]
    glaze = kf_incident["glaze"]
    firing = kf_firing(cart["id"], glaze["id"], "F-KF06-P6-PRESSURE")
    assert kf_client.post(
        f"/api/glazes/{glaze['id']}/bind",
        headers=kf_headers,
        json={"cart_id": cart["id"], "firing_id": firing["id"]},
    ).status_code == 200
    assert _acquire(kf_client, kf_headers).status_code == 200

    total = 111  # > 110
    good_rows = [
        {"sagger_code": f"SG-P6-{i:03d}", "tier": 1, "piece_count": 1}
        for i in range(total)
    ]
    ok = _confirm(kf_client, kf_headers, cart["id"], glaze["id"], firing["id"], good_rows)
    assert ok.status_code == 200, ok.text
    assert ok.json()["line_count"] == total
    assert len(_formal_rows(kf_client, kf_headers, cart["id"])) == total

    # 压迫场景下末行层位越过窑车层数（6 层）：整笔回滚，不得出现半写
    bad_rows = good_rows + [{"sagger_code": "SG-P6-BAD", "tier": 7, "piece_count": 1}]
    bad = _confirm(kf_client, kf_headers, cart["id"], glaze["id"], firing["id"], bad_rows)
    assert bad.status_code == 400, bad.text
    assert len(_formal_rows(kf_client, kf_headers, cart["id"])) == total

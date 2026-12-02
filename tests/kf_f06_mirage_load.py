from __future__ import annotations

"""kilnfire-06 乙路径观测面：窑车装窑页不得把未绑定映成可确认假绿。

失败测乙：窑车装窑页对未绑定釉料返回可确认 -> 红灯。
判读只认绑定记录，不认窑车占用状态/页面提示。
"""


def _readiness(client, headers, cart_id, glaze_id, firing_id=None):
    params = {"glaze_batch_id": glaze_id}
    if firing_id is not None:
        params["firing_id"] = firing_id
    return client.get(f"/api/carts/{cart_id}/load-readiness", headers=headers, params=params)


def _acquire(client, headers, lock_key="釉料装窑互斥"):
    return client.post("/api/locks/acquire", headers=headers, json={"lock_key": lock_key, "ttl_seconds": 180})


def test_cart_page_status_loaded_is_not_binding_proof(kf_client, kf_headers, kf_incident, kf_firing):
    cart = kf_incident["cart"]
    glaze = kf_incident["glaze"]

    # 窑车页先“占用”，状态显示 loaded —— 这是页面提示，不是绑定完成记录
    occupied = kf_client.post(f"/api/carts/{cart['id']}/occupy", headers=kf_headers, json={})
    assert occupied.status_code in (200, 409)
    firing = kf_firing(cart["id"], glaze["id"], "F-KF06-YI-HINT")
    carts = kf_client.get("/api/carts", headers=kf_headers).json()["items"]
    assert next(c for c in carts if c["id"] == cart["id"])["status"] == "loaded"

    r = _readiness(kf_client, kf_headers, cart["id"], glaze["id"], firing["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["scanned"] is False
    assert body["can_confirm"] is False
    assert "未绑定" in body["reason"]


def test_unbound_confirm_button_ready_but_zero_formal_rows(kf_client, kf_headers, kf_incident, kf_firing):
    cart = kf_incident["cart"]
    glaze = kf_incident["glaze"]
    firing = kf_firing(cart["id"], glaze["id"], "F-KF06-YI-ZERO")
    assert _acquire(kf_client, kf_headers).status_code == 200

    # 即便调用方在请求体里塞“回执/已绑定”字样，也不得把确认钮点亮
    r = kf_client.post(
        f"/api/carts/{cart['id']}/confirm-load",
        headers=kf_headers,
        json={
            "glaze_batch_id": glaze["id"],
            "firing_id": firing["id"],
            "rows": [{"sagger_code": "SG-方12", "tier": 1, "piece_count": 4}],
            "lock_key": "釉料装窑互斥",
            "mode": "formal",
            "bound": True,
            "binding_receipt": "stub-receipt",
            "kiln_stamp": "stub",
        },
    )
    assert r.status_code == 409, r.text
    assert "釉料未绑定" in r.json()["detail"]
    assert kf_client.get(
        "/api/loading", headers=kf_headers, params={"cart_id": cart["id"]}
    ).json()["items"] == []


def test_binding_record_drives_scan_status_not_page_hint(
    kf_client, kf_headers, kf_incident, kf_firing
):
    cart = kf_incident["cart"]
    glaze = kf_incident["glaze"]
    firing = kf_firing(cart["id"], glaze["id"], "F-KF06-YI-RECORD")

    bind = kf_client.post(
        f"/api/glazes/{glaze['id']}/bind",
        headers=kf_headers,
        json={"cart_id": cart["id"], "firing_id": firing["id"]},
    )
    assert bind.status_code == 200, bind.text

    status = kf_client.get(
        f"/api/glazes/{glaze['id']}/bind-status",
        headers=kf_headers,
        params={"cart_id": cart["id"]},
    ).json()
    assert status["scanned"] is True
    assert status["binding"]["firing_id"] == firing["id"]

    # 绑定审计记录必须真实落库，可含釉批号与窑次戳
    bindings = kf_client.get("/api/glazes/bindings", headers=kf_headers).json()["items"]
    row = next(b for b in bindings if b["cart_id"] == cart["id"] and b["glaze_batch_id"] == glaze["id"])
    assert row["batch_no"] == glaze["batch_no"]
    assert row["run_no"] == firing["run_no"]

    audit = kf_client.get("/api/audit?limit=200", headers=kf_headers).json()["items"]
    assert any(a["action"] == "glaze.bind" for a in audit)

    # 放开车位也不改变绑定事实；确认钮只认绑定记录
    assert kf_client.post(f"/api/carts/{cart['id']}/release", headers=kf_headers, json={}).status_code == 200
    ready = _readiness(kf_client, kf_headers, cart["id"], glaze["id"], firing["id"]).json()
    assert ready["scanned"] is True
    assert ready["can_confirm"] is True


def test_empty_stub_receipt_cannot_stand_in_for_kiln_stamp(
    kf_client, kf_headers, kf_incident, kf_firing
):
    cart = kf_incident["cart"]
    glaze = kf_incident["glaze"]
    firing = kf_firing(cart["id"], glaze["id"], "F-KF06-YI-STUB")
    assert _acquire(kf_client, kf_headers).status_code == 200

    # 厚验 6：空桩回执不得顶正式窑次戳再签字
    kf_client.post("/api/stubs/thermo", headers=kf_headers, json={"connected": False, "last_temp_c": None})
    r = kf_client.post(
        f"/api/carts/{cart['id']}/confirm-load",
        headers=kf_headers,
        json={
            "glaze_batch_id": glaze["id"],
            "firing_id": firing["id"],
            "rows": [{"sagger_code": "SG-方12", "tier": 1, "piece_count": 4}],
            "lock_key": "釉料装窑互斥",
            "mode": "formal",
            "receipt": {"source": "thermo_stub", "connected": False},
        },
    )
    assert r.status_code == 409, r.text
    assert "釉料未绑定" in r.json()["detail"]
    assert kf_client.get(
        "/api/loading", headers=kf_headers, params={"cart_id": cart["id"]}
    ).json()["items"] == []
    # 空桩回执也不得生成窑次戳/绑定记录
    bindings = kf_client.get("/api/glazes/bindings", headers=kf_headers).json()["items"]
    assert [b for b in bindings if b["cart_id"] == cart["id"]] == []

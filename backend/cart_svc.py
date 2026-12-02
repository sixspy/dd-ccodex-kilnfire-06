"""窑车装窑编组与正式装窑确认。

正式装窑确认口径（甲路径）：釉料绑定校验与正式装窑行同一事务，
未绑定或窑次戳错位时正式装窑表零新行；争用「釉料装窑互斥」的落败方
只记争用痕，禁写正式装窑位。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend import auth, db, glaze_svc, loading_svc, locks_svc

router = APIRouter(prefix="/api/carts", tags=["carts"])

GLAZE_LOAD_LOCK = "釉料装窑互斥"


class CartIn(BaseModel):
    code: str
    shelf_tiers: int = Field(ge=1, le=12)


class LoadRowIn(BaseModel):
    sagger_code: str
    tier: int = Field(ge=1, le=20)
    piece_count: int = Field(gt=0, le=500)


class ConfirmLoadIn(BaseModel):
    glaze_batch_id: int
    firing_id: int
    rows: list[LoadRowIn]
    lock_key: str = GLAZE_LOAD_LOCK
    mode: str = "formal"


@router.get("")
def list_carts(_user=Depends(auth.current_user)):
    conn = db.connect()
    try:
        return {"items": db.rows(conn, "SELECT * FROM carts ORDER BY code")}
    finally:
        conn.close()


@router.get("/{cart_id}/load-readiness")
def load_readiness(
    cart_id: int,
    glaze_batch_id: int,
    firing_id: int | None = None,
    _user=Depends(auth.current_user),
):
    """窑车装窑页的确认钮判读：只认绑定记录，不认窑车占用状态/页面提示。"""
    conn = db.connect()
    try:
        cart = db.one(conn, "SELECT * FROM carts WHERE id=?", (cart_id,))
        if not cart:
            raise HTTPException(status_code=404, detail="窑车不存在")
        binding = glaze_svc.find_binding(conn, glaze_batch_id, cart_id)
        if binding is None:
            return {
                "cart_id": cart_id,
                "glaze_batch_id": glaze_batch_id,
                "scanned": False,
                "can_confirm": False,
                "reason": "釉料未绑定：请先扫入釉批号建立绑定记录",
                "binding": None,
            }
        if firing_id is not None and int(binding["firing_id"]) != int(firing_id):
            return {
                "cart_id": cart_id,
                "glaze_batch_id": glaze_batch_id,
                "scanned": True,
                "can_confirm": False,
                "reason": "釉批号与装窑行窑次戳错位，禁止确认装窑",
                "binding": binding,
            }
        return {
            "cart_id": cart_id,
            "glaze_batch_id": glaze_batch_id,
            "scanned": True,
            "can_confirm": True,
            "reason": "釉料已绑定",
            "binding": binding,
        }
    finally:
        conn.close()


@router.post("/{cart_id}/confirm-load")
def confirm_load(cart_id: int, body: ConfirmLoadIn, user=Depends(auth.current_user)):
    """甲路径：持锁 + 绑定校验 + 正式装窑行同一事务提交。"""
    if body.mode != "formal":
        raise HTTPException(status_code=400, detail="本轮只钉甲路径，禁止影子半写")
    if not body.rows:
        raise HTTPException(status_code=400, detail="装窑明细为空")
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        loading_svc.ensure_tables(conn)
        locks_svc.require_holder(conn, body.lock_key, user["username"])

        cart = db.one(conn, "SELECT * FROM carts WHERE id=?", (cart_id,))
        if not cart:
            raise HTTPException(status_code=404, detail="窑车不存在")
        firing = db.one(conn, "SELECT * FROM firings WHERE id=?", (body.firing_id,))
        if not firing:
            raise HTTPException(status_code=404, detail="窑次不存在")
        if int(firing["cart_id"]) != int(cart_id):
            raise HTTPException(status_code=409, detail="窑次与窑车错位，禁止确认装窑")

        # 跨表联查：釉料边（绑定记录）与装窑主表（窑次戳）对齐
        binding = glaze_svc.require_binding(conn, body.glaze_batch_id, cart_id, body.firing_id)
        glaze = db.one(conn, "SELECT * FROM glaze_batches WHERE id=?", (body.glaze_batch_id,))
        if not glaze or glaze["status"] != "open":
            raise HTTPException(status_code=409, detail="釉料批次不可用，禁止确认装窑")

        normalized: list[dict] = []
        for row in body.rows:
            if not row.sagger_code.strip():
                raise HTTPException(status_code=400, detail="匣钵编号不能为空")
            if row.tier > cart["shelf_tiers"]:
                raise HTTPException(status_code=400, detail="层位超过窑车层数")
            normalized.append(
                {
                    "sagger_code": row.sagger_code.strip(),
                    "tier": row.tier,
                    "piece_count": row.piece_count,
                }
            )

        # 全部校验通过后才写正式装窑行；任何异常在 commit 前都不落库
        for item in normalized:
            conn.execute(
                """
                INSERT INTO loading_lines(cart_id, firing_id, glaze_batch_id, sagger_code, tier, piece_count, created_at)
                VALUES (?,?,?,?,?,?,?)
                ON CONFLICT DO NOTHING
                """,
                (
                    cart_id,
                    body.firing_id,
                    body.glaze_batch_id,
                    item["sagger_code"],
                    item["tier"],
                    item["piece_count"],
                    firing["created_at"],
                ),
            )
        conn.execute("UPDATE carts SET status='loaded' WHERE id=?", (cart_id,))
        db.audit(
            conn,
            user["username"],
            "load.formal.confirm",
            f"cart:{cart_id}",
            {
                "glaze_batch_id": body.glaze_batch_id,
                "batch_no": binding["batch_no"],
                "firing_id": body.firing_id,
                "run_no": firing["run_no"],
                "rows": normalized,
                "lock_key": body.lock_key,
            },
        )
        conn.commit()
        return {
            "cart_id": cart_id,
            "glaze_batch_id": body.glaze_batch_id,
            "glaze_batch_no": binding["batch_no"],
            "firing_id": body.firing_id,
            "run_no": firing["run_no"],
            "line_count": len(normalized),
        }
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.post("")
def create_cart(body: CartIn, user=Depends(auth.current_user)):
    conn = db.connect()
    try:
        cur = conn.execute(
            "INSERT INTO carts(code, shelf_tiers, status) VALUES (?,?,?)",
            (body.code, body.shelf_tiers, "idle"),
        )
        cid = cur.lastrowid
        db.audit(conn, user["username"], "cart.create", f"cart:{cid}", body.model_dump())
        conn.commit()
        return db.one(conn, "SELECT * FROM carts WHERE id=?", (cid,))
    finally:
        conn.close()


@router.post("/{cart_id}/occupy")
def occupy(cart_id: int, user=Depends(auth.current_user)):
    conn = db.connect()
    try:
        row = db.one(conn, "SELECT * FROM carts WHERE id=?", (cart_id,))
        if not row:
            raise HTTPException(status_code=404, detail="窑车不存在")
        if row["status"] == "loaded":
            raise HTTPException(status_code=409, detail="窑车已装窑")
        conn.execute("UPDATE carts SET status='loaded' WHERE id=?", (cart_id,))
        db.audit(conn, user["username"], "cart.occupy", f"cart:{cart_id}", {})
        conn.commit()
        return db.one(conn, "SELECT * FROM carts WHERE id=?", (cart_id,))
    finally:
        conn.close()


@router.post("/{cart_id}/release")
def release(cart_id: int, user=Depends(auth.current_user)):
    conn = db.connect()
    try:
        conn.execute("UPDATE carts SET status='idle' WHERE id=?", (cart_id,))
        db.audit(conn, user["username"], "cart.release", f"cart:{cart_id}", {})
        conn.commit()
        return db.one(conn, "SELECT * FROM carts WHERE id=?", (cart_id,))
    finally:
        conn.close()

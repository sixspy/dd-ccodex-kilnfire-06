"""釉料批次与窑车装窑绑定。

釉批号必须先扫入窑车编组并落绑定记录（含窑次戳 run_no），
之后正式装窑确认才有写正式装窑行的资格。页面上的“已占用/可确认”提示
不能代替绑定记录。
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend import auth, db

router = APIRouter(prefix="/api/glazes", tags=["glazes"])


class GlazeIn(BaseModel):
    batch_no: str
    formula: str
    note: str = ""


class BindIn(BaseModel):
    cart_id: int
    firing_id: int


def bindings(conn) -> list[dict]:
    return db.rows(
        conn,
        """
        SELECT b.*, g.status AS glaze_status, c.code AS cart_code
        FROM glaze_bindings b
        JOIN glaze_batches g ON g.id=b.glaze_batch_id
        JOIN carts c ON c.id=b.cart_id
        ORDER BY b.id DESC
        """,
    )


def find_binding(conn, glaze_batch_id: int, cart_id: int) -> dict | None:
    return db.one(
        conn,
        "SELECT * FROM glaze_bindings WHERE glaze_batch_id=? AND cart_id=?",
        (glaze_batch_id, cart_id),
    )


def require_binding(conn, glaze_batch_id: int, cart_id: int, firing_id: int | None = None) -> dict:
    """确认装窑的唯一资格来源：绑定记录。缺失或窑次戳错位一律拒绝。

    窑次戳三处联查之一：绑定册里的 run_no 必须与窑次主表一致，
    空桩回执不得冒充正式窑次戳。
    """
    binding = find_binding(conn, glaze_batch_id, cart_id)
    if not binding:
        raise HTTPException(status_code=409, detail="釉料未绑定，禁止确认装窑")
    if firing_id is not None and int(binding["firing_id"]) != int(firing_id):
        raise HTTPException(
            status_code=409,
            detail="釉批号与装窑行窑次戳错位，禁止确认装窑",
        )
    firing = db.one(conn, "SELECT * FROM firings WHERE id=?", (int(binding["firing_id"]),))
    if not firing:
        raise HTTPException(status_code=409, detail="绑定窑次戳为空桩，禁止确认装窑")
    if not firing["run_no"] or firing["run_no"] != binding["run_no"]:
        raise HTTPException(status_code=409, detail="绑定窑次戳与窑次主表不一致，禁止确认装窑")
    return binding


@router.get("")
def list_glazes(_user=Depends(auth.current_user)):
    conn = db.connect()
    try:
        return {"items": db.rows(conn, "SELECT * FROM glaze_batches ORDER BY id DESC")}
    finally:
        conn.close()


@router.get("/bindings")
def list_bindings(_user=Depends(auth.current_user)):
    conn = db.connect()
    try:
        return {"items": bindings(conn)}
    finally:
        conn.close()


@router.post("")
def create_glaze(body: GlazeIn, user=Depends(auth.current_user)):
    conn = db.connect()
    try:
        cur = conn.execute(
            "INSERT INTO glaze_batches(batch_no, formula, status, note) VALUES (?,?,?,?)",
            (body.batch_no, body.formula, "open", body.note),
        )
        gid = cur.lastrowid
        db.audit(conn, user["username"], "glaze.create", f"glaze:{gid}", body.model_dump())
        conn.commit()
        return db.one(conn, "SELECT * FROM glaze_batches WHERE id=?", (gid,))
    finally:
        conn.close()


@router.post("/{glaze_id}/bind")
def bind_glaze(glaze_id: int, body: BindIn, user=Depends(auth.current_user)):
    """扫入釉批号到窑车编组：写绑定记录并钉死窑次戳。"""
    conn = db.connect()
    try:
        glaze = db.one(conn, "SELECT * FROM glaze_batches WHERE id=?", (glaze_id,))
        if not glaze:
            raise HTTPException(status_code=404, detail="釉料批次不存在")
        if glaze["status"] != "open":
            raise HTTPException(status_code=400, detail="釉料批次已关闭，禁止新绑定")
        cart = db.one(conn, "SELECT * FROM carts WHERE id=?", (body.cart_id,))
        if not cart:
            raise HTTPException(status_code=404, detail="窑车不存在")
        firing = db.one(conn, "SELECT * FROM firings WHERE id=?", (body.firing_id,))
        if not firing:
            raise HTTPException(status_code=404, detail="窑次不存在")
        if int(firing["cart_id"]) != int(body.cart_id):
            raise HTTPException(status_code=400, detail="窑次与窑车不匹配")
        if firing["glaze_batch_id"] is not None and int(firing["glaze_batch_id"]) != int(glaze_id):
            raise HTTPException(status_code=400, detail="窑次釉批与绑定釉批不一致")

        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """
            INSERT INTO glaze_bindings(glaze_batch_id, cart_id, firing_id, batch_no, run_no, bound_by, bound_at)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(cart_id, glaze_batch_id) DO UPDATE SET
              firing_id=excluded.firing_id,
              batch_no=excluded.batch_no,
              run_no=excluded.run_no,
              bound_by=excluded.bound_by,
              bound_at=excluded.bound_at
            """,
            (
                glaze_id,
                body.cart_id,
                body.firing_id,
                glaze["batch_no"],
                firing["run_no"],
                user["username"],
                now,
            ),
        )
        db.audit(
            conn,
            user["username"],
            "glaze.bind",
            f"cart:{body.cart_id}",
            {
                "glaze_batch_id": glaze_id,
                "batch_no": glaze["batch_no"],
                "firing_id": body.firing_id,
                "run_no": firing["run_no"],
            },
        )
        conn.commit()
        return find_binding(conn, glaze_id, body.cart_id)
    finally:
        conn.close()


@router.get("/{glaze_id}/bind-status")
def bind_status(glaze_id: int, cart_id: int, _user=Depends(auth.current_user)):
    """釉批二维码是否已扫入该窑车：只认绑定记录，不认页面提示。"""
    conn = db.connect()
    try:
        glaze = db.one(conn, "SELECT * FROM glaze_batches WHERE id=?", (glaze_id,))
        if not glaze:
            raise HTTPException(status_code=404, detail="釉料批次不存在")
        binding = find_binding(conn, glaze_id, cart_id)
        return {
            "glaze_batch_id": glaze_id,
            "cart_id": cart_id,
            "batch_no": glaze["batch_no"],
            "scanned": binding is not None,
            "binding": binding,
        }
    finally:
        conn.close()


@router.post("/{glaze_id}/close")
def close_glaze(glaze_id: int, user=Depends(auth.current_user)):
    conn = db.connect()
    try:
        row = db.one(conn, "SELECT * FROM glaze_batches WHERE id=?", (glaze_id,))
        if not row:
            raise HTTPException(status_code=404, detail="釉料批次不存在")
        conn.execute("UPDATE glaze_batches SET status='closed' WHERE id=?", (glaze_id,))
        db.audit(conn, user["username"], "glaze.close", f"glaze:{glaze_id}", {})
        conn.commit()
        return db.one(conn, "SELECT * FROM glaze_batches WHERE id=?", (glaze_id,))
    finally:
        conn.close()

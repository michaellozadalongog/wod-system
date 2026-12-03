"""AI Stripe setup.

1. Ergo reads the business's services and drafts a payment catalog (one-time, deposit, monthly).
   It only uses prices the owner gave; anything missing is left blank for the owner to fill.
2. The owner reviews, then one click creates Stripe products, prices and Payment Links.
3. Pay buttons appear on the website; a signed Stripe webhook records every payment in the ledger.
4. West Oahu Digital's own retainers: monthly subscription links per client on WOD's Stripe account.

Each business uses ITS OWN Stripe account (money goes straight to them). Use a restricted key with
only Products, Prices, Payment Links write + Checkout Sessions read.
"""
import hashlib
import hmac
import json
import os
import time
import urllib.parse
import urllib.request

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

import db
import ergo

router = APIRouter()
MOCK = os.getenv("ERGO_MOCK", "0") == "1"
WOD_STRIPE_KEY = os.getenv("STRIPE_SECRET_KEY", "")          # WOD's own account (retainers)
WOD_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")

db.conn().executescript("""
CREATE TABLE IF NOT EXISTS stripe_items(
  id INTEGER PRIMARY KEY, client_id INTEGER, name TEXT, description TEXT, amount_cents INTEGER,
  kind TEXT DEFAULT 'one_time', product_id TEXT, price_id TEXT, payment_link TEXT DEFAULT '', payment_link_id TEXT,
  show_on_site INTEGER DEFAULT 1, status TEXT DEFAULT 'draft', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS stripe_events(id TEXT PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP);
""")
_cols = {r["name"] for r in db.rows("PRAGMA table_info(clients)")}
for col in ("stripe_key", "stripe_webhook_secret", "wod_retainer_link"):
    if col not in _cols:
        db.run(f"ALTER TABLE clients ADD COLUMN {col} TEXT")


def admin_dep(request: Request):
    from app import admin
    admin(request.headers.get("authorization", ""))


def stripe(key, path, data=None):
    if MOCK:
        fake = "plink_" if "payment_links" in path else "prod_" if "products" in path else "price_"
        out = {"id": fake + hashlib.md5(json.dumps(data or {}, sort_keys=True).encode()).hexdigest()[:10]}
        if "payment_links" in path:
            out["url"] = "https://buy.stripe.com/test_" + out["id"][-8:]
        return out
    if not key:
        raise HTTPException(400, "Add this business's Stripe secret key in Payments → Settings")

    def flat(d, pre=""):
        items = []
        for k, v in d.items():
            kk = f"{pre}[{k}]" if pre else k
            if isinstance(v, dict):
                items += flat(v, kk)
            elif isinstance(v, list):
                for i, x in enumerate(v):
                    items += flat(x, f"{kk}[{i}]") if isinstance(x, dict) else [(f"{kk}[{i}]", x)]
            else:
                items.append((kk, v))
        return items
    body = urllib.parse.urlencode(flat(data or {})).encode() if data is not None else None
    req = urllib.request.Request("https://api.stripe.com/v1/" + path, data=body,
                                 headers={"Authorization": f"Bearer {key}", "Stripe-Version": "2024-06-20"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        msg = json.loads(e.read() or b"{}").get("error", {}).get("message", str(e.code))
        raise HTTPException(502, f"Stripe: {msg}")


def client(cid):
    c = db.row("SELECT * FROM clients WHERE id=?", (cid,))
    if not c:
        raise HTTPException(404)
    return c


# ---------- AI catalog draft ----------
class DraftReq(BaseModel):
    notes: str = Field("", description="Prices, deposits, packages the owner told you")


@router.post("/api/clients/{cid}/stripe/draft", dependencies=[Depends(admin_dep)])
def draft_catalog(cid: int, d: DraftReq):
    from app import profile
    c = client(cid)
    raw = ergo.once(
        "You set up online payments for small local businesses. Use ONLY prices stated in the business info or "
        "owner notes. If a price isn't stated, set price_usd to null; never guess. Suggest a deposit item when "
        "bookings would benefit (e.g. catering, large jobs), and a monthly plan only if the business does recurring work.",
        f"{profile(c)}\nOwner notes: {d.notes or 'none'}\nReply with ONLY a JSON array: "
        '[{"name":"...","description":"under 120 chars","price_usd":25.0 or null,"kind":"one_time|deposit|monthly","why":"..."}]',
        max_tokens=1500, temperature=0.3)
    try:
        items = json.loads(raw[raw.index("["): raw.rindex("]") + 1])
    except ValueError:
        items = [{"name": s.strip(), "description": "", "price_usd": None, "kind": "one_time"}
                 for s in (c["services"] or "Service").split(",") if s.strip()][:8]
    made = []
    for it in items[:12]:
        kind = it.get("kind") if it.get("kind") in ("one_time", "deposit", "monthly") else "one_time"
        cents = round(float(it["price_usd"]) * 100) if isinstance(it.get("price_usd"), (int, float)) else None
        made.append(db.run("INSERT INTO stripe_items(client_id,name,description,amount_cents,kind) VALUES(?,?,?,?,?)",
                           (cid, str(it.get("name", ""))[:80], str(it.get("description", ""))[:200], cents, kind)))
    return list_items(cid)


@router.get("/api/clients/{cid}/stripe/items", dependencies=[Depends(admin_dep)])
def list_items(cid: int):
    return db.rows("SELECT * FROM stripe_items WHERE client_id=? ORDER BY id", (cid,))


class ItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = ""
    amount_cents: int | None = Field(None, ge=50)
    kind: str = Field("one_time", pattern="^(one_time|deposit|monthly)$")
    show_on_site: int = 1


@router.post("/api/clients/{cid}/stripe/items", dependencies=[Depends(admin_dep)])
def add_item(cid: int, it: ItemIn):
    db.run("INSERT INTO stripe_items(client_id,name,description,amount_cents,kind,show_on_site) VALUES(?,?,?,?,?,?)",
           (cid, it.name, it.description, it.amount_cents, it.kind, it.show_on_site))
    return list_items(cid)


@router.put("/api/stripe/items/{iid}", dependencies=[Depends(admin_dep)])
def edit_item(iid: int, it: ItemIn):
    row = db.row("SELECT * FROM stripe_items WHERE id=?", (iid,))
    if row and row["status"] == "live" and (it.amount_cents != row["amount_cents"] or it.kind != row["kind"]):
        raise HTTPException(400, "Price is live in Stripe. Delete it and make a new one to change the amount")
    db.run("UPDATE stripe_items SET name=?,description=?,amount_cents=?,kind=?,show_on_site=? WHERE id=?",
           (it.name, it.description, it.amount_cents, it.kind, it.show_on_site, iid))
    return db.row("SELECT * FROM stripe_items WHERE id=?", (iid,))


@router.delete("/api/stripe/items/{iid}", dependencies=[Depends(admin_dep)])
def delete_item(iid: int):
    row = db.row("SELECT s.*, c.stripe_key FROM stripe_items s JOIN clients c ON c.id=s.client_id WHERE s.id=?", (iid,))
    if row and row["payment_link"] and not MOCK:
        if row.get("payment_link_id"):
            stripe(row["stripe_key"], f"payment_links/{row['payment_link_id']}", {"active": "false"})
    db.run("DELETE FROM stripe_items WHERE id=?", (iid,))
    return {"ok": True}


@router.post("/api/clients/{cid}/stripe/create", dependencies=[Depends(admin_dep)])
def create_in_stripe(cid: int):
    """Creates every approved draft item in the business's Stripe account."""
    c = client(cid)
    key = c.get("stripe_key")
    done, skipped = [], []
    for it in db.rows("SELECT * FROM stripe_items WHERE client_id=? AND status='draft'", (cid,)):
        if not it["amount_cents"]:
            skipped.append(f"{it['name']} (needs a price)")
            continue
        prod = stripe(key, "products", {"name": it["name"], "description": it["description"] or it["name"],
                                        "metadata": {"wod_item": it["id"], "wod_client": cid}})
        price_data = {"product": prod["id"], "currency": "usd", "unit_amount": it["amount_cents"]}
        if it["kind"] == "monthly":
            price_data["recurring"] = {"interval": "month"}
        price = stripe(key, "prices", price_data)
        link = stripe(key, "payment_links", {
            "line_items": [{"price": price["id"], "quantity": 1}],
            "phone_number_collection": {"enabled": "true"},
            "metadata": {"wod_item": it["id"], "wod_client": cid}})
        db.run("UPDATE stripe_items SET product_id=?, price_id=?, payment_link=?, payment_link_id=?, status='live' WHERE id=?",
               (prod["id"], price["id"], link["url"], link["id"], it["id"]))
        done.append(it["name"])
    db.audit("stripe.create", {"client": cid, "created": len(done)})
    return {"created": done, "skipped": skipped, "items": list_items(cid)}


# ---------- WOD's own retainer billing ----------
@router.post("/api/clients/{cid}/stripe/retainer-link", dependencies=[Depends(admin_dep)])
def retainer_link(cid: int):
    c = client(cid)
    if not c["monthly_fee"]:
        raise HTTPException(400, "Set this client's monthly fee first")
    if not (WOD_STRIPE_KEY or MOCK):
        raise HTTPException(400, "Set STRIPE_SECRET_KEY (West Oahu Digital's account) in .env")
    prod = stripe(WOD_STRIPE_KEY, "products", {"name": f"West Oahu Digital: {c['name']} monthly plan"})
    price = stripe(WOD_STRIPE_KEY, "prices", {"product": prod["id"], "currency": "usd",
                                              "unit_amount": round(c["monthly_fee"] * 100), "recurring": {"interval": "month"}})
    link = stripe(WOD_STRIPE_KEY, "payment_links", {"line_items": [{"price": price["id"], "quantity": 1}],
                                                    "metadata": {"wod_retainer": cid}})
    db.run("UPDATE clients SET wod_retainer_link=? WHERE id=?", (link["url"], cid))
    return {"url": link["url"]}


# ---------- webhooks (record payments in the ledger) ----------
def verify(payload: bytes, header: str, secret: str, tolerance=300):
    if not secret:
        return MOCK
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        t = int(parts["t"])
    except (ValueError, KeyError):
        return False
    sigs = [p.split("=", 1)[1] for p in header.split(",") if p.startswith("v1=")]
    expected = hmac.new(secret.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    return abs(time.time() - t) <= tolerance and any(hmac.compare_digest(expected, s) for s in sigs)


def _record(event, cid_hint=None):
    if db.row("SELECT id FROM stripe_events WHERE id=?", (event["id"],)):
        return "duplicate"
    db.run("INSERT INTO stripe_events(id) VALUES(?)", (event["id"],))
    if event["type"] not in ("checkout.session.completed", "invoice.paid"):
        return "ignored"
    obj = event["data"]["object"]
    meta = obj.get("metadata") or {}
    amount = (obj.get("amount_total") or obj.get("amount_paid") or 0) / 100
    if meta.get("wod_retainer"):
        db.run("INSERT INTO ledger(client_id,kind,amount,category,memo) VALUES(?,?,?,?,?)",
               (int(meta["wod_retainer"]), "income", amount, "retainer", f"Stripe {obj.get('id')}"))
        return "retainer"
    cid = int(meta.get("wod_client") or cid_hint or 0)
    if cid:
        db.run("INSERT INTO ledger(client_id,kind,amount,category,memo) VALUES(?,?,?,?,?)",
               (cid, "income", amount, "online payment", f"Stripe {obj.get('id')}"))
        email = (obj.get("customer_details") or {}).get("email") or ""
        phone = (obj.get("customer_details") or {}).get("phone") or ""
        name = (obj.get("customer_details") or {}).get("name") or ""
        if email or phone:
            import marketing
            marketing.upsert_customer(cid, name, phone, email, False, False, "stripe payment")
        return "payment"
    return "no client"


@router.post("/api/public/stripe/webhook")
async def wod_webhook(request: Request):
    payload = await request.body()
    if not verify(payload, request.headers.get("Stripe-Signature", ""), WOD_WEBHOOK_SECRET):
        raise HTTPException(400, "Bad signature")
    return {"result": _record(json.loads(payload))}


@router.post("/api/public/{key}/stripe/webhook")
async def client_webhook(key: str, request: Request):
    from app import client_by_key
    c = client_by_key(key)
    payload = await request.body()
    if not verify(payload, request.headers.get("Stripe-Signature", ""), c.get("stripe_webhook_secret") or ""):
        raise HTTPException(400, "Bad signature")
    return {"result": _record(json.loads(payload), c["id"])}


# ---------- settings ----------
@router.get("/api/clients/{cid}/stripe/settings", dependencies=[Depends(admin_dep)])
def get_settings(cid: int, request: Request):
    c = client(cid)
    mask = lambda v: ("••••" + v[-4:]) if v else ""
    base = os.getenv("PUBLIC_BASE_URL", "").rstrip("/") or str(request.base_url).rstrip("/")
    return {"stripe_key": mask(c.get("stripe_key") or ""), "stripe_webhook_secret": mask(c.get("stripe_webhook_secret") or ""),
            "webhook_url": f"{base}/api/public/{c['public_key']}/stripe/webhook", "wod_retainer_link": c.get("wod_retainer_link"),
            "monthly_fee": c["monthly_fee"], "wod_stripe_ready": bool(WOD_STRIPE_KEY)}


@router.put("/api/clients/{cid}/stripe/settings", dependencies=[Depends(admin_dep)])
def put_settings(cid: int, body: dict):
    client(cid)
    for k in ("stripe_key", "stripe_webhook_secret"):
        v = str(body.get(k) or "")
        if v and not v.startswith("••••"):
            if k == "stripe_key" and not v.startswith(("sk_", "rk_")):
                raise HTTPException(400, "That doesn't look like a Stripe secret/restricted key (sk_… or rk_…)")
            db.run(f"UPDATE clients SET {k}=? WHERE id=?", (v, cid))
    db.audit("stripe.settings", cid)
    return {"ok": True}

"""Square for shops that already ring up sales on Square.

The owner taps "Connect Square" and logs in; WOD never sees their password. Then the system can:
  • pull their items + prices onto the website (services list) and into the knowledge bot
  • add an item or change a price in Square (always shown to the owner to confirm first)
  • make a Square pay link for any amount (send by text, put on the site)
  • count Square sales in the monthly report (signed webhook → ledger, category "square sale")
  • import Square customers as contacts (no marketing consent; they still have to opt in)

Setup (once for WOD): developer.squareup.com → create an app → OAuth: add the redirect URL
  <PUBLIC_BASE_URL>/square/oauth/callback, copy the Application ID + secret into .env.
Webhooks: subscribe to payment.created + payment.updated at <PUBLIC_BASE_URL>/api/public/square/webhook
and copy the signature key into SQUARE_WEBHOOK_KEY. Test everything with SQUARE_ENV=sandbox first.
"""
import base64
import html
import hashlib
import hmac
import json
import os
import time
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

import db
import social

router = APIRouter()
APP_ID = os.getenv("SQUARE_APP_ID", "")
APP_SECRET = os.getenv("SQUARE_APP_SECRET", "")
SANDBOX = os.getenv("SQUARE_ENV", "sandbox") != "production"
HOST = "https://connect.squareupsandbox.com" if SANDBOX else "https://connect.squareup.com"
VERSION = os.getenv("SQUARE_VERSION", "")  # blank = your Square app's default API version
WEBHOOK_KEY = os.getenv("SQUARE_WEBHOOK_KEY", "")
SCOPES = "MERCHANT_PROFILE_READ ITEMS_READ ITEMS_WRITE ORDERS_READ ORDERS_WRITE PAYMENTS_READ PAYMENTS_WRITE CUSTOMERS_READ"
MOCK = os.getenv("ERGO_MOCK", "0") == "1" and not APP_ID

db.conn().executescript("""
CREATE TABLE IF NOT EXISTS square_events(id TEXT PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP);
""")


def admin_dep(request: Request):
    social.admin_dep(request)


# ---------------- connect ----------------
@router.post("/api/clients/{cid}/square/start", dependencies=[Depends(admin_dep)])
def start(cid: int):
    if not APP_ID:
        raise HTTPException(400, "Add SQUARE_APP_ID and SQUARE_APP_SECRET to .env first (see README → Square)")
    q = {"client_id": APP_ID, "scope": SCOPES, "session": "false", "state": social.make_state(cid, "square")}
    return {"url": f"{HOST}/oauth2/authorize?" + urllib.parse.urlencode(q)}


def _token(data):
    return social._req(f"{HOST}/oauth2/token", dict(data, client_id=APP_ID, client_secret=APP_SECRET), form=False)


def _expires_in(iso):
    try:
        return max(0, datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() - time.time())
    except (AttributeError, ValueError):
        return 25 * 86400


@router.get("/square/oauth/callback", response_class=HTMLResponse)
def callback(request: Request, state: str = "", code: str = "", error: str = ""):
    cid = social.read_state(state, "square")
    if error or not code:
        return HTMLResponse("<p>Square connection was cancelled. You can close this tab.</p>")
    t = _token({"grant_type": "authorization_code", "code": code, "redirect_uri": f"{social.base(request)}/square/oauth/callback"})
    access = t["access_token"]
    loc = (_api("GET", "/v2/locations", token=access).get("locations") or [{}])
    active = [x for x in loc if x.get("status") == "ACTIVE"] or loc
    name = (active[0].get("business_name") or active[0].get("name") or "Square") if active else "Square"
    social.save(cid, "square", name, access, t.get("refresh_token"), _expires_in(t.get("expires_at")),
                {"merchant_id": t.get("merchant_id"), "location_id": active[0].get("id") if active else None,
                 "locations": [{"id": x.get("id"), "name": x.get("name")} for x in active]})
    return HTMLResponse(f"<p>✅ Square connected for <b>{html.escape(name)}</b>. You can close this tab.</p>")


def get_token(cid):
    a = social.account(cid, "square")
    if not a:
        raise HTTPException(400, "Connect Square first (Payments → Square)")
    if a["expires_at"] and a["expires_at"] - time.time() < 3 * 86400 and a["refresh_token"]:
        t = _token({"grant_type": "refresh_token", "refresh_token": a["refresh_token"]})
        social.save(cid, "square", a["account_name"], t["access_token"], t.get("refresh_token"),
                    _expires_in(t.get("expires_at")), a["extra"])
        return t["access_token"], a["extra"]
    return a["access_token"], a["extra"]


def _api(method, path, body=None, token=None, cid=None):
    if cid is not None:
        token, _ = get_token(cid)
    h = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if VERSION:
        h["Square-Version"] = VERSION
    return social._req(HOST + path, body, h, form=False, method=method)


def _money(cents):
    return f"${cents / 100:,.2f}".replace(".00", "")


# ---------------- items ----------------
def items(cid):
    """Square catalog items → [{id, name, description, variations:[{id, name, price_cents}]}]"""
    if MOCK:
        return [{"id": "I1", "name": "Drain cleaning", "description": "Same-day service", "variations": [{"id": "V1", "name": "Regular", "price_cents": 14900}]}]
    out, cursor = [], None
    for _ in range(20):
        r = _api("GET", "/v2/catalog/list?types=ITEM" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else ""), cid=cid)
        for o in r.get("objects") or []:
            d = o.get("item_data") or {}
            if o.get("is_deleted") or d.get("is_archived"):
                continue
            out.append({"id": o["id"], "name": d.get("name", ""), "description": (d.get("description") or "")[:400],
                        "variations": [{"id": v["id"], "name": (v.get("item_variation_data") or {}).get("name", ""),
                                        "price_cents": ((v.get("item_variation_data") or {}).get("price_money") or {}).get("amount")}
                                       for v in d.get("variations") or []]})
        cursor = r.get("cursor")
        if not cursor:
            break
    return out


@router.get("/api/clients/{cid}/square/items", dependencies=[Depends(admin_dep)])
def list_items(cid: int):
    return items(cid)


def price_label(it):
    ps = sorted({v["price_cents"] for v in it["variations"] if v.get("price_cents") is not None})
    if not ps:
        return ""
    return _money(ps[0]) if len(ps) == 1 else f"from {_money(ps[0])}"


@router.post("/api/clients/{cid}/square/to-site", dependencies=[Depends(admin_dep)])
def items_to_site(cid: int):
    """Copies Square items + prices into the newest website version's Services (saved, not published)."""
    s = db.row("SELECT * FROM sites WHERE client_id=? ORDER BY version DESC LIMIT 1", (cid,))
    if not s:
        raise HTTPException(400, "Build the website first")
    content = json.loads(s["content"])
    old = {x.get("name", "").lower(): x for x in content.get("services") or []}
    new = []
    for it in items(cid)[:20]:
        prev = old.get(it["name"].lower(), {})
        new.append({"name": it["name"][:80], "description": (it["description"] or prev.get("description", ""))[:400],
                    "price": price_label(it)})
    content["services"] = new
    db.run("UPDATE sites SET content=? WHERE id=?", (json.dumps(content), s["id"]))
    db.audit("square.items_to_site", {"client": cid, "items": len(new)})
    return {"ok": True, "site_id": s["id"], "services": new}


class ItemIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    price: float = Field(..., ge=0, le=100000)
    description: str = Field("", max_length=400)


@router.post("/api/clients/{cid}/square/items", dependencies=[Depends(admin_dep)])
def add_item(cid: int, i: ItemIn):
    cents = round(i.price * 100)
    if MOCK:
        return {"ok": True, "id": "MOCK", "name": i.name, "price": _money(cents)}
    obj = {"type": "ITEM", "id": "#item", "item_data": {"name": i.name, "description": i.description, "variations": [
        {"type": "ITEM_VARIATION", "id": "#var", "item_variation_data": {
            "name": "Regular", "pricing_type": "FIXED_PRICING", "price_money": {"amount": cents, "currency": "USD"}}}]}}
    r = _api("POST", "/v2/catalog/object", {"idempotency_key": str(uuid.uuid4()), "object": obj}, cid=cid)
    db.audit("square.add_item", {"client": cid, "name": i.name, "cents": cents})
    return {"ok": True, "id": r["catalog_object"]["id"], "name": i.name, "price": _money(cents)}


class PriceIn(BaseModel):
    variation_id: str = Field(..., max_length=64)
    price: float = Field(..., ge=0, le=100000)


@router.post("/api/clients/{cid}/square/price", dependencies=[Depends(admin_dep)])
def set_price(cid: int, p: PriceIn):
    cents = round(p.price * 100)
    if MOCK:
        return {"ok": True, "price": _money(cents)}
    obj = _api("GET", f"/v2/catalog/object/{urllib.parse.quote(p.variation_id)}", cid=cid)["object"]
    if obj.get("type") != "ITEM_VARIATION":
        raise HTTPException(400, "That isn't an item price")
    vd = obj["item_variation_data"]
    vd["pricing_type"], vd["price_money"] = "FIXED_PRICING", {"amount": cents, "currency": "USD"}
    _api("POST", "/v2/catalog/object", {"idempotency_key": str(uuid.uuid4()), "object": obj}, cid=cid)
    db.audit("square.set_price", {"client": cid, "variation": p.variation_id, "cents": cents})
    return {"ok": True, "price": _money(cents)}


# ---------------- pay links ----------------
class LinkIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    amount: float = Field(..., gt=0, le=50000)


@router.post("/api/clients/{cid}/square/link", dependencies=[Depends(admin_dep)])
def pay_link(cid: int, l: LinkIn):
    cents = round(l.amount * 100)
    if MOCK:
        return {"url": f"https://square.link/u/MOCK{cents}", "name": l.name, "amount": _money(cents)}
    _, extra = get_token(cid)
    r = _api("POST", "/v2/online-checkout/payment-links", {"idempotency_key": str(uuid.uuid4()), "quick_pay": {
        "name": l.name, "price_money": {"amount": cents, "currency": "USD"}, "location_id": extra.get("location_id")}}, cid=cid)
    db.audit("square.pay_link", {"client": cid, "cents": cents})
    return {"url": r["payment_link"]["url"], "name": l.name, "amount": _money(cents)}


# ---------------- sales ----------------
def sales(cid, days=1):
    """Completed Square payments since local midnight (days=1) or the last N days."""
    if MOCK:
        return {"total": 412.5, "count": 9, "days": days}
    now = datetime.now(timezone(timedelta(hours=-10)))
    begin = (now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days - 1)).astimezone(timezone.utc)
    total, n, cursor = 0, 0, None
    for _ in range(30):
        q = {"begin_time": begin.strftime("%Y-%m-%dT%H:%M:%SZ"), "limit": 100}
        if cursor:
            q["cursor"] = cursor
        r = _api("GET", "/v2/payments?" + urllib.parse.urlencode(q), cid=cid)
        for p in r.get("payments") or []:
            if p.get("status") == "COMPLETED":
                total += (p.get("amount_money") or {}).get("amount", 0) - (p.get("refunded_money") or {}).get("amount", 0)
                n += 1
        cursor = r.get("cursor")
        if not cursor:
            break
    return {"total": round(total / 100, 2), "count": n, "days": days}


@router.get("/api/clients/{cid}/square/sales", dependencies=[Depends(admin_dep)])
def sales_api(cid: int, days: int = 1):
    return sales(cid, max(1, min(days, 31)))


# ---------------- customers (contacts only; no marketing consent) ----------------
@router.post("/api/clients/{cid}/square/import-customers", dependencies=[Depends(admin_dep)])
def import_customers(cid: int):
    import marketing
    n, cursor = 0, None
    for _ in range(50):
        r = {"customers": [{"given_name": "Leilani", "family_name": "K", "phone_number": "+18085550123"}]} if MOCK else \
            _api("GET", "/v2/customers?limit=100" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else ""), cid=cid)
        for c in r.get("customers") or []:
            name = " ".join(x for x in (c.get("given_name"), c.get("family_name")) if x)
            if marketing.upsert_customer(cid, name, c.get("phone_number") or "", c.get("email_address") or "", False, False, "square import"):
                n += 1
        cursor = r.get("cursor")
        if not cursor:
            break
    db.audit("square.import_customers", {"client": cid, "n": n})
    return {"imported": n, "note": "Imported as contacts only. They get marketing texts/emails only after they opt in."}


# ---------------- webhook: Square sales → ledger ----------------
def verify(body: bytes, sig: str, url: str):
    if not WEBHOOK_KEY:
        return MOCK
    expected = base64.b64encode(hmac.new(WEBHOOK_KEY.encode(), url.encode() + body, hashlib.sha256).digest()).decode()
    return hmac.compare_digest(expected, sig or "")


@router.post("/api/public/square/webhook")
async def webhook(request: Request):
    body = await request.body()
    url = (os.getenv("PUBLIC_BASE_URL", "").rstrip("/") or str(request.base_url).rstrip("/")) + "/api/public/square/webhook"
    if not verify(body, request.headers.get("x-square-hmacsha256-signature", ""), url):
        raise HTTPException(401, "Bad signature")
    ev = json.loads(body or b"{}")
    pay = ((ev.get("data") or {}).get("object") or {}).get("payment") or {}
    if not ev.get("type", "").startswith("payment.") or pay.get("status") != "COMPLETED":
        return {"ok": True, "ignored": True}
    key = f"pay:{pay.get('id')}"
    if db.row("SELECT id FROM square_events WHERE id=?", (key,)):
        return {"ok": True, "duplicate": True}
    a = db.row("SELECT client_id FROM social_accounts WHERE provider='square' AND json_extract(extra,'$.merchant_id')=?",
               (ev.get("merchant_id"),))
    if not a:
        return {"ok": True, "unknown_merchant": True}
    db.run("INSERT INTO square_events(id) VALUES(?)", (key,))
    amount = (pay.get("amount_money") or {}).get("amount", 0) / 100
    db.run("INSERT INTO ledger(client_id,kind,amount,category,memo) VALUES(?,?,?,?,?)",
           (a["client_id"], "income", amount, "square sale", f"Square {pay.get('id')}"))
    return {"ok": True}


@router.get("/api/clients/{cid}/square", dependencies=[Depends(admin_dep)])
def status(cid: int):
    a = social.account(cid, "square")
    return {"configured": bool(APP_ID) or MOCK, "sandbox": SANDBOX, "connected": bool(a),
            "name": a["account_name"] if a else None, "locations": a["extra"].get("locations", []) if a else []}


@router.delete("/api/clients/{cid}/square", dependencies=[Depends(admin_dep)])
def disconnect(cid: int):
    db.run("DELETE FROM social_accounts WHERE client_id=? AND provider='square'", (cid,))
    db.audit("square.disconnect", cid)
    return {"ok": True}

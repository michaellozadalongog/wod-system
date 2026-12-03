"""TV screens and waitlist.

  /tv/<tv_token>?mode=shop   Customer-facing screen: AI videos/photos, 5-star reviews, specials,
                             QR codes (book, join texts, join waitlist), and 'now serving'.
  /tv/<tv_token>?mode=staff  Back-room board: today's bookings, crew on the clock, jobs, new leads,
                             drafts waiting, waitlist.
  /w/<client key>            Customers join the waitlist from their phone (QR on the TV).

The TV link uses a private token (not the public key), because the staff board shows private info.
"""
import io
import json
import os
import secrets
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field

import db

router = APIRouter()
db.conn().executescript("""
CREATE TABLE IF NOT EXISTS waitlist(
  id INTEGER PRIMARY KEY, client_id INTEGER, ticket TEXT UNIQUE, number INTEGER, name TEXT, phone TEXT,
  party INTEGER DEFAULT 1, sms_ok INTEGER DEFAULT 0, status TEXT DEFAULT 'waiting',
  created TEXT DEFAULT (datetime('now','localtime')), notified_at TEXT, done_at TEXT);
""")
_cols = {r["name"] for r in db.rows("PRAGMA table_info(clients)")}
for col, ddl in (("tv_token", "TEXT"), ("tv_message", "TEXT"), ("waitlist_on", "INTEGER DEFAULT 0")):
    if col not in _cols:
        db.run(f"ALTER TABLE clients ADD COLUMN {col} {ddl}")
for c in db.rows("SELECT id FROM clients WHERE tv_token IS NULL OR tv_token=''"):
    db.run("UPDATE clients SET tv_token=? WHERE id=?", (secrets.token_urlsafe(16), c["id"]))


def admin_dep(request: Request):
    from app import admin
    admin(request.headers.get("authorization", ""))


def by_tv(token):
    c = db.row("SELECT * FROM clients WHERE tv_token=?", (token,))
    if not c:
        raise HTTPException(404, "Unknown screen")
    return c


def ensure_token(c):
    if not c.get("tv_token"):
        c["tv_token"] = secrets.token_urlsafe(16)
        db.run("UPDATE clients SET tv_token=? WHERE id=?", (c["tv_token"], c["id"]))
    return c["tv_token"]


def base_url(request):
    return os.getenv("PUBLIC_BASE_URL", "").rstrip("/") or str(request.base_url).rstrip("/")


# ---------------- QR codes ----------------
@router.get("/qr.svg")
def qr(data: str):
    if len(data) > 500 or not data.startswith(("http://", "https://")):
        raise HTTPException(400, "QR codes are only for links")
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathFillImage, box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "max-age=86400"})


# ---------------- screen data ----------------
def waiting(cid):
    return db.rows("SELECT id, number, name, party, status, created FROM waitlist WHERE client_id=? "
                   "AND status IN ('waiting','notified') ORDER BY id", (cid,))


def short_name(n):
    parts = (n or "Guest").split()
    return parts[0] + (f" {parts[-1][0]}." if len(parts) > 1 else "")


@router.get("/api/tv/{token}/shop")
def shop_data(token: str, request: Request):
    c = by_tv(token)
    base = base_url(request)
    media = db.rows("SELECT channel, text, media_url FROM content WHERE client_id=? AND media_url IS NOT NULL AND media_url!='' "
                    "AND status IN ('approved','published','ready') ORDER BY scheduled_at DESC LIMIT 12", (c["id"],))
    media += db.rows("SELECT 'script' AS channel, '' AS text, m.media_url FROM script_scenes m JOIN scripts s ON s.id=m.script_id "
                     "WHERE s.client_id=? AND m.media_url IS NOT NULL AND m.status='done' ORDER BY m.id DESC LIMIT 8", (c["id"],))
    reviews = db.rows("SELECT author, rating, text FROM reviews WHERE client_id=? AND rating>=4 AND length(text)>15 "
                      "ORDER BY id DESC LIMIT 8", (c["id"],))
    specials = db.rows("SELECT name, amount_cents, kind FROM stripe_items WHERE client_id=? AND status='live' AND show_on_site=1", (c["id"],))
    has_site = db.row("SELECT id FROM sites WHERE client_id=? AND published=1", (c["id"],))
    site = f"{base}/site/{c['public_key']}" if has_site else (c["website"] or "")
    q = waiting(c["id"])
    import emergency
    em = emergency.status(c["id"])
    return {
        "emergency": {k: em[k] for k in ("on", "message", "assembly_point", "shelter_info", "alerts", "checked", "official", "contacts")},
        "name": c["name"], "message": c.get("tv_message") or "", "phone": c["phone"],
        "media": [m for m in media if m["media_url"]][:16],
        "reviews": [{"author": short_name(r["author"]), "rating": r["rating"], "text": r["text"][:220]} for r in reviews],
        "specials": [{"name": s["name"], "price": f"${s['amount_cents'] / 100:,.2f}" + ("/mo" if s["kind"] == "monthly" else "")}
                     for s in specials if s["amount_cents"]],
        "qr": {k: v for k, v in {
            "Book online": site + "#book" if site else "",
            "Get texts & deals": site + "#join" if site else "",
            "Join the waitlist": f"{base}/w/{c['public_key']}" if c.get("waitlist_on") else "",
            **({f"Follow us on {k.title()}": v for k, v in list(json.loads(c.get("social_links") or "{}").items())[:1]}),
        }.items() if v.startswith("http")},
        "waitlist": {"on": bool(c.get("waitlist_on")), "count": len(q),
                     "now": [f"#{w['number']} {short_name(w['name'])}" for w in q if w["status"] == "notified"][:4]},
    }


@router.get("/api/tv/{token}/staff")
def staff_data(token: str):
    c = by_tv(token)
    today = datetime.now().strftime("%Y-%m-%d")
    exists = lambda t: db.row("SELECT name FROM sqlite_master WHERE name=?", (t,))
    on = db.rows("SELECT e.name, t.clock_in, j.title, j.address FROM timeclock t JOIN employees e ON e.id=t.employee_id "
                 "LEFT JOIN jobs j ON j.id=t.job_id WHERE t.clock_out IS NULL") if exists("timeclock") else []
    import emergency
    em = emergency.status(c["id"])
    return {
        "emergency": {"on": em["on"], "message": em["message"], "crew": em["crew"], "alerts": [a["event"] for a in em["alerts"]]},
        "name": c["name"], "time": datetime.now().strftime("%-I:%M %p"),
        "bookings": db.rows("SELECT name, service, start, status FROM bookings WHERE client_id=? AND substr(start,1,10)=? "
                            "AND status='booked' ORDER BY start", (c["id"], today)),
        "on_clock": on,
        "jobs": db.rows("SELECT j.title, j.address, j.start_time, j.status, e.name AS employee FROM jobs j LEFT JOIN employees e "
                        "ON e.id=j.employee_id WHERE j.date=? ORDER BY j.start_time", (today,)) if exists("jobs") else [],
        "leads": db.rows("SELECT name, contact, source, created FROM leads WHERE client_id=? AND created >= datetime('now','-1 day') "
                         "ORDER BY id DESC LIMIT 8", (c["id"],)),
        "drafts": sum(db.row(f"SELECT COUNT(*) n FROM {t} WHERE client_id=? AND status='draft'", (c["id"],))["n"]
                      for t in ("reviews", "posts", "ads", "content") if exists(t)),
        "waitlist": [{"number": w["number"], "name": short_name(w["name"]), "party": w["party"], "status": w["status"],
                      "since": w["created"][11:16]} for w in waiting(c["id"])],
    }


@router.get("/tv/{token}", response_class=HTMLResponse)
def tv_page(token: str):
    by_tv(token)
    return FileResponse("static/tv.html")


# ---------------- waitlist ----------------
class JoinIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    phone: str = Field("", max_length=30)
    party: int = Field(1, ge=1, le=30)
    texts_ok: bool = False


@router.post("/api/public/{key}/waitlist")
def join(key: str, j: JoinIn, request: Request):
    from app import client_by_key, rate_limit
    import marketing
    rate_limit(request, limit=6)
    c = client_by_key(key)
    if not c.get("waitlist_on"):
        raise HTTPException(400, "The waitlist is closed right now")
    phone = marketing.norm_phone(j.phone)
    if j.texts_ok and not phone:
        raise HTTPException(400, "Enter a valid mobile number to get a text")
    today = datetime.now().strftime("%Y-%m-%d")
    num = (db.row("SELECT MAX(number) n FROM waitlist WHERE client_id=? AND substr(created,1,10)=?", (c["id"], today))["n"] or 0) + 1
    ticket = secrets.token_urlsafe(10)
    db.run("INSERT INTO waitlist(client_id,ticket,number,name,phone,party,sms_ok) VALUES(?,?,?,?,?,?,?)",
           (c["id"], ticket, num, j.name.strip(), phone, j.party, int(j.texts_ok and bool(phone))))
    return {"ticket": ticket, "number": num, **ticket_status(c["id"], ticket)}


def ticket_status(cid, ticket):
    w = db.row("SELECT * FROM waitlist WHERE ticket=? AND client_id=?", (ticket, cid))
    if not w:
        raise HTTPException(404, "Ticket not found")
    ahead = db.row("SELECT COUNT(*) n FROM waitlist WHERE client_id=? AND status='waiting' AND id<?", (cid, w["id"]))["n"]
    return {"status": w["status"], "ahead": ahead if w["status"] == "waiting" else 0, "number": w["number"]}


@router.get("/api/public/{key}/waitlist/{ticket}")
def my_ticket(key: str, ticket: str):
    from app import client_by_key
    return ticket_status(client_by_key(key)["id"], ticket)


@router.post("/api/public/{key}/waitlist/{ticket}/leave")
def leave(key: str, ticket: str):
    from app import client_by_key
    c = client_by_key(key)
    db.run("UPDATE waitlist SET status='left', done_at=datetime('now','localtime') WHERE ticket=? AND client_id=? "
           "AND status IN ('waiting','notified')", (ticket, c["id"]))
    return {"ok": True}


@router.get("/w/{key}", response_class=HTMLResponse)
def join_page(key: str):
    from app import client_by_key
    client_by_key(key)
    return FileResponse("static/waitlist.html")


@router.get("/api/public/{key}/waitlist-info")
def waitlist_info(key: str):
    from app import client_by_key
    c = client_by_key(key)
    return {"name": c["name"], "open": bool(c.get("waitlist_on")), "waiting": len(waiting(c["id"]))}


@router.get("/api/clients/{cid}/waitlist", dependencies=[Depends(admin_dep)])
def admin_list(cid: int):
    return db.rows("SELECT * FROM waitlist WHERE client_id=? AND (status IN ('waiting','notified') "
                   "OR created >= datetime('now','localtime','-12 hours')) ORDER BY id", (cid,))


@router.post("/api/waitlist/{wid}/{action}", dependencies=[Depends(admin_dep)])
def admin_action(wid: int, action: str):
    import channels
    w = db.row("SELECT * FROM waitlist WHERE id=?", (wid,))
    if not w or action not in ("notify", "seat", "remove"):
        raise HTTPException(404)
    c = db.row("SELECT * FROM clients WHERE id=?", (w["client_id"],))
    sent = False
    if action == "notify":
        db.run("UPDATE waitlist SET status='notified', notified_at=datetime('now','localtime') WHERE id=?", (wid,))
        stopped = db.row("SELECT id FROM customers WHERE phone=? AND sms_stopped=1", (w["phone"],)) if w["phone"] else None
        if w["sms_ok"] and w["phone"] and not stopped:
            # Transactional text the customer asked for; not marketing, so no consent to marketing is implied.
            channels.send_sms(w["phone"], f"{c['name']}: you're up, {short_name(w['name']).split()[0]}! "
                                          f"Ticket #{w['number']}. Please head to the counter. Reply STOP to opt out.")
            sent = True
    else:
        db.run("UPDATE waitlist SET status=?, done_at=datetime('now','localtime') WHERE id=?",
               ("seated" if action == "seat" else "removed", wid))
    return {"ok": True, "texted": sent}


class ScreenSettings(BaseModel):
    tv_message: str = Field("", max_length=200)
    waitlist_on: bool = False


@router.get("/api/clients/{cid}/screens", dependencies=[Depends(admin_dep)])
def screens(cid: int, request: Request):
    c = db.row("SELECT * FROM clients WHERE id=?", (cid,))
    if not c:
        raise HTTPException(404)
    tok, base = ensure_token(c), base_url(request)
    return {"shop": f"{base}/tv/{tok}?mode=shop", "staff": f"{base}/tv/{tok}?mode=staff",
            "local_shop": f"http://localhost:8000/tv/{tok}?mode=shop",
            "waitlist_join": f"{base}/w/{c['public_key']}", "tv_message": c.get("tv_message") or "",
            "waitlist_on": bool(c.get("waitlist_on"))}


@router.put("/api/clients/{cid}/screens", dependencies=[Depends(admin_dep)])
def put_screens(cid: int, s: ScreenSettings):
    db.run("UPDATE clients SET tv_message=?, waitlist_on=? WHERE id=?", (s.tv_message, int(s.waitlist_on), cid))
    return {"ok": True}


@router.post("/api/clients/{cid}/screens/new-token", dependencies=[Depends(admin_dep)])
def new_token(cid: int):
    db.run("UPDATE clients SET tv_token=? WHERE id=?", (secrets.token_urlsafe(16), cid))
    db.audit("tv.token_rotated", cid)
    return {"ok": True}

"""Automated marketing: customers & consent, review-request autopilot, weekly content calendar
with AI images/video, auto-publishing, win-back campaigns, ad analysis and monthly owner reports.

Compliance is built in (this is what keeps texting legal):
  - Texts go only to customers with recorded opt-in consent (who, when, how, exact wording).
  - STOP / START / HELP replies are handled automatically via the Twilio webhook.
  - No texts outside 8am-9pm Hawaii time; marketing texts capped per customer per month.
  - Every email carries the business's address and a one-click unsubscribe link.
"""
import csv
import hashlib
import hmac
import io
import json
import os
import re
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

import channels
import db
import ergo
import media

router = APIRouter()
SMS_CAP = int(os.getenv("SMS_MONTHLY_CAP", "4"))
QUIET_START, QUIET_END = 8, 21  # allowed sending window, Hawaii time
CONSENT_TEXT = ("I agree to receive marketing texts from {biz} at this number. Up to " + str(SMS_CAP) + " msgs/month. "
                "Msg & data rates may apply. Reply STOP to opt out, HELP for help. Consent is not required to buy.")

db.conn().executescript("""
CREATE TABLE IF NOT EXISTS customers(
  id INTEGER PRIMARY KEY, client_id INTEGER, name TEXT, phone TEXT, email TEXT,
  sms_opt_in INTEGER DEFAULT 0, email_opt_in INTEGER DEFAULT 0, consent_text TEXT, consent_source TEXT,
  consent_ip TEXT, consent_at TEXT, sms_stopped INTEGER DEFAULT 0, email_unsub INTEGER DEFAULT 0,
  last_visit TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, client_id INTEGER, customer_id INTEGER, channel TEXT, kind TEXT, body TEXT,
  status TEXT, reason TEXT, created TEXT DEFAULT (datetime('now','localtime')));
CREATE TABLE IF NOT EXISTS review_requests(
  id INTEGER PRIMARY KEY, client_id INTEGER, customer_id INTEGER, source TEXT, send_after TEXT,
  status TEXT DEFAULT 'pending', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS content(
  id INTEGER PRIMARY KEY, client_id INTEGER, channel TEXT, text TEXT, visual_prompt TEXT, media_url TEXT,
  video_job TEXT, scheduled_at TEXT, status TEXT DEFAULT 'draft', result TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS campaigns(
  id INTEGER PRIMARY KEY, client_id INTEGER, name TEXT, channel TEXT, segment TEXT, subject TEXT, body TEXT,
  status TEXT DEFAULT 'draft', send_at TEXT, sent INTEGER DEFAULT 0, skipped INTEGER DEFAULT 0,
  created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS ad_reports(
  id INTEGER PRIMARY KEY, client_id INTEGER, platform TEXT, metrics TEXT, analysis TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS reports(
  id INTEGER PRIMARY KEY, client_id INTEGER, month TEXT, body TEXT, sent_to TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
""")
SETTINGS = ["owner_email", "address", "review_link", "meta_page_id", "meta_page_token", "ig_user_id",
            "meta_ad_account", "gbp_location", "gbp_refresh_token", "marketing_channels", "auto_approve"]
_have = {r["name"] for r in db.rows("PRAGMA table_info(clients)")}
for col in SETTINGS:
    if col not in _have:
        db.run(f"ALTER TABLE clients ADD COLUMN {col} " +
               ("INTEGER DEFAULT 0" if col == "auto_approve" else
                "TEXT DEFAULT 'google,facebook,instagram,tiktok'" if col == "marketing_channels" else "TEXT"))
if "customer_id" not in {r["name"] for r in db.rows("PRAGMA table_info(jobs)")}:
    db.run("ALTER TABLE jobs ADD COLUMN customer_id INTEGER")


def admin_dep(request: Request):
    from app import admin
    admin(request.headers.get("authorization", ""))


def client(cid):
    c = db.row("SELECT * FROM clients WHERE id=?", (cid,))
    if not c:
        raise HTTPException(404, "Client not found")
    return c


def now():
    return datetime.now()


def norm_phone(p):
    d = re.sub(r"\D", "", p or "")
    if len(d) == 10:
        d = "1" + d
    return "+" + d if len(d) == 11 else ""


def _secret():
    from app import ADMIN_TOKEN
    return (os.getenv("CREW_SECRET") or ADMIN_TOKEN).encode()


def unsub_link(cust_id):
    sig = hmac.new(_secret(), f"u{cust_id}".encode(), hashlib.sha256).hexdigest()[:20]
    return f"{channels.PUBLIC_URL}/u/{cust_id}.{sig}"


# ================= compliance + sending =================
def can_send(cust, channel, kind):
    """Returns (ok, reason). reason 'defer' means try again later (quiet hours)."""
    if channel == "sms":
        if not cust["phone"]:
            return False, "no phone"
        if cust["sms_stopped"]:
            return False, "replied STOP"
        if not cust["sms_opt_in"]:
            return False, "no text consent on file"
        if not (QUIET_START <= now().hour < QUIET_END):
            return False, "defer"
        if kind == "campaign":
            n = db.row("SELECT COUNT(*) n FROM messages WHERE customer_id=? AND channel='sms' AND kind='campaign' "
                       "AND status IN ('sent','log-only') AND created >= datetime('now','localtime','-30 days')", (cust["id"],))["n"]
            if n >= SMS_CAP:
                return False, f"monthly cap of {SMS_CAP} reached"
        return True, ""
    if not cust["email"]:
        return False, "no email"
    if cust["email_unsub"]:
        return False, "unsubscribed"
    if kind == "campaign" and not cust["email_opt_in"]:
        return False, "no email consent on file"
    return True, ""


def deliver(c, cust, channel, kind, body, subject=""):
    ok, why = can_send(cust, channel, kind)
    if not ok:
        if why != "defer":
            db.run("INSERT INTO messages(client_id,customer_id,channel,kind,body,status,reason) VALUES(?,?,?,?,?,?,?)",
                   (c["id"], cust["id"], channel, kind, body, "skipped", why))
        return "defer" if why == "defer" else "skipped"
    try:
        if channel == "sms":
            r = channels.send_sms(cust["phone"], f"{c['name']}: {body}\nReply STOP to opt out.")
        else:
            footer = (f"\n\n—\n{c['name']} · {c.get('address') or 'Hawaii'}\n"
                      f"Don't want these emails? Unsubscribe: {unsub_link(cust['id'])}")
            r = channels.send_email(cust["email"], subject or f"A note from {c['name']}", body + footer)
        status = r.get("mode", "sent")
        db.run("INSERT INTO messages(client_id,customer_id,channel,kind,body,status) VALUES(?,?,?,?,?,?)",
               (c["id"], cust["id"], channel, kind, body, status))
        return "sent"
    except Exception as e:  # noqa: BLE001
        db.run("INSERT INTO messages(client_id,customer_id,channel,kind,body,status,reason) VALUES(?,?,?,?,?,?,?)",
               (c["id"], cust["id"], channel, kind, body, "failed", str(e)[:300]))
        return "failed"


# ================= customers & consent =================
def upsert_customer(cid, name="", phone="", email="", sms=False, mail=False, source="", ip=""):
    phone, email = norm_phone(phone), (email or "").strip().lower()
    if not phone and not email:
        return None
    cur = db.row("SELECT * FROM customers WHERE client_id=? AND ((phone!='' AND phone=?) OR (email!='' AND email=?))",
                 (cid, phone, email))
    biz = client(cid)["name"]
    if cur:
        db.run("UPDATE customers SET name=COALESCE(NULLIF(?,''),name), phone=COALESCE(NULLIF(?,''),phone), "
               "email=COALESCE(NULLIF(?,''),email), last_visit=datetime('now','localtime') WHERE id=?", (name, phone, email, cur["id"]))
        cust_id = cur["id"]
    else:
        cust_id = db.run("INSERT INTO customers(client_id,name,phone,email,last_visit) VALUES(?,?,?,?,datetime('now','localtime'))",
                         (cid, name, phone, email))
    if sms and phone:
        db.run("UPDATE customers SET sms_opt_in=1, sms_stopped=0, consent_text=?, consent_source=?, consent_ip=?, "
               "consent_at=datetime('now','localtime') WHERE id=?", (CONSENT_TEXT.format(biz=biz), source, ip, cust_id))
    if mail and email:
        db.run("UPDATE customers SET email_opt_in=1, email_unsub=0 WHERE id=?", (cust_id,))
    return cust_id


def on_booking(c, name, contact, start_iso, sms_consent=False, email_consent=False, ip=""):
    """Called by the booking endpoint: saves the customer and schedules a review request 3h after the visit."""
    is_email = "@" in contact
    cust = upsert_customer(c["id"], name, "" if is_email else contact, contact if is_email else "",
                           sms_consent, email_consent, "online booking form", ip)
    if cust:
        after = (datetime.fromisoformat(start_iso) + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")
        db.run("INSERT INTO review_requests(client_id,customer_id,source,send_after) VALUES(?,?,?,?)",
               (c["id"], cust, "booking", after))
    return cust


def on_job_done(job_id):
    j = db.row("SELECT * FROM jobs WHERE id=?", (job_id,))
    if j and j.get("customer_id") and j.get("client_id"):
        db.run("INSERT INTO review_requests(client_id,customer_id,source,send_after) VALUES(?,?,?,datetime('now','localtime','+2 hours'))",
               (j["client_id"], j["customer_id"], "job done"))


class CustomerIn(BaseModel):
    name: str = ""
    phone: str = ""
    email: str = ""
    sms_opt_in: bool = False
    email_opt_in: bool = False
    consent_source: str = Field("", description="How they agreed, e.g. 'signed paper form 12/2'")


@router.get("/api/clients/{cid}/customers", dependencies=[Depends(admin_dep)])
def list_customers(cid: int):
    return db.rows("SELECT * FROM customers WHERE client_id=? ORDER BY created DESC", (cid,))


@router.post("/api/clients/{cid}/customers", dependencies=[Depends(admin_dep)])
def add_customer(cid: int, cu: CustomerIn):
    client(cid)
    if (cu.sms_opt_in or cu.email_opt_in) and not cu.consent_source.strip():
        raise HTTPException(400, "Record how they gave consent (consent_source) before opting them in")
    cust = upsert_customer(cid, cu.name, cu.phone, cu.email, cu.sms_opt_in, cu.email_opt_in, cu.consent_source, "admin")
    if not cust:
        raise HTTPException(400, "Need a valid US phone or an email")
    return db.row("SELECT * FROM customers WHERE id=?", (cust,))


class ImportIn(BaseModel):
    csv: str
    consent_source: str = ""


@router.post("/api/clients/{cid}/customers/import", dependencies=[Depends(admin_dep)])
def import_customers(cid: int, body: ImportIn):
    """CSV columns: name,phone,email[,sms_opt_in,email_opt_in]. Opt-ins only count with a consent_source."""
    client(cid)
    n = 0
    for r in csv.DictReader(io.StringIO(body.csv.strip())):
        r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
        yes = lambda k: body.consent_source and r.get(k, "").lower() in ("1", "yes", "y", "true")
        if upsert_customer(cid, r.get("name", ""), r.get("phone", ""), r.get("email", ""),
                           yes("sms_opt_in"), yes("email_opt_in"), body.consent_source, "import"):
            n += 1
    return {"imported": n}


@router.delete("/api/customers/{cust_id}", dependencies=[Depends(admin_dep)])
def delete_customer(cust_id: int):
    db.run("DELETE FROM customers WHERE id=?", (cust_id,))
    db.run("DELETE FROM review_requests WHERE customer_id=?", (cust_id,))
    return {"ok": True}


class SubscribeIn(BaseModel):
    name: str = Field("", max_length=80)
    phone: str = Field("", max_length=30)
    email: str = Field("", max_length=120)
    sms_consent: bool = False
    email_consent: bool = False


@router.post("/api/public/{key}/subscribe")
def subscribe(key: str, s: SubscribeIn, request: Request):
    from app import client_by_key, rate_limit
    ip = rate_limit(request, limit=5)
    c = client_by_key(key)
    cust = upsert_customer(c["id"], s.name, s.phone, s.email, s.sms_consent, s.email_consent, "website signup", ip)
    if not cust:
        raise HTTPException(400, "Enter a valid phone or email")
    if s.sms_consent:
        channels.send_sms(norm_phone(s.phone), f"{c['name']}: You're subscribed to texts (up to {SMS_CAP}/mo). "
                                              "Msg & data rates may apply. Reply HELP for help, STOP to opt out.")
    return {"ok": True, "message": "Mahalo! You're on the list."}


@router.get("/api/public/{key}/consent-text")
def consent_text(key: str):
    from app import client_by_key
    return {"text": CONSENT_TEXT.format(biz=client_by_key(key)["name"])}


@router.post("/api/public/sms/inbound")
async def sms_inbound(request: Request):
    """Twilio webhook. STOP/START/HELP keywords. Point your Twilio number's 'A message comes in' here."""
    form = dict((await request.form()).items())
    url = channels.PUBLIC_URL + "/api/public/sms/inbound" if channels.PUBLIC_URL else str(request.url)
    if not channels.twilio_signature_ok(url, form, request.headers.get("X-Twilio-Signature", "")):
        raise HTTPException(403, "Bad signature")
    phone, word = norm_phone(form.get("From", "")), form.get("Body", "").strip().upper()
    reply = ""
    import textline
    owner_biz = textline.client_for(form.get("To", ""))
    if word not in ("STOP", "STOPALL", "UNSUBSCRIBE", "QUIT", "OPTOUT", "REVOKE") and textline.is_operator(owner_biz, phone):
        reply = textline.operator_text(owner_biz, phone, form.get("Body", ""))
    elif word in ("STOP", "STOPALL", "UNSUBSCRIBE", "CANCEL", "END", "QUIT", "OPTOUT", "REVOKE"):
        db.run("UPDATE customers SET sms_stopped=1, sms_opt_in=0 WHERE phone=?", (phone,))
        db.audit("sms.stop", phone[-4:])
    elif word in ("START", "UNSTOP", "YES"):
        db.run("UPDATE customers SET sms_stopped=0, sms_opt_in=1, consent_source='replied START', "
               "consent_at=datetime('now','localtime') WHERE phone=?", (phone,))
    elif word in ("HELP", "INFO"):
        c = db.row("SELECT c.name, c.phone FROM customers u JOIN clients c ON c.id=u.client_id WHERE u.phone=? LIMIT 1", (phone,))
        reply = f"{c['name'] if c else 'West Oahu Digital'}: call {c['phone'] if c and c['phone'] else 'us'} for help. Reply STOP to opt out."
    else:
        reply = textline.customer_text(owner_biz, phone, form.get("Body", "")) if owner_biz else ""
    from xml.sax.saxutils import escape
    xml = f'<?xml version="1.0" encoding="UTF-8"?><Response>{f"<Message>{escape(reply)}</Message>" if reply else ""}</Response>'
    return Response(xml, media_type="application/xml")


@router.get("/u/{token}", response_class=HTMLResponse)
def unsubscribe(token: str):
    try:
        cid, sig = token.split(".")
        ok = hmac.compare_digest(sig, hmac.new(_secret(), f"u{cid}".encode(), hashlib.sha256).hexdigest()[:20])
    except ValueError:
        ok = False
    if ok:
        db.run("UPDATE customers SET email_unsub=1, email_opt_in=0 WHERE id=?", (int(cid),))
    msg = "You're unsubscribed. You won't get any more marketing emails." if ok else "That link isn't valid."
    return f"<!doctype html><meta name=viewport content='width=device-width'><body style='font:18px system-ui;padding:40px;text-align:center'><p>{msg}</p></body>"


# ================= review requests =================
@router.post("/api/customers/{cust_id}/review-request", dependencies=[Depends(admin_dep)])
def request_review(cust_id: int):
    cu = db.row("SELECT * FROM customers WHERE id=?", (cust_id,))
    if not cu:
        raise HTTPException(404)
    db.run("INSERT INTO review_requests(client_id,customer_id,source,send_after) VALUES(?,?,?,datetime('now','localtime'))",
           (cu["client_id"], cust_id, "manual"))
    return send_review_requests()


def send_review_requests():
    sent = 0
    for rr in db.rows("SELECT * FROM review_requests WHERE status='pending' AND send_after <= datetime('now','localtime')"):
        c, cu = client(rr["client_id"]), db.row("SELECT * FROM customers WHERE id=?", (rr["customer_id"],))
        if not cu:
            db.run("UPDATE review_requests SET status='skipped' WHERE id=?", (rr["id"],)); continue
        recent = db.row("SELECT id FROM review_requests WHERE customer_id=? AND status='sent' "
                        "AND created >= datetime('now','-90 days')", (cu["id"],))
        if recent:
            db.run("UPDATE review_requests SET status='skipped' WHERE id=?", (rr["id"],)); continue
        link = c.get("review_link") or (c.get("website") or "")
        first = (cu["name"] or "").split(" ")[0] or "there"
        body = (f"Mahalo for visiting, {first}! If we took good care of you, a quick Google review helps a ton: {link} "
                f"If anything wasn't right, just reply and we'll fix it.")
        result = "skipped"
        for ch in ("sms", "email"):
            result = deliver(c, cu, ch, "review", body, f"How did we do, {first}?")
            if result in ("sent", "defer"):
                break
        if result != "defer":
            db.run("UPDATE review_requests SET status=? WHERE id=?", ("sent" if result == "sent" else "skipped", rr["id"]))
            sent += result == "sent"
    return {"sent": sent}


@router.get("/api/clients/{cid}/messages", dependencies=[Depends(admin_dep)])
def list_messages(cid: int):
    return db.rows("SELECT m.*, u.name AS customer FROM messages m LEFT JOIN customers u ON u.id=m.customer_id "
                   "WHERE m.client_id=? ORDER BY m.id DESC LIMIT 300", (cid,))


# ================= content calendar =================
SLOTS = {"google": 3, "facebook": 3, "instagram": 3, "tiktok": 2, "youtube": 1}
RULES = {"google": "80-150 words, one call to action, no hashtags",
         "facebook": "60-120 words, friendly, 0-2 hashtags, ask a question to get comments",
         "instagram": "caption under 150 words, strong first line, 5-8 local hashtags at the end",
         "tiktok": "a 15-30s video script: HOOK (first 2s), SHOTS, VOICEOVER, CAPTION",
         "youtube": "a YouTube Short: first line is a title under 90 characters, then a 2-3 sentence description with 3 hashtags"}


def _context(c):
    reviews = db.rows("SELECT text FROM reviews WHERE client_id=? AND rating>=4 AND text!='' ORDER BY id DESC LIMIT 3", (c["id"],))
    bookings = db.row("SELECT COUNT(*) n FROM bookings WHERE client_id=? AND created >= datetime('now','-7 days')", (c["id"],))["n"]
    return (f"Today is {now():%A %B %d, %Y}. Recent happy reviews: {[r['text'] for r in reviews] or 'none yet'}. "
            f"Bookings this past week: {bookings}. Mention a Hawaii holiday or local event in the next 2 weeks only if real and relevant.")


def plan_week(c, start=None):
    from app import BRAND, profile
    chans = [x.strip() for x in (c.get("marketing_channels") or "google,facebook,instagram,tiktok").split(",") if x.strip() in SLOTS]
    want = {ch: SLOTS[ch] for ch in chans}
    raw = ergo.once(BRAND + "\n" + profile(c),
                    "Plan this week's social content. " + _context(c) + "\n"
                    f"Make exactly these counts: {json.dumps(want)}. Rules per channel: {json.dumps({k: RULES[k] for k in want})}.\n"
                    "Each item gets a different angle (service spotlight, behind the scenes, customer love, tip, local tie-in, offer only if listed). "
                    "Also give a visual_prompt describing a realistic photo or 6-second clip for it (no text in the image).\n"
                    'Reply with ONLY a JSON array: [{"channel":"google","text":"...","visual_prompt":"..."}]',
                    max_tokens=4000, temperature=0.7)
    try:
        items = json.loads(raw[raw.index("["): raw.rindex("]") + 1])
    except ValueError:
        items = [{"channel": ch, "text": raw, "visual_prompt": f"{c['name']} {c['industry'] or ''}"} for ch in want for _ in range(want[ch])]
    start = start or (now() + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    by_ch, ids = {}, []
    for it in items:
        ch = it.get("channel")
        if ch not in want:
            continue
        i = by_ch.get(ch, 0)
        by_ch[ch] = i + 1
        day = start + timedelta(days=round(i * 7 / max(want[ch], 1)) % 7)
        when = day.replace(hour=11 if ch in ("google", "facebook") else 17, minute=30 if ch == "tiktok" else 0)
        status = "approved" if c.get("auto_approve") and ch != "tiktok" else "draft"
        ids.append(db.run("INSERT INTO content(client_id,channel,text,visual_prompt,scheduled_at,status) VALUES(?,?,?,?,?,?)",
                          (c["id"], ch, it.get("text", "").strip(), it.get("visual_prompt", ""), when.strftime("%Y-%m-%d %H:%M"), status)))
    return ids


@router.post("/api/clients/{cid}/calendar", dependencies=[Depends(admin_dep)])
def make_calendar(cid: int):
    ids = plan_week(client(cid))
    return {"created": len(ids)}


@router.get("/api/clients/{cid}/content", dependencies=[Depends(admin_dep)])
def list_content(cid: int):
    return db.rows("SELECT * FROM content WHERE client_id=? AND (status!='published' OR scheduled_at >= date('now','-14 days')) "
                   "ORDER BY scheduled_at", (cid,))


class ContentEdit(BaseModel):
    text: str | None = None
    scheduled_at: str | None = None
    status: str | None = Field(None, pattern="^(draft|approved|rejected)$")
    visual_prompt: str | None = None


@router.post("/api/content/{item}", dependencies=[Depends(admin_dep)])
def edit_content(item: int, e: ContentEdit):
    for k, v in e.model_dump(exclude_none=True).items():
        db.run(f"UPDATE content SET {k}=? WHERE id=?", (v, item))
    return db.row("SELECT * FROM content WHERE id=?", (item,))


@router.post("/api/content/{item}/image", dependencies=[Depends(admin_dep)])
def content_image(item: int):
    it = db.row("SELECT * FROM content WHERE id=?", (item,))
    size = "720x1280" if it["channel"] == "tiktok" else "1024x1024"
    try:
        url = media.image(it["visual_prompt"] or it["text"][:300], size)
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(502, f"Image generation failed: {ex}")
    db.run("UPDATE content SET media_url=? WHERE id=?", (url, item))
    return {"media_url": url}


@router.post("/api/content/{item}/video", dependencies=[Depends(admin_dep)])
def content_video(item: int):
    it = db.row("SELECT * FROM content WHERE id=?", (item,))
    try:
        job = media.start_video(it["visual_prompt"] or it["text"][:300],
                                aspect="16:9" if it["channel"] in ("google", "facebook") else "9:16")
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(502, str(ex))
    db.run("UPDATE content SET video_job=? WHERE id=?", (job, item))
    poll_videos()
    return db.row("SELECT * FROM content WHERE id=?", (item,))


def poll_videos():
    for it in db.rows("SELECT * FROM content WHERE video_job IS NOT NULL AND video_job!=''"):
        state, val = media.video_status(it["video_job"])
        if state == "done":
            db.run("UPDATE content SET media_url=?, video_job='' WHERE id=?", (val, it["id"]))
        elif state == "failed":
            db.run("UPDATE content SET video_job='', result=? WHERE id=?", (f"video failed: {val}", it["id"]))


def publish(it):
    import social
    c = client(it["client_id"])
    if it["channel"] == "tiktok":
        if social.account(c["id"], "tiktok") and (it["media_url"] or "").endswith((".mp4", ".mov")):
            try:
                r = social.post_tiktok(c, it["text"], it["media_url"])
                db.run("UPDATE content SET status='ready', result=? WHERE id=?",
                       ("Sent to the owner's TikTok drafts: open TikTok → Inbox to add a sound and post", it["id"]))
                return "ready"
            except Exception as e:  # noqa: BLE001
                db.run("UPDATE content SET status='failed', result=? WHERE id=?", (str(e)[:300], it["id"]))
                return "failed"
        db.run("UPDATE content SET status='ready', result='TikTok: download the video and post it in the app (or connect TikTok to send it to drafts)' WHERE id=?", (it["id"],))
        return "ready"
    pubs = dict(channels.PUBLISHERS, youtube=social.post_youtube)
    try:
        r = pubs[it["channel"]](c, it["text"], it["media_url"])
        db.run("UPDATE content SET status='published', result=? WHERE id=?", (json.dumps(r)[:300], it["id"]))
        return "published"
    except channels.NotConfigured as e:
        db.run("UPDATE content SET status='manual', result=? WHERE id=?", (str(e), it["id"]))
        return "manual"
    except Exception as e:  # noqa: BLE001
        db.run("UPDATE content SET status='failed', result=? WHERE id=?", (str(e)[:300], it["id"]))
        return "failed"


@router.post("/api/content/{item}/publish", dependencies=[Depends(admin_dep)])
def publish_now(item: int):
    return {"status": publish(db.row("SELECT * FROM content WHERE id=?", (item,)))}


def publish_due():
    return [publish(it) for it in db.rows("SELECT * FROM content WHERE status='approved' AND scheduled_at <= ?",
                                          (now().strftime("%Y-%m-%d %H:%M"),))]


# ================= win-back campaigns =================
SEGMENTS = {
    "all": "1=1",
    "inactive_60": "COALESCE(last_visit, created) < datetime('now','localtime','-60 days')",
    "recent_30": "COALESCE(last_visit, created) >= datetime('now','localtime','-30 days')",
}


class CampaignIn(BaseModel):
    goal: str = "Bring back customers we haven't seen in a while"
    channel: str = Field("sms", pattern="^(sms|email)$")
    segment: str = Field("inactive_60", pattern="^(all|inactive_60|recent_30)$")
    offer: str = ""


def audience(cid, ch, seg):
    consent = "sms_opt_in=1 AND sms_stopped=0 AND phone!=''" if ch == "sms" else "email_opt_in=1 AND email_unsub=0 AND email!=''"
    return db.rows(f"SELECT * FROM customers WHERE client_id=? AND {consent} AND {SEGMENTS[seg]}", (cid,))


@router.post("/api/clients/{cid}/campaigns", dependencies=[Depends(admin_dep)])
def new_campaign(cid: int, k: CampaignIn):
    from app import BRAND, profile
    c = client(cid)
    spec = ("ONE text message under 240 characters, no links except the website if listed, no ALL CAPS, no emojis spam"
            if k.channel == "sms" else "an email: first line 'SUBJECT: ...', then a short warm body (80-150 words)")
    out = ergo.once(BRAND + "\n" + profile(c), f"Write {spec}. Goal: {k.goal}. "
                    f"{('Offer (use exactly, invent nothing else): ' + k.offer) if k.offer else 'No discount: do not invent one.'} "
                    "Use {first} where the customer's first name goes.", max_tokens=600)
    subject = ""
    if k.channel == "email" and out.upper().startswith("SUBJECT:"):
        subject, out = out.split("\n", 1)[0][8:].strip(), out.split("\n", 1)[1].strip() if "\n" in out else ""
    camp = db.run("INSERT INTO campaigns(client_id,name,channel,segment,subject,body) VALUES(?,?,?,?,?,?)",
                  (cid, k.goal[:80], k.channel, k.segment, subject, out))
    r = db.row("SELECT * FROM campaigns WHERE id=?", (camp,))
    r["audience"] = len(audience(cid, k.channel, k.segment))
    return r


@router.get("/api/clients/{cid}/campaigns", dependencies=[Depends(admin_dep)])
def list_campaigns(cid: int):
    out = db.rows("SELECT * FROM campaigns WHERE client_id=? ORDER BY id DESC", (cid,))
    for r in out:
        r["audience"] = len(audience(cid, r["channel"], r["segment"]))
    return out


class CampaignEdit(BaseModel):
    body: str | None = None
    subject: str | None = None
    send_at: str | None = None
    status: str | None = Field(None, pattern="^(draft|approved|cancelled)$")


@router.post("/api/campaigns/{camp}", dependencies=[Depends(admin_dep)])
def edit_campaign(camp: int, e: CampaignEdit):
    for k, v in e.model_dump(exclude_none=True).items():
        db.run(f"UPDATE campaigns SET {k}=? WHERE id=? AND status IN ('draft','approved')", (v, camp))
    if e.status == "approved" and not e.send_at:
        db.run("UPDATE campaigns SET send_at=COALESCE(send_at, ?) WHERE id=?", (now().strftime("%Y-%m-%d %H:%M"), camp))
    db.audit("campaign." + (e.status or "edit"), camp)
    return db.row("SELECT * FROM campaigns WHERE id=?", (camp,))


def send_campaigns():
    if not (QUIET_START <= now().hour < QUIET_END):
        return []
    done = []
    for k in db.rows("SELECT * FROM campaigns WHERE status='approved' AND send_at <= ?", (now().strftime("%Y-%m-%d %H:%M"),)):
        c = client(k["client_id"])
        db.run("UPDATE campaigns SET status='sending' WHERE id=?", (k["id"],))
        sent = skipped = 0
        for cu in audience(c["id"], k["channel"], k["segment"]):
            already = db.row("SELECT id FROM messages WHERE customer_id=? AND kind='campaign' AND reason=?", (cu["id"], f"campaign {k['id']}"))
            if already:
                continue
            body = k["body"].replace("{first}", (cu["name"] or "").split(" ")[0] or "friend")
            r = deliver(c, cu, k["channel"], "campaign", body, k["subject"])
            if r == "sent":
                sent += 1
                db.run("UPDATE messages SET reason=? WHERE id=(SELECT MAX(id) FROM messages WHERE customer_id=?)", (f"campaign {k['id']}", cu["id"]))
            else:
                skipped += 1
        db.run("UPDATE campaigns SET status='sent', sent=?, skipped=? WHERE id=?", (sent, skipped, k["id"]))
        done.append({"campaign": k["id"], "sent": sent, "skipped": skipped})
    return done


# ================= ad manager (analysis only, never spends) =================
class AdIn(BaseModel):
    platform: str = "Meta (Facebook/Instagram)"
    metrics: str = Field("", description="Paste results (e.g. from Google Ads) if not connected")
    monthly_budget: str = ""


@router.post("/api/clients/{cid}/ads/analyze", dependencies=[Depends(admin_dep)])
def analyze_ads(cid: int, a: AdIn):
    from app import BRAND, profile
    c = client(cid)
    data = a.metrics.strip()
    if not data:
        live = channels.ad_insights(c)
        data = json.dumps(live) if live else ""
    if not data:
        raise HTTPException(400, "Connect a Meta ad account in settings, or paste your ad results")
    out = ergo.once(BRAND + "\n" + profile(c),
                    f"You are reviewing {a.platform} ad results for this local business. Budget: {a.monthly_budget or 'not stated'}.\n"
                    f"RESULTS:\n{data[:6000]}\n\n"
                    "Give: 1) a 2-sentence plain-English summary, 2) which ad/campaign is winning and losing and why, "
                    "3) exactly 3 recommended actions (pause, shift budget, new creative idea with copy). "
                    "Never recommend spending more than the stated budget. The owner approves every change.", max_tokens=1200)
    rid = db.run("INSERT INTO ad_reports(client_id,platform,metrics,analysis) VALUES(?,?,?,?)", (cid, a.platform, data[:6000], out))
    return db.row("SELECT * FROM ad_reports WHERE id=?", (rid,))


@router.get("/api/clients/{cid}/ads/reports", dependencies=[Depends(admin_dep)])
def ad_reports(cid: int):
    return db.rows("SELECT * FROM ad_reports WHERE client_id=? ORDER BY id DESC", (cid,))


# ================= monthly owner report =================
def build_report(c, month=None):
    from app import BRAND
    month = month or (now().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    q = lambda sql: db.row(sql, (c["id"], month))["n"]
    stats = {
        "new_customers": q("SELECT COUNT(*) n FROM customers WHERE client_id=? AND substr(created,1,7)=?"),
        "text_subscribers_total": db.row("SELECT COUNT(*) n FROM customers WHERE client_id=? AND sms_opt_in=1", (c["id"],))["n"],
        "bookings": q("SELECT COUNT(*) n FROM bookings WHERE client_id=? AND substr(start,1,7)=?"),
        "chatbot_leads": q("SELECT COUNT(*) n FROM leads WHERE client_id=? AND source='chatbot' AND substr(created,1,7)=?"),
        "review_requests_sent": q("SELECT COUNT(*) n FROM review_requests WHERE client_id=? AND status='sent' AND substr(send_after,1,7)=?"),
        "review_replies_posted": q("SELECT COUNT(*) n FROM reviews WHERE client_id=? AND status IN ('approved','posted') AND substr(created,1,7)=?"),
        "posts_published": q("SELECT COUNT(*) n FROM content WHERE client_id=? AND status='published' AND substr(scheduled_at,1,7)=?"),
        "campaign_messages_sent": q("SELECT COUNT(*) n FROM messages WHERE client_id=? AND kind='campaign' AND status IN ('sent','log-only') AND substr(created,1,7)=?"),
    }
    import outcomes
    oc = outcomes.outcomes(c["id"], 30)
    stats.update({"hours_saved_estimate": oc["time"]["hours_saved_estimate"], "leads_total": oc["leads"]["total"],
                  "online_sales_usd": oc["sales"]["online_payments"], "bookings_taken": oc["sales"]["bookings"]})
    ads = db.row("SELECT analysis FROM ad_reports WHERE client_id=? AND substr(created,1,7)=? ORDER BY id DESC LIMIT 1", (c["id"], month))
    body = ergo.once(BRAND, f"Write {c['name']}'s monthly marketing report for {month}, from West Oahu Digital. "
                            f"Numbers (use only these, don't invent any): {json.dumps(stats)}. "
                            f"Ad notes: {ads['analysis'][:1500] if ads else 'no ads this month'}. "
                            "Lead with the three things the owner cares about: time saved (say it's an estimate), leads, and sales. "
                            "Format: a 2-sentence headline summary, 'Time saved · Leads · Sales', 'What we did', 'Next month's plan' (3 bullets). "
                            "Plain English for a busy owner. Under 300 words.", max_tokens=900)
    body += "\n\nNumbers:\n" + "\n".join(f"- {k.replace('_', ' ')}: {v}" for k, v in stats.items())
    sent_to = ""
    if c.get("owner_email"):
        channels.send_email(c["owner_email"], f"{c['name']} · {month} marketing report", body)
        sent_to = c["owner_email"]
    rid = db.run("INSERT INTO reports(client_id,month,body,sent_to) VALUES(?,?,?,?)", (c["id"], month, body, sent_to))
    return db.row("SELECT * FROM reports WHERE id=?", (rid,))


@router.post("/api/clients/{cid}/report", dependencies=[Depends(admin_dep)])
def make_report(cid: int, month: str = ""):
    return build_report(client(cid), month or now().strftime("%Y-%m"))


@router.get("/api/clients/{cid}/reports", dependencies=[Depends(admin_dep)])
def list_reports(cid: int):
    return db.rows("SELECT * FROM reports WHERE client_id=? ORDER BY id DESC", (cid,))


# ================= settings =================
SECRET_FIELDS = {"meta_page_token", "gbp_refresh_token"}


@router.get("/api/clients/{cid}/marketing", dependencies=[Depends(admin_dep)])
def get_settings(cid: int):
    c = client(cid)
    out = {k: c.get(k) for k in SETTINGS}
    for k in SECRET_FIELDS:
        out[k] = "••••" + (c.get(k) or "")[-4:] if c.get(k) else ""
    out["consent_text"] = CONSENT_TEXT.format(biz=c["name"])
    pv = media.providers()
    out["connected"] = {"email": bool(channels.SES_FROM), "sms": bool(channels.TW_SID),
                        "google_veo": pv["google_ready"], "amazon_video": pv["amazon_video_ready"],
                        "public_url": bool(channels.PUBLIC_URL)}
    out["media"] = pv
    return out


@router.put("/api/clients/{cid}/marketing", dependencies=[Depends(admin_dep)])
def put_settings(cid: int, body: dict):
    client(cid)
    for k, v in body.items():
        if k in SETTINGS and not (k in SECRET_FIELDS and str(v).startswith("••••")):
            db.run(f"UPDATE clients SET {k}=? WHERE id=?", (int(v) if k == "auto_approve" else v, cid))
    db.audit("marketing.settings", cid)
    return get_settings(cid)


# ================= scheduler entry points =================
def every_10_min():
    import scripts
    scripts.poll_scenes()
    import textline
    return {"reviews": send_review_requests(), "published": publish_due(), "campaigns": send_campaigns(),
            "videos": poll_videos(), "daily_texts": textline.daily()}


def weekly_all():
    return {c["name"]: len(plan_week(c)) for c in db.rows("SELECT * FROM clients")}


def monthly_reports():
    return [build_report(c)["id"] for c in db.rows("SELECT * FROM clients")]

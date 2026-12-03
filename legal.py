"""Covenant agreements (legal & compliance).

- Template library: WOD service agreement, hosting/website terms, customer privacy policy, SMS terms,
  crew GPS/time-clock acknowledgment, camera notice, photo/video release, activity waiver, AI content policy.
- Fill-in from the client's info, edit, then send a signing link. Signing records: typed name, agreement
  checkbox, time, IP, browser, and a SHA-256 fingerprint of the exact text signed (tamper evidence).
- Public policy pages (/legal/<key>/privacy, /legal/<key>/sms-terms) linked from the client's website.
- Compliance center: checks consent records, opt-outs, signed crew acknowledgments, photo releases, etc.

These are starting-point templates, not legal advice. Have a Hawaii-licensed attorney review them
before real use, especially waivers and the service agreement.
"""
import hashlib
import html
import json
import os
import re
import secrets
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

import db

router = APIRouter()
DISCLAIMER = ("Template provided by West Oahu Digital as a starting point. It is not legal advice. "
              "Have a Hawaii-licensed attorney review before relying on it.")

db.conn().executescript("""
CREATE TABLE IF NOT EXISTS legal_docs(
  id INTEGER PRIMARY KEY, client_id INTEGER, template TEXT, title TEXT, body TEXT, signer_name TEXT, signer_email TEXT,
  signer_role TEXT, employee_id INTEGER, token TEXT UNIQUE, status TEXT DEFAULT 'draft', public INTEGER DEFAULT 0,
  created TEXT DEFAULT (datetime('now','localtime')), sent TEXT, signed TEXT);
CREATE TABLE IF NOT EXISTS signatures(
  id INTEGER PRIMARY KEY, doc_id INTEGER, typed_name TEXT, ip TEXT, user_agent TEXT, sha256 TEXT,
  signed TEXT DEFAULT (datetime('now','localtime')));
""")

T = {}  # key -> (title, who signs, audience, body)
T["service_agreement"] = ("West Oahu Digital Service Agreement", "client owner", "WOD ↔ client", """
This Service Agreement ("Agreement") is made on {{date}} between West Oahu Digital ("WOD") and {{business}} ("Client"), {{address}}.

1. SERVICES. WOD provides the services in the Client's plan: {{services_plan}}. Hardware installed at the Client's location: {{hardware}}.
2. FEES. Setup fee: ${{setup_fee}}, due on signing. Monthly fee: ${{monthly_fee}}, billed monthly in advance. Hawaii General Excise Tax is added where it applies. Third-party usage (AI, texting, ad spend) beyond the plan is billed at cost or as listed in the plan.
3. TERM. Month to month. Either party may cancel with 30 days' written notice. Fees already paid are not refundable except as required by law.
4. HARDWARE. {{hardware_ownership}} The Client keeps the box powered, connected and in a safe place.
5. CLIENT CONTENT & APPROVALS. The Client owns its business content, customer data and brand. WOD drafts posts, replies, ads and messages; the Client (or WOD with the Client's approval) approves before publishing. The Client confirms that facts, prices and offers it provides are true.
6. CUSTOMER MESSAGING. The Client will only message customers who gave consent, and will honor opt-outs. WOD's system records consent and handles STOP/unsubscribe requests.
7. DATA & SECURITY. WOD uses reasonable measures (access passwords, encrypted backups, audit logs) and will tell the Client without unreasonable delay if it learns of a security incident affecting Client data. On cancellation, WOD provides an export of the Client's data on request and deletes it after 30 days.
8. AI-GENERATED CONTENT. Some content is created with AI tools. WOD labels realistic AI video where platforms require it and does not create content impersonating real people without written permission.
9. NO GUARANTEES. WOD does not guarantee rankings, views, reviews, sales or results. Emergency features support, and never replace, official alerts and the Client's own safety plans.
10. LIABILITY. Each party's total liability under this Agreement is limited to the fees paid in the 3 months before the claim, except for amounts owed, willful misconduct, or where the law does not allow a limit.
11. GOVERNING LAW. Laws of the State of Hawaii.
""")
T["hosting_terms"] = ("Website & Hosting Terms", "client owner", "WOD ↔ client", """
Between West Oahu Digital ("WOD") and {{business}}, effective {{date}}.

1. WOD builds and hosts the Client's website at {{domain}} for ${{hosting_fee}}/month.
2. The Client owns its domain name, logo, photos and written content. If the Client leaves, WOD provides the site files and helps transfer the domain within 14 days of the request.
3. WOD keeps the site online with reasonable effort but does not guarantee uninterrupted uptime (internet, power and third-party outages happen).
4. The Client is responsible for the accuracy of prices, hours and claims on the site, and approves changes before they go live.
5. Content the Client provides must not infringe anyone's rights. Photos of customers require a signed photo release.
""")
T["privacy_policy"] = ("Privacy Policy", "", "public: posted on the website", """
{{business}} ("we") respects your privacy. Last updated {{date}}.

WHAT WE COLLECT: information you give us (name, phone, email, booking details, messages to our website assistant, waitlist sign-ups) and basic technical data (like your IP address) to keep our site secure.
HOW WE USE IT: to schedule and confirm appointments, answer questions, send texts or emails you agreed to receive, improve our service, and meet legal obligations.
TEXTS & EMAILS: we only send marketing texts or emails if you opted in. Reply STOP to texts or use the unsubscribe link in emails at any time. Message & data rates may apply.
SHARING: we don't sell your personal information. We share it only with service providers that help us run our business (for example website hosting, payments by Stripe, text messaging and email delivery), and when required by law.
PAYMENTS: payments are processed by Stripe; we don't store your full card number.
RETENTION: we keep information as long as needed for these purposes, then delete it.
YOUR CHOICES: to see, correct or delete your information, contact us at {{contact}}.
CONTACT: {{business}}, {{address}}, {{contact}}.
""")
T["sms_terms"] = ("Text Message Terms", "", "public: posted on the website", """
{{business}} text messages. Last updated {{date}}.

By opting in, you agree to receive marketing and informational text messages from {{business}} at the number you provided, up to {{sms_cap}} messages per month, plus one-time messages you request (like a waitlist alert or appointment reminder). Consent is not a condition of purchase.
Message & data rates may apply. Reply STOP to cancel at any time; reply HELP for help or contact {{contact}}.
Carriers are not liable for delayed or undelivered messages. See our Privacy Policy for how we handle your information.
""")
T["crew_gps"] = ("Crew App, GPS & Time-Clock Acknowledgment", "employee", "client ↔ employee", """
Employee: {{signer}} · Employer: {{business}} · Date: {{date}}

I understand that:
1. The WOD crew app records my clock-in and clock-out times for payroll.
2. When I tap clock in or clock out, the app records my location at that moment. It does NOT track my location at other times.
3. Job addresses and directions in the app are for work only.
4. If I opt in, I may receive emergency texts (tsunami, hurricane, closures). I can opt out in the app at any time.
5. I will report time accurately and tell my supervisor if a clock entry is wrong.
""")
T["camera_notice"] = ("Security Camera Notice & Acknowledgment", "employee", "client ↔ employee", """
Employee: {{signer}} · Employer: {{business}} · Date: {{date}}

{{business}} uses video security cameras at {{address}} to protect people and property. Cameras cover entrances, work areas and parking, and are never placed in restrooms, changing areas or other private spaces. Cameras do not record audio. Recordings are kept for about {{retention_days}} days unless needed for an incident, and are viewed only by authorized people. Signs are posted where cameras are in use.
I acknowledge I have read this notice.
""")
T["photo_release"] = ("Photo & Video Release", "customer or employee", "client ↔ person filmed", """
I, {{signer}}, give {{business}} permission to use photos, video and audio of me and/or my property ({{subject}}) recorded on or around {{date}}, including before/after footage, in its website, social media, ads and TV screens, without payment. I understand the footage may be edited, and that AI tools may be used to enhance it, but my likeness will not be used to create fake statements by me. I can ask in writing for future use to stop; content already published may remain online.
""")
T["waiver"] = ("Activity Participation Waiver (template)", "participant", "client ↔ customer", """
Participant: {{signer}} · Activity: {{activity}} · Provider: {{business}} · Date: {{date}}

I understand {{activity}} involves risks, including ocean conditions, weather, equipment and physical exertion, which can lead to injury. I confirm I am physically able to participate, will follow the guide's instructions, and will tell staff about any medical condition that could affect my safety. In case of emergency, I allow staff to seek medical help for me.
To the extent allowed by Hawaii law, I release {{business}} from claims for ordinary negligence arising from my participation. This does not release gross negligence or intentional misconduct.
Emergency contact: {{emergency_contact}}
""")
T["ai_policy"] = ("AI Content & Disclosure Policy", "client owner", "WOD ↔ client", """
{{business}} and West Oahu Digital agree, effective {{date}}:
1. AI helps draft posts, scripts, replies, images and videos. A person approves before anything is published.
2. Realistic AI-generated video or images are labeled with the platform's AI-content label.
3. No AI content impersonates a real person (including the owner or staff) without their written permission.
4. Before/after results, reviews, testimonials, prices and statistics are always real; AI is never used to fake them.
5. Paid partnerships and sponsored posts are disclosed (#ad or the platform's paid-partnership label).
""")
PUBLIC = {"privacy": "privacy_policy", "sms-terms": "sms_terms"}


def admin_dep(request: Request):
    from app import admin
    admin(request.headers.get("authorization", ""))


def fill(template, c, extra):
    import marketing
    v = {"date": datetime.now().strftime("%B %d, %Y"), "business": c["name"], "address": c.get("address") or c.get("city") or "Hawaii",
         "contact": c.get("owner_email") or c.get("phone") or "", "monthly_fee": f"{c.get('monthly_fee') or 0:,.2f}",
         "hosting_fee": f"{c.get('hosting_fee') or 0:,.2f}", "domain": c.get("custom_domain") or c.get("website") or "the Client's website",
         "sms_cap": str(marketing.SMS_CAP), "retention_days": "30", "setup_fee": "0.00",
         "services_plan": "website & hosting, AI marketing (drafts for approval), chat & booking, crew app, TV screens, emergency mode",
         "hardware": "WOD mini PC (and TV/cameras if listed)",
         "hardware_ownership": "Hardware stays the property of WOD and is returned on cancellation, unless the plan says the Client bought it.",
         "subject": "", "activity": "the activity", "emergency_contact": "", "signer": "________________"}
    v.update({k: str(x) for k, x in extra.items() if x not in (None, "")})
    return re.sub(r"\{\{(\w+)\}\}", lambda m: v.get(m.group(1), "________"), template).strip()


@router.get("/api/legal/templates", dependencies=[Depends(admin_dep)])
def templates():
    return [{"key": k, "title": t[0], "signer": t[1], "audience": t[2]} for k, t in T.items()]


class DocIn(BaseModel):
    template: str
    signer_name: str = Field("", max_length=100)
    signer_email: str = Field("", max_length=120)
    employee_id: int | None = None
    fields: dict = Field(default_factory=dict)


@router.post("/api/clients/{cid}/legal", dependencies=[Depends(admin_dep)])
def create_doc(cid: int, d: DocIn):
    c = db.row("SELECT * FROM clients WHERE id=?", (cid,))
    if not c or d.template not in T:
        raise HTTPException(404)
    title, role, audience, body = T[d.template]
    if d.employee_id and not d.signer_name:
        e = db.row("SELECT name FROM employees WHERE id=?", (d.employee_id,))
        d.signer_name = e["name"] if e else ""
    text = fill(body, c, {"signer": d.signer_name, **d.fields})
    public = int(audience.startswith("public"))
    did = db.run("INSERT INTO legal_docs(client_id,template,title,body,signer_name,signer_email,signer_role,employee_id,token,public,status) "
                 "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (cid, d.template, title, text, d.signer_name, d.signer_email, role, d.employee_id,
                                                   secrets.token_urlsafe(18), public, "published" if public else "draft"))
    if public:  # one live version per public policy
        db.run("UPDATE legal_docs SET status='replaced' WHERE client_id=? AND template=? AND id!=? AND status='published'", (cid, d.template, did))
    db.audit("legal.create", {"client": cid, "template": d.template})
    return get_doc(did)


@router.get("/api/clients/{cid}/legal", dependencies=[Depends(admin_dep)])
def list_docs(cid: int):
    return db.rows("SELECT id,template,title,signer_name,signer_role,status,public,created,sent,signed FROM legal_docs "
                   "WHERE client_id=? AND status!='replaced' ORDER BY id DESC", (cid,))


@router.get("/api/legal/{did}", dependencies=[Depends(admin_dep)])
def get_doc(did: int, request: Request = None):
    d = db.row("SELECT * FROM legal_docs WHERE id=?", (did,))
    if not d:
        raise HTTPException(404)
    d["signatures"] = db.rows("SELECT typed_name, ip, user_agent, sha256, signed FROM signatures WHERE doc_id=?", (did,))
    base = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
    d["sign_url"] = f"{base}/sign/{d['token']}" if not d["public"] else ""
    return d


class EditIn(BaseModel):
    body: str = Field(min_length=20, max_length=30000)


@router.put("/api/legal/{did}", dependencies=[Depends(admin_dep)])
def edit_doc(did: int, e: EditIn):
    d = db.row("SELECT * FROM legal_docs WHERE id=?", (did,))
    if not d:
        raise HTTPException(404)
    if d["status"] == "signed":
        raise HTTPException(409, "Signed documents can't be changed. Make a new one")
    db.run("UPDATE legal_docs SET body=? WHERE id=?", (e.body.strip(), did))
    return get_doc(did)


@router.post("/api/legal/{did}/send", dependencies=[Depends(admin_dep)])
def send(did: int, request: Request):
    import channels
    d = get_doc(did)
    if d["public"] or d["status"] == "signed":
        raise HTTPException(400, "Nothing to sign")
    base = os.getenv("PUBLIC_BASE_URL", "").rstrip("/") or str(request.base_url).rstrip("/")
    url = f"{base}/sign/{d['token']}"
    emailed = False
    if d["signer_email"]:
        c = db.row("SELECT name FROM clients WHERE id=?", (d["client_id"],))
        channels.send_email(d["signer_email"], f"Please review & sign: {d['title']}",
                            f"Aloha {d['signer_name'] or ''},\n\n{c['name']} sent you \"{d['title']}\" to review and sign:\n{url}\n\nMahalo!")
        emailed = True
    db.run("UPDATE legal_docs SET status='sent', sent=datetime('now','localtime') WHERE id=?", (did,))
    return {"url": url, "emailed": emailed}


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>body{{margin:0;font:17px/1.6 system-ui,sans-serif;background:#fbf8f3;color:#0b1f1e}}main{{max-width:720px;margin:auto;padding:28px 20px}}
h1{{font-size:26px;color:#0b5f59;line-height:1.2}}.doc{{background:#fff;border-radius:16px;padding:22px;white-space:pre-wrap;box-shadow:0 4px 20px rgba(0,0,0,.06)}}
.small{{font-size:13px;color:#5b6b69}}input[type=text]{{width:100%;box-sizing:border-box;padding:13px;border:1px solid #cbd5e1;border-radius:12px;font:inherit;margin:8px 0}}
button{{padding:14px 20px;border:0;border-radius:12px;background:#0b5f59;color:#fff;font:700 17px system-ui;width:100%}}.ok{{background:#dcfce7;border-radius:12px;padding:14px;margin-top:14px}}
@media print{{button,form{{display:none}}}}</style></head><body><main>{inner}</main></body></html>"""


@router.get("/sign/{token}", response_class=HTMLResponse)
def sign_page(token: str):
    d = db.row("SELECT * FROM legal_docs WHERE token=? AND public=0", (token,))
    if not d or d["status"] == "replaced":
        raise HTTPException(404)
    c = db.row("SELECT name FROM clients WHERE id=?", (d["client_id"],))
    e = html.escape
    if d["status"] == "signed":
        s = db.row("SELECT * FROM signatures WHERE doc_id=? ORDER BY id DESC", (d["id"],))
        inner = (f"<h1>{e(d['title'])}</h1><div class='doc'>{e(d['body'])}</div><div class='ok'>✅ Signed by <b>{e(s['typed_name'])}</b> on {e(s['signed'])} "
                 f"(HST)<br><span class='small'>Document fingerprint (SHA-256): {e(s['sha256'])}</span></div><p class='small'>Print or save this page for your records.</p>")
    else:
        inner = (f"<div class='small'>{e(c['name'])} · please review</div><h1>{e(d['title'])}</h1><div class='doc'>{e(d['body'])}</div>"
                 f"<form method='post' action='/sign/{e(token)}'><p><label><input type='checkbox' name='agree' value='1' required> "
                 f"I have read this document and agree to sign it electronically.</label></p>"
                 f"<label>Type your full legal name to sign</label><input type='text' name='name' required maxlength='100' autocomplete='name' value='{e(d['signer_name'] or '')}'>"
                 f"<button>Sign</button><p class='small'>Your typed name, the date and time, your IP address and a fingerprint of this exact text are saved as your signature record.</p></form>")
    return PAGE.format(title=e(d["title"]), inner=inner)


@router.post("/sign/{token}", response_class=HTMLResponse)
async def sign(token: str, request: Request):
    from app import rate_limit
    ip = rate_limit(request, limit=10)
    form = await request.form()
    d = db.row("SELECT * FROM legal_docs WHERE token=? AND public=0", (token,))
    if not d or d["status"] in ("signed", "replaced"):
        raise HTTPException(404)
    name = str(form.get("name", "")).strip()[:100]
    if form.get("agree") != "1" or len(name) < 2:
        raise HTTPException(400, "Check the box and type your full name to sign")
    db.run("INSERT INTO signatures(doc_id,typed_name,ip,user_agent,sha256) VALUES(?,?,?,?,?)",
           (d["id"], name, ip, request.headers.get("user-agent", "")[:300], sha(d["body"])))
    db.run("UPDATE legal_docs SET status='signed', signed=datetime('now','localtime'), signer_name=? WHERE id=?", (name, d["id"]))
    db.audit("legal.signed", {"doc": d["id"], "ip": ip})
    return sign_page(token)


@router.get("/legal/{key}/{page}", response_class=HTMLResponse)
def public_policy(key: str, page: str):
    from app import client_by_key
    c = client_by_key(key)
    if page not in PUBLIC:
        raise HTTPException(404)
    d = db.row("SELECT * FROM legal_docs WHERE client_id=? AND template=? AND status='published' ORDER BY id DESC", (c["id"], PUBLIC[page]))
    if not d:
        raise HTTPException(404, "Not published yet")
    return PAGE.format(title=html.escape(d["title"]), inner=f"<h1>{html.escape(d['title'])}</h1><div class='doc'>{html.escape(d['body'])}</div>")


def published_policies(cid):
    return {p: bool(db.row("SELECT id FROM legal_docs WHERE client_id=? AND template=? AND status='published'", (cid, t))) for p, t in PUBLIC.items()}


# ---------------- compliance center ----------------
@router.get("/api/clients/{cid}/compliance", dependencies=[Depends(admin_dep)])
def compliance(cid: int):
    c = db.row("SELECT * FROM clients WHERE id=?", (cid,))
    q = lambda sql, *a: db.row(sql, a)["n"]
    pol = published_policies(cid)
    signed = lambda t: q("SELECT COUNT(*) n FROM legal_docs WHERE client_id=? AND template=? AND status='signed'", cid, t)
    emps = db.rows("SELECT id, name FROM employees WHERE active=1")
    gps_ok = {r["employee_id"] for r in db.rows("SELECT employee_id FROM legal_docs WHERE client_id=? AND template='crew_gps' AND status='signed'", (cid,))}
    sms_subs = q("SELECT COUNT(*) n FROM customers WHERE client_id=? AND sms_opt_in=1", cid)
    no_record = q("SELECT COUNT(*) n FROM customers WHERE client_id=? AND sms_opt_in=1 AND (consent_at IS NULL OR consent_source IS NULL OR consent_source='')", cid)
    cams = q("SELECT COUNT(*) n FROM legal_docs WHERE client_id=? AND template='camera_notice'", cid)
    real_scenes = q("SELECT COUNT(*) n FROM script_scenes m JOIN scripts s ON s.id=m.script_id WHERE s.client_id=? AND m.provider IN ('upload','teleprompter')", cid)
    checks = [
        ("Service agreement signed", signed("service_agreement") > 0, "Send the WOD Service Agreement for signature."),
        ("AI content policy signed", signed("ai_policy") > 0, "Send the AI Content & Disclosure Policy."),
        ("Privacy policy published", pol["privacy"], "Create the Privacy Policy. It goes live on their website footer automatically."),
        ("SMS terms published", pol["sms-terms"], "Create the Text Message Terms (needed for carrier A2P 10DLC approval)."),
        (f"Every text subscriber has a consent record ({sms_subs} subscribers)", no_record == 0, f"{no_record} subscribers lack how/when they agreed. Fix or remove them."),
        (f"Crew acknowledged GPS/time clock ({len(gps_ok & {e['id'] for e in emps})}/{len(emps)})", all(e["id"] in gps_ok for e in emps),
         "Send each employee the Crew App, GPS & Time-Clock Acknowledgment."),
        ("Photo releases on file for real customer footage", real_scenes == 0 or signed("photo_release") > 0,
         "Uploaded real footage exists. Get a Photo & Video Release from anyone identifiable."),
        ("Camera notice (if cameras installed)", True if not cams else signed("camera_notice") > 0, "Have employees sign the camera notice."),
        ("Off-site backups on", bool(os.getenv("BACKUP_BUCKET")), "Set BACKUP_BUCKET so data survives a dead box."),
        ("Emergency plan filled in", bool(c.get("assembly_point") and c.get("lat")), "Add the assembly point and location in Screens → Emergency."),
    ]
    out = [{"item": i, "ok": bool(ok), "fix": f} for i, ok, f in checks]
    return {"score": round(100 * sum(x["ok"] for x in out) / len(out)), "checks": out, "disclaimer": DISCLAIMER}

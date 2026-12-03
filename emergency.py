"""Emergency-ready box (hurricanes, tsunamis, floods, power/internet outages).

- Every 5 minutes the box checks official National Weather Service alerts for the shop's location
  (api.weather.gov, free, no key). Tsunami, hurricane, tropical storm and flash flood WARNINGS can turn
  emergency mode on automatically (owner's choice).
- Emergency mode: the shop TV and website switch to a full-screen notice (closure/what to do,
  assembly point, shelter info, 911 and official sources). Works on the shop's local network even if
  the internet is down, because the box serves it from localhost.
- Crew who opted in get a text; everyone sees a banner in the crew app with "I'm safe" / "I need help",
  and the staff board shows who has checked in.
This supports, but never replaces, official alerts and instructions. Always follow Civil Defense / NWS.
"""
import json
import os
import urllib.request
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

import db

router = APIRouter()
MOCK = os.getenv("ERGO_MOCK", "0") == "1"
UA = os.getenv("NWS_USER_AGENT", "WestOahuDigital emergency board (contact: admin@example.com)")
AUTO_EVENTS = ("Tsunami Warning", "Hurricane Warning", "Tropical Storm Warning", "Flash Flood Warning", "Extreme Wind Warning")
SHOW_EVENTS = AUTO_EVENTS + ("Tsunami Advisory", "Tsunami Watch", "Hurricane Watch", "Tropical Storm Watch", "Flash Flood Watch",
                             "Flood Advisory", "High Surf Warning", "High Wind Warning", "Brush Fire", "Red Flag Warning", "Civil Emergency Message")
OFFICIAL = [("911", "Emergency: call 911"), ("HNL Alert", "text HNLALERT to 888777"), ("NWS Honolulu", "weather.gov/hfo"),
            ("Honolulu DEM", "honolulu.gov/dem"), ("HI-EMA", "dod.hawaii.gov/hiema")]

db.conn().executescript("""
CREATE TABLE IF NOT EXISTS nws_alerts(
  id TEXT PRIMARY KEY, event TEXT, headline TEXT, area TEXT, severity TEXT, onset TEXT, expires TEXT,
  instruction TEXT, point TEXT, seen TEXT DEFAULT (datetime('now','localtime')));
CREATE TABLE IF NOT EXISTS safety_checks(
  id INTEGER PRIMARY KEY, client_id INTEGER, employee_id INTEGER, status TEXT, note TEXT, lat REAL, lng REAL,
  created TEXT DEFAULT (datetime('now','localtime')));
""")
_c = {r["name"] for r in db.rows("PRAGMA table_info(clients)")}
for col, ddl in (("emergency_on", "INTEGER DEFAULT 0"), ("emergency_message", "TEXT"), ("emergency_auto", "INTEGER DEFAULT 1"),
                 ("emergency_by", "TEXT"), ("emergency_since", "TEXT"), ("emergency_notify_crew", "INTEGER DEFAULT 0"),
                 ("assembly_point", "TEXT"), ("shelter_info", "TEXT"), ("emergency_contacts", "TEXT"),
                 ("lat", "REAL"), ("lng", "REAL"), ("alerts_checked", "TEXT"), ("emergency_gbp", "INTEGER DEFAULT 0"),
                 ("gbp_note", "TEXT")):
    if col not in _c:
        db.run(f"ALTER TABLE clients ADD COLUMN {col} {ddl}")
if "emergency_texts" not in {r["name"] for r in db.rows("PRAGMA table_info(employees)")}:
    db.run("ALTER TABLE employees ADD COLUMN emergency_texts INTEGER DEFAULT 0")


def admin_dep(request: Request):
    from app import admin
    admin(request.headers.get("authorization", ""))


# ---------------- NWS alerts ----------------
def fetch_alerts(lat, lng):
    if MOCK:
        return []
    url = f"https://api.weather.gov/alerts/active?point={lat:.4f},{lng:.4f}" if lat and lng else "https://api.weather.gov/alerts/active?area=HI"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/geo+json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        feats = json.loads(r.read()).get("features", [])
    return [{"id": f["properties"]["id"], "event": f["properties"].get("event", ""), "headline": f["properties"].get("headline") or "",
             "area": f["properties"].get("areaDesc", ""), "severity": f["properties"].get("severity", ""),
             "onset": f["properties"].get("onset") or f["properties"].get("effective") or "",
             "expires": f["properties"].get("ends") or f["properties"].get("expires") or "",
             "instruction": (f["properties"].get("instruction") or "")[:1500]} for f in feats]


def active_for(c):
    point = f"{c.get('lat') or ''},{c.get('lng') or ''}"
    now = datetime.now().astimezone().isoformat()
    rows = db.rows("SELECT * FROM nws_alerts WHERE point=? AND (expires='' OR expires > ?) ORDER BY onset DESC", (point, now))
    return [a for a in rows if a["event"] in SHOW_EVENTS or "Warning" in a["event"]]


def poll_alerts(fetch=fetch_alerts):
    """Runs every 5 minutes from the scheduler. Safe to call offline: keeps the last known alerts."""
    results = {}
    for c in db.rows("SELECT * FROM clients"):
        point = f"{c.get('lat') or ''},{c.get('lng') or ''}"
        try:
            alerts = fetch(c.get("lat"), c.get("lng"))
        except Exception as e:  # noqa: BLE001  (offline, NWS down…)
            results[c["name"]] = f"offline: {str(e)[:80]}"
            continue
        db.run("DELETE FROM nws_alerts WHERE point=?", (point,))
        for a in alerts:
            db.run("INSERT OR REPLACE INTO nws_alerts(id,event,headline,area,severity,onset,expires,instruction,point) VALUES(?,?,?,?,?,?,?,?,?)",
                   (a["id"], a["event"], a["headline"], a["area"], a["severity"], a["onset"], a["expires"], a["instruction"], point))
        db.run("UPDATE clients SET alerts_checked=datetime('now','localtime') WHERE id=?", (c["id"],))
        auto = [a for a in active_for(c) if a["event"] in AUTO_EVENTS]
        if c.get("emergency_auto") and auto and not c.get("emergency_on"):
            set_mode(c["id"], True, f"{auto[0]['event']} in effect. {c['name']} is closed. Follow official instructions and stay safe.", "auto")
        elif c.get("emergency_on") and c.get("emergency_by") == "auto" and not auto:
            set_mode(c["id"], False, "", "auto")
        results[c["name"]] = [a["event"] for a in active_for(c)]
    return results


# ---------------- mode on/off ----------------
def set_mode(cid, on, message="", by="owner"):
    c = db.row("SELECT * FROM clients WHERE id=?", (cid,))
    if not c:
        raise HTTPException(404)
    db.run("UPDATE clients SET emergency_on=?, emergency_message=?, emergency_by=?, emergency_since=? WHERE id=?",
           (int(on), message or c.get("emergency_message") or "", by, datetime.now().strftime("%Y-%m-%d %H:%M") if on else None, cid))
    db.audit("emergency." + ("on" if on else "off"), {"client": cid, "by": by})
    if on:
        db.run("DELETE FROM safety_checks WHERE client_id=?", (cid,))  # fresh check-in round
        if c.get("emergency_notify_crew"):
            notify_crew(cid, message)
    if c.get("emergency_gbp"):
        db.run("UPDATE clients SET gbp_note=? WHERE id=?", (gbp_open_status(c, closed=on), cid))
    import textline
    textline.notify(cid, "emergency", ("🚨 Emergency mode ON" + (f" ({by})" if by != "owner" else "") + f": {message or c.get('emergency_message') or ''}"
                                       " Text 'is everyone safe' for crew check-ins.") if on else "Emergency mode is OFF. Normal hours are back on the TV and website.")
    return status(cid)


def gbp_open_status(c, closed):
    """Marks the Google Business Profile 'Temporarily closed' (or open again). Needs Google connected + API approval."""
    if MOCK:
        return f"Google: marked {'temporarily closed' if closed else 'open'} (test mode)"
    loc = c.get("gbp_location") or ""
    if "/locations/" not in loc:
        return "Google: not connected (connect Google in Marketing → Social)"
    try:
        import social
        tok = social.google_token(c["id"])
        body = json.dumps({"openInfo": {"status": "CLOSED_TEMPORARILY" if closed else "OPEN"}}).encode()
        req = urllib.request.Request(f"https://mybusinessbusinessinformation.googleapis.com/v1/locations/{loc.split('/locations/')[1]}"
                                     "?updateMask=openInfo.status", data=body, method="PATCH",
                                     headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=20).read()
        db.audit("emergency.gbp", {"client": c["id"], "closed": closed})
        return f"Google: marked {'temporarily closed' if closed else 'open'} at {datetime.now():%-I:%M %p}"
    except Exception as e:  # noqa: BLE001
        return f"Google update failed: {str(e)[:120]}. Update it by hand in Google Business Profile"


def notify_crew(cid, message):
    import channels
    import marketing
    c = db.row("SELECT * FROM clients WHERE id=?", (cid,))
    sent = 0
    for e in db.rows("SELECT * FROM employees WHERE active=1 AND emergency_texts=1 AND phone!=''"):
        phone = marketing.norm_phone(e["phone"])
        if phone:
            channels.send_sms(phone, f"{c['name']} EMERGENCY: {message[:300]} Open the crew app and tap I'm safe. Reply STOP to opt out.")
            sent += 1
    db.audit("emergency.crew_texts", {"client": cid, "sent": sent})
    return sent


def status(cid):
    c = db.row("SELECT * FROM clients WHERE id=?", (cid,))
    checks = db.rows("SELECT s.*, e.name FROM safety_checks s JOIN employees e ON e.id=s.employee_id WHERE s.client_id=? "
                     "AND s.id IN (SELECT MAX(id) FROM safety_checks WHERE client_id=? GROUP BY employee_id)", (cid, cid))
    crew = db.rows("SELECT id, name, emergency_texts FROM employees WHERE active=1")
    by_emp = {x["employee_id"]: x for x in checks}
    return {
        "on": bool(c.get("emergency_on")), "message": c.get("emergency_message") or "", "by": c.get("emergency_by"),
        "since": c.get("emergency_since"), "auto": bool(c.get("emergency_auto")), "notify_crew": bool(c.get("emergency_notify_crew")),
        "assembly_point": c.get("assembly_point") or "", "shelter_info": c.get("shelter_info") or "",
        "contacts": c.get("emergency_contacts") or "", "lat": c.get("lat"), "lng": c.get("lng"),
        "alerts": [{k: a[k] for k in ("event", "headline", "area", "severity", "expires", "instruction")} for a in active_for(c)],
        "checked": c.get("alerts_checked"), "official": OFFICIAL, "gbp": bool(c.get("emergency_gbp")), "gbp_note": c.get("gbp_note") or "",
        "crew": [{"name": e["name"], "texts": bool(e["emergency_texts"]), "status": (by_emp.get(e["id"]) or {}).get("status", "unknown"),
                  "at": (by_emp.get(e["id"]) or {}).get("created", "")[11:16], "note": (by_emp.get(e["id"]) or {}).get("note", "")} for e in crew],
    }


class Settings(BaseModel):
    assembly_point: str = Field("", max_length=200)
    shelter_info: str = Field("", max_length=400)
    emergency_contacts: str = Field("", max_length=600)
    emergency_auto: bool = True
    emergency_notify_crew: bool = False
    emergency_gbp: bool = False
    lat: float | None = Field(None, ge=18, le=23)
    lng: float | None = Field(None, ge=-161, le=-154)


@router.get("/api/clients/{cid}/emergency", dependencies=[Depends(admin_dep)])
def get_status(cid: int):
    return status(cid)


@router.put("/api/clients/{cid}/emergency", dependencies=[Depends(admin_dep)])
def put_settings(cid: int, s: Settings):
    db.run("UPDATE clients SET assembly_point=?, shelter_info=?, emergency_contacts=?, emergency_auto=?, emergency_notify_crew=?, lat=?, lng=?, emergency_gbp=? WHERE id=?",
           (s.assembly_point, s.shelter_info, s.emergency_contacts, int(s.emergency_auto), int(s.emergency_notify_crew), s.lat, s.lng, int(s.emergency_gbp), cid))
    return status(cid)


class ModeIn(BaseModel):
    on: bool
    message: str = Field("", max_length=300)


@router.post("/api/clients/{cid}/emergency/mode", dependencies=[Depends(admin_dep)])
def mode(cid: int, m: ModeIn):
    return set_mode(cid, m.on, m.message or ("We're closed due to an emergency. Follow official instructions and stay safe." if m.on else ""))


@router.post("/api/clients/{cid}/emergency/notify-crew", dependencies=[Depends(admin_dep)])
def notify(cid: int, m: ModeIn):
    return {"sent": notify_crew(cid, m.message or "Emergency. Check in on the crew app.")}


@router.post("/api/emergency/check-now", dependencies=[Depends(admin_dep)])
def check_now():
    return poll_alerts()


# ---------------- crew side ----------------
class SafeIn(BaseModel):
    status: str = Field(pattern="^(safe|help)$")
    note: str = Field("", max_length=200)
    lat: float | None = None
    lng: float | None = None


@router.post("/api/crew/safety")
def crew_safety(s: SafeIn, request: Request):
    import crew
    e = crew.employee(request.headers.get("x-crew-token", ""))
    active = db.rows("SELECT id FROM clients WHERE emergency_on=1")
    if not active:
        return {"ok": False, "say": "There's no emergency right now."}
    for c in active:
        db.run("INSERT INTO safety_checks(client_id,employee_id,status,note,lat,lng) VALUES(?,?,?,?,?,?)",
               (c["id"], e["id"], s.status, s.note, s.lat, s.lng))
    db.audit("emergency.checkin", {"emp": e["id"], "status": s.status})
    return {"ok": True, "say": "Thanks, your team knows you're safe." if s.status == "safe" else "Your team has been told you need help. If you're in danger, call 911."}


class OptIn(BaseModel):
    on: bool


@router.post("/api/crew/emergency-texts")
def crew_optin(o: OptIn, request: Request):
    import crew
    e = crew.employee(request.headers.get("x-crew-token", ""))
    db.run("UPDATE employees SET emergency_texts=? WHERE id=?", (int(o.on), e["id"]))
    return {"ok": True, "on": o.on}


@router.get("/api/crew/emergency")
def crew_emergency(request: Request):
    import crew
    e = crew.employee(request.headers.get("x-crew-token", ""))
    on = db.row("SELECT name, emergency_message, assembly_point FROM clients WHERE emergency_on=1 LIMIT 1")
    return {"on": bool(on), "business": on["name"] if on else "", "message": on["emergency_message"] if on else "",
            "assembly_point": on["assembly_point"] if on else "", "texts": bool(e.get("emergency_texts"))}


# ---------------- protection health (continuity & security) ----------------
@router.get("/api/protection", dependencies=[Depends(admin_dep)])
def protection():
    import shutil
    from pathlib import Path
    from app import ADMIN_TOKEN
    bdir = Path(os.getenv("BACKUP_DIR", "backups"))
    backups = sorted(bdir.glob("wod-*.db")) if bdir.exists() else []
    last = datetime.fromtimestamp(backups[-1].stat().st_mtime) if backups else None
    disk = shutil.disk_usage(os.path.dirname(os.path.abspath(db.DB_PATH)) or ".")
    fails = db.row("SELECT COUNT(*) n FROM audit WHERE action='crew.login_fail' AND created >= datetime('now','-1 day')")["n"]
    checked = db.row("SELECT MAX(alerts_checked) m FROM clients")["m"]
    checks = [
        ("Nightly backup ran in the last 36 hours", bool(last and (datetime.now() - last).total_seconds() < 36 * 3600),
         f"Last backup: {last:%b %d %-I:%M %p}" if last else "No backups yet. The scheduler runs them at 2:30am"),
        ("Off-site backup copy (S3)", bool(os.getenv("BACKUP_BUCKET")), "Set BACKUP_BUCKET so a stolen/flooded box doesn't lose data"),
        ("Strong admin password", len(ADMIN_TOKEN) >= 24, "Use the long random ADMIN_TOKEN the installer made"),
        ("Remote access through Cloudflare Tunnel (no open ports)", bool(os.getenv("TUNNEL_TOKEN") or os.getenv("PUBLIC_BASE_URL", "").startswith("https")),
         "Set up the tunnel and add a Cloudflare Access email login in front of the dashboard"),
        ("Disk space OK", disk.free / disk.total > 0.15, f"{disk.free / 1e9:.0f} GB free of {disk.total / 1e9:.0f} GB"),
        ("Official alerts checked in the last 15 minutes", bool(checked and (datetime.now() - datetime.fromisoformat(checked)).total_seconds() < 900),
         f"Last check: {checked or 'never'}. Set each client's location in Screens → Emergency"),
        ("No suspicious crew login failures (24h)", fails < 10, f"{fails} failed crew logins in 24h"),
        ("Battery backup (UPS) on box + router", None, "Manual check: a ~$60–100 UPS keeps the box, router and TV up through short outages"),
        ("Cellular backup internet", None, "Optional: a hotspot or LTE router keeps alerts and texts working if cable internet drops"),
    ]
    out = [{"item": i, "ok": ok, "note": n} for i, ok, n in checks]
    auto = [x for x in out if x["ok"] is not None]
    return {"score": round(100 * sum(1 for x in auto if x["ok"]) / len(auto)), "checks": out}

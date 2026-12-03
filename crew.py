"""Crew & jobs: employees, job dispatch with directions, GPS clock in/out, payroll hours,
and a prospect 'job finder' that finds West Side businesses that need WOD's help."""
import hashlib
import hmac
import json
import os
import secrets
import urllib.parse
import urllib.request
from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

import db
import ergo

router = APIRouter()
SECRET = os.getenv("CREW_SECRET", secrets.token_hex(16))
PLACES_KEY = os.getenv("GOOGLE_PLACES_KEY", "")

db.conn().executescript("""
CREATE TABLE IF NOT EXISTS employees(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, phone TEXT, pin_hash TEXT, hourly_rate REAL DEFAULT 0,
  active INTEGER DEFAULT 1, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY, client_id INTEGER, title TEXT NOT NULL, address TEXT, notes TEXT,
  employee_id INTEGER, date TEXT, start_time TEXT, status TEXT DEFAULT 'scheduled',
  created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS timeclock(
  id INTEGER PRIMARY KEY, employee_id INTEGER, job_id INTEGER, clock_in TEXT, clock_out TEXT,
  in_lat REAL, in_lng REAL, out_lat REAL, out_lng REAL, note TEXT);
CREATE TABLE IF NOT EXISTS prospects(
  id INTEGER PRIMARY KEY, name TEXT, address TEXT, phone TEXT, website TEXT, rating REAL,
  reviews INTEGER, maps_url TEXT UNIQUE, score INTEGER, reasons TEXT, pitch TEXT,
  status TEXT DEFAULT 'new', created TEXT DEFAULT CURRENT_TIMESTAMP);
""")


def _admin():
    from app import admin
    return admin


def admin_dep(authorization: str = Header(default="")):
    _admin()(authorization)


def maps_link(address):
    return "https://www.google.com/maps/dir/?api=1&destination=" + urllib.parse.quote(address or "")


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------- employees ----------------
def hash_pin(pin):
    salt = secrets.token_hex(8)
    return salt + "$" + hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), 100_000).hex()


def check_pin(pin, stored):
    salt, h = stored.split("$")
    return hmac.compare_digest(h, hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), 100_000).hex())


class EmployeeIn(BaseModel):
    name: str
    phone: str = ""
    pin: str = Field(pattern=r"^\d{4,8}$")
    hourly_rate: float = 0


@router.post("/api/employees", dependencies=[Depends(admin_dep)])
def add_employee(e: EmployeeIn):
    eid = db.run("INSERT INTO employees(name,phone,pin_hash,hourly_rate) VALUES(?,?,?,?)",
                 (e.name, e.phone, hash_pin(e.pin), e.hourly_rate))
    db.audit("employee.add", e.name)
    return {"id": eid}


@router.get("/api/employees", dependencies=[Depends(admin_dep)])
def list_employees():
    out = db.rows("SELECT id,name,phone,hourly_rate,active FROM employees ORDER BY name")
    for e in out:
        on = db.row("SELECT t.clock_in, j.title FROM timeclock t LEFT JOIN jobs j ON j.id=t.job_id "
                    "WHERE t.employee_id=? AND t.clock_out IS NULL", (e["id"],))
        e["on_clock"] = on
    return out


@router.post("/api/employees/{eid}/deactivate", dependencies=[Depends(admin_dep)])
def deactivate(eid: int):
    db.run("UPDATE employees SET active=0 WHERE id=?", (eid,))
    return {"ok": True}


# ---------------- jobs (dispatch) ----------------
class JobIn(BaseModel):
    title: str
    client_id: int | None = None
    address: str = ""
    notes: str = ""
    employee_id: int | None = None
    customer_id: int | None = None
    date: str = ""
    start_time: str = ""


@router.post("/api/jobs", dependencies=[Depends(admin_dep)])
def add_job(j: JobIn):
    jid = db.run("INSERT INTO jobs(client_id,title,address,notes,employee_id,customer_id,date,start_time) VALUES(?,?,?,?,?,?,?,?)",
                 (j.client_id, j.title, j.address, j.notes, j.employee_id, j.customer_id,
                  j.date or datetime.now().strftime("%Y-%m-%d"), j.start_time))
    db.audit("job.add", j.title)
    return {"id": jid}


@router.get("/api/jobs", dependencies=[Depends(admin_dep)])
def list_jobs(date: str = ""):
    sql = ("SELECT j.*, e.name AS employee, c.name AS client FROM jobs j LEFT JOIN employees e ON e.id=j.employee_id "
           "LEFT JOIN clients c ON c.id=j.client_id")
    out = db.rows(sql + (" WHERE j.date=?" if date else "") + " ORDER BY j.date, j.start_time", (date,) if date else ())
    for j in out:
        j["directions"] = maps_link(j["address"])
    return out


@router.post("/api/jobs/{jid}/status", dependencies=[Depends(admin_dep)])
def job_status(jid: int, body: dict):
    db.run("UPDATE jobs SET status=? WHERE id=?", (body.get("status", "scheduled"), jid))
    if body.get("status") == "done":
        import marketing
        marketing.on_job_done(jid)
    return {"ok": True}


@router.get("/api/timesheets", dependencies=[Depends(admin_dep)])
def timesheets(start: str = "", end: str = ""):
    start = start or datetime.now().strftime("%Y-%m-01")
    end = end or "9999"
    rows = db.rows("""SELECT t.*, e.name, e.hourly_rate, j.title, j.address FROM timeclock t
                      JOIN employees e ON e.id=t.employee_id LEFT JOIN jobs j ON j.id=t.job_id
                      WHERE substr(t.clock_in,1,10) BETWEEN ? AND ? ORDER BY t.clock_in DESC""", (start, end))
    totals = {}
    for r in rows:
        out = r["clock_out"] or now()
        hrs = (datetime.fromisoformat(out) - datetime.fromisoformat(r["clock_in"])).total_seconds() / 3600
        r["hours"] = round(hrs, 2)
        r["map_in"] = f"https://maps.google.com/?q={r['in_lat']},{r['in_lng']}" if r["in_lat"] else None
        t = totals.setdefault(r["name"], {"hours": 0, "pay": 0})
        t["hours"] = round(t["hours"] + hrs, 2)
        t["pay"] = round(t["hours"] * (r["hourly_rate"] or 0), 2)
    return {"start": start, "entries": rows, "totals": totals}


# ---------------- employee app (PIN login) ----------------
def make_token(eid):
    sig = hmac.new(SECRET.encode(), str(eid).encode(), "sha256").hexdigest()[:32]
    return f"{eid}.{sig}"


def employee(x_crew_token: str = Header(default="")):
    try:
        eid, sig = x_crew_token.split(".")
        ok = hmac.compare_digest(sig, hmac.new(SECRET.encode(), eid.encode(), "sha256").hexdigest()[:32])
    except ValueError:
        ok = False
    e = ok and db.row("SELECT * FROM employees WHERE id=? AND active=1", (int(eid),))
    if not e:
        raise HTTPException(401, "Please log in again")
    return e


class PinIn(BaseModel):
    name: str
    pin: str


@router.post("/api/crew/login")
def crew_login(p: PinIn, request: Request):
    from app import rate_limit
    ip = rate_limit(request, limit=8)
    e = db.row("SELECT * FROM employees WHERE lower(name)=lower(?) AND active=1", (p.name.strip(),))
    if not e or not check_pin(p.pin, e["pin_hash"]):
        db.audit("crew.login_fail", p.name, ip)
        raise HTTPException(401, "Wrong name or PIN")
    return {"token": make_token(e["id"]), "name": e["name"]}


@router.get("/api/crew/today")
def crew_today(e=Depends(employee)):
    today = datetime.now().strftime("%Y-%m-%d")
    jobs = db.rows("SELECT j.*, c.name AS client, c.phone AS client_phone FROM jobs j LEFT JOIN clients c ON c.id=j.client_id "
                   "WHERE j.employee_id=? AND (j.date=? OR (j.date<? AND j.status!='done')) ORDER BY j.date, j.start_time",
                   (e["id"], today, today))
    for j in jobs:
        j["directions"] = maps_link(j["address"])
    on = db.row("SELECT * FROM timeclock WHERE employee_id=? AND clock_out IS NULL", (e["id"],))
    return {"name": e["name"], "jobs": jobs, "on_clock": on}


class ClockIn(BaseModel):
    job_id: int | None = None
    lat: float | None = None
    lng: float | None = None
    note: str = ""


@router.post("/api/crew/clock-in")
def clock_in(c: ClockIn, e=Depends(employee)):
    if db.row("SELECT id FROM timeclock WHERE employee_id=? AND clock_out IS NULL", (e["id"],)):
        raise HTTPException(409, "You're already clocked in")
    tid = db.run("INSERT INTO timeclock(employee_id,job_id,clock_in,in_lat,in_lng,note) VALUES(?,?,?,?,?,?)",
                 (e["id"], c.job_id, now(), c.lat, c.lng, c.note))
    if c.job_id:
        db.run("UPDATE jobs SET status='in_progress' WHERE id=? AND employee_id=?", (c.job_id, e["id"]))
    db.audit("crew.clock_in", {"emp": e["id"], "job": c.job_id, "lat": c.lat, "lng": c.lng})
    return {"ok": True, "id": tid}


@router.post("/api/crew/clock-out")
def clock_out(c: ClockIn, e=Depends(employee)):
    t = db.row("SELECT * FROM timeclock WHERE employee_id=? AND clock_out IS NULL", (e["id"],))
    if not t:
        raise HTTPException(409, "You're not clocked in")
    db.run("UPDATE timeclock SET clock_out=?, out_lat=?, out_lng=?, note=trim(coalesce(note,'')||' '||?) WHERE id=?",
           (now(), c.lat, c.lng, c.note, t["id"]))
    if t["job_id"] and c.note.lower().startswith("done"):
        db.run("UPDATE jobs SET status='done' WHERE id=?", (t["job_id"],))
    db.audit("crew.clock_out", {"emp": e["id"], "lat": c.lat, "lng": c.lng})
    return {"ok": True}


@router.post("/api/crew/jobs/{jid}/done")
def crew_done(jid: int, e=Depends(employee)):
    db.run("UPDATE jobs SET status='done' WHERE id=? AND employee_id=?", (jid, e["id"]))
    import marketing
    marketing.on_job_done(jid)
    return {"ok": True}


# ---------------- job finder (prospects) ----------------
class FindIn(BaseModel):
    query: str = "restaurants in Kapolei HI"
    max_results: int = Field(20, ge=1, le=20)


def score(p):
    s, why = 0, []
    if not p.get("website"):
        s += 3; why.append("no website")
    if (p.get("reviews") or 0) < 25:
        s += 3; why.append(f"only {p.get('reviews') or 0} reviews")
    if p.get("rating") and p["rating"] < 4.3:
        s += 2; why.append(f"{p['rating']}★ rating")
    if not p.get("phone"):
        s += 1; why.append("no phone listed")
    return s, ", ".join(why) or "profile looks solid"


@router.post("/api/finder/search", dependencies=[Depends(admin_dep)])
def find(f: FindIn):
    if not PLACES_KEY:
        raise HTTPException(400, "Set GOOGLE_PLACES_KEY to use the job finder (see README)")
    req = urllib.request.Request(
        "https://places.googleapis.com/v1/places:searchText",
        data=json.dumps({"textQuery": f.query, "maxResultCount": f.max_results}).encode(),
        headers={"Content-Type": "application/json", "X-Goog-Api-Key": PLACES_KEY,
                 "X-Goog-FieldMask": "places.displayName,places.formattedAddress,places.rating,"
                                     "places.userRatingCount,places.websiteUri,places.nationalPhoneNumber,places.googleMapsUri"})
    with urllib.request.urlopen(req, timeout=20) as r:
        places = json.load(r).get("places", [])
    added = 0
    for pl in places:
        p = {"name": pl.get("displayName", {}).get("text", ""), "address": pl.get("formattedAddress", ""),
             "phone": pl.get("nationalPhoneNumber", ""), "website": pl.get("websiteUri", ""),
             "rating": pl.get("rating"), "reviews": pl.get("userRatingCount", 0), "maps_url": pl.get("googleMapsUri", "")}
        s, why = score(p)
        if db.row("SELECT id FROM prospects WHERE maps_url=?", (p["maps_url"],)):
            continue
        db.run("INSERT INTO prospects(name,address,phone,website,rating,reviews,maps_url,score,reasons) VALUES(?,?,?,?,?,?,?,?,?)",
               (p["name"], p["address"], p["phone"], p["website"], p["rating"], p["reviews"], p["maps_url"], s, why))
        added += 1
    return {"found": len(places), "new": added}


@router.get("/api/finder", dependencies=[Depends(admin_dep)])
def prospects():
    return db.rows("SELECT * FROM prospects ORDER BY status='new' DESC, score DESC, created DESC")


@router.post("/api/finder/{pid}/pitch", dependencies=[Depends(admin_dep)])
def pitch(pid: int):
    p = db.row("SELECT * FROM prospects WHERE id=?", (pid,))
    if not p:
        raise HTTPException(404)
    text = ergo.once(
        "You write short, honest outreach for West Oahu Digital, a Google Business Profile and local SEO "
        "service run by a local West Side guy. No hype, no fake stats, no pressure.",
        f"Business: {p['name']}, {p['address']}. Rating {p['rating']} from {p['reviews']} reviews. "
        f"Website: {p['website'] or 'none'}. Gaps we noticed: {p['reasons']}.\n"
        "Write: 1) a 30-second walk-in/phone opener, 2) a short text/DM under 300 characters, "
        "3) a short email with subject line. Point out one specific, real gap and offer a free profile check.",
        max_tokens=700)
    db.run("UPDATE prospects SET pitch=? WHERE id=?", (text, pid))
    return {"pitch": text}


@router.post("/api/finder/{pid}/status", dependencies=[Depends(admin_dep)])
def prospect_status(pid: int, body: dict):
    db.run("UPDATE prospects SET status=? WHERE id=?", (body.get("status", "new"), pid))
    return {"ok": True}

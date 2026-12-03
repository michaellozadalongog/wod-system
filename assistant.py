"""Voice (or typed) commands for the owner dashboard and the crew app.

The browser turns speech into text (Web Speech API; works in Chrome and Safari incl. iPhone) and reads
replies out loud. Here, Ergo maps the sentence to ONE action from a fixed list, never free-form code.

Safety rules:
  - Reading info runs right away.
  - Creating drafts runs right away (drafts still need approval before anything is posted).
  - Anything that contacts a customer, cancels something, or changes the TV asks "Want me to…?" first,
    and only runs after the owner says yes.
  - Voice can never approve/send campaigns, publish posts, spend money or delete data.
"""
import json
import re
import secrets
import time
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

import db
import ergo

router = APIRouter()
PENDING = {}  # confirm token -> (expires, intent, args, summary)


def admin_dep(request: Request):
    from app import admin
    admin(request.headers.get("authorization", ""))


def _client(args, default_id=None):
    name = (args.get("client") or "").lower().strip()
    rows = db.rows("SELECT * FROM clients ORDER BY id")
    if name:
        for c in rows:
            if name in c["name"].lower() or c["name"].lower() in name:
                return c
    if default_id:
        c = db.row("SELECT * FROM clients WHERE id=?", (default_id,))
        if c:
            return c
    return rows[0] if rows else None


def _plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


# ---------------- actions ----------------
def a_summary(args, cid):
    from app import stats
    s = stats()
    return (f"You have {_plural(s['drafts_waiting'], 'draft')} waiting for approval, {_plural(s['leads_7d'], 'new lead')} this week, "
            f"{_plural(s['upcoming_bookings'], 'upcoming booking')}, and ${s['mrr']:,.0f} a month in recurring revenue.")


def a_on_clock(args, cid):
    on = db.rows("SELECT e.name, t.clock_in, j.title FROM timeclock t JOIN employees e ON e.id=t.employee_id "
                 "LEFT JOIN jobs j ON j.id=t.job_id WHERE t.clock_out IS NULL")
    if not on:
        return "Nobody is on the clock right now."
    return "On the clock: " + "; ".join(f"{o['name']} since {datetime.fromisoformat(o['clock_in']).strftime('%-I:%M')}"
                                        + (f" on {o['title']}" if o["title"] else "") for o in on) + "."


def a_bookings(args, cid):
    c = _client(args, cid)
    day = (datetime.now() + timedelta(days=1 if "tomorrow" in str(args.get("day", "")).lower() else 0)).strftime("%Y-%m-%d")
    b = db.rows("SELECT name, service, start FROM bookings WHERE client_id=? AND substr(start,1,10)=? AND status='booked' ORDER BY start",
                (c["id"], day))
    when = "tomorrow" if day != datetime.now().strftime("%Y-%m-%d") else "today"
    if not b:
        return f"No bookings {when} for {c['name']}."
    return f"{_plural(len(b), 'booking')} {when}: " + "; ".join(
        f"{x['name']} at {datetime.fromisoformat(x['start']).strftime('%-I:%M %p')}" + (f" for {x['service']}" if x["service"] else "") for x in b) + "."


def a_jobs(args, cid):
    j = db.rows("SELECT j.title, j.start_time, j.status, e.name AS emp FROM jobs j LEFT JOIN employees e ON e.id=j.employee_id "
                "WHERE j.date=? ORDER BY j.start_time", (datetime.now().strftime("%Y-%m-%d"),))
    if not j:
        return "No jobs on the schedule today."
    return f"{_plural(len(j), 'job')} today: " + "; ".join(f"{x['title']}, {x['emp'] or 'unassigned'}, {x['status'].replace('_', ' ')}" for x in j) + "."


def a_leads(args, cid):
    l = db.rows("SELECT name, contact, source FROM leads WHERE created >= datetime('now','-1 day') ORDER BY id DESC LIMIT 5")
    if not l:
        return "No new leads in the last 24 hours."
    return f"{_plural(len(l), 'new lead')}: " + "; ".join(f"{x['name'] or x['contact']} from the {x['source']}" for x in l) + "."


def a_money(args, cid):
    from app import ledger
    m = ledger()
    return (f"This month: ${m['income']:,.0f} in, ${m['expenses']:,.0f} out, ${m['profit']:,.0f} profit. "
            f"Set aside about ${m['get_estimate_oahu_4_5pct']:,.0f} for GET.")


def a_waitlist(args, cid):
    c = _client(args, cid)
    import tv
    w = tv.waiting(c["id"])
    if not w:
        return f"Nobody is on the waitlist at {c['name']}."
    nxt = next((x for x in w if x["status"] == "waiting"), None)
    return f"{_plural(len(w), 'party')} on the list." + (f" Next up is number {nxt['number']}, {tv.short_name(nxt['name'])}, party of {nxt['party']}." if nxt else "")


def a_draft_posts(args, cid):
    from app import make_posts
    c = _client(args, cid)
    ids = make_posts(c, int(args.get("count") or 3), str(args.get("focus") or ""))
    return f"Done. I drafted {_plural(len(ids), 'post')} for {c['name']}. They're in the Queue waiting for your approval."


def a_plan_week(args, cid):
    import marketing
    c = _client(args, cid)
    ids = marketing.plan_week(c)
    return f"I planned {_plural(len(ids), 'piece')} of content for {c['name']} next week. Check the Marketing calendar to approve them."


def a_write_script(args, cid):
    import scripts
    c = _client(args, cid)
    topic = str(args.get("topic") or "").strip()
    if not topic:
        return "What should the video be about?"
    want = str(args.get("format") or "").lower()
    fmts = db.rows("SELECT * FROM formats")
    fmt = next((f for f in fmts if want and want[:12] in f["name"].lower()), None) or \
        next((f for f in fmts if f["name"].startswith("AI mechanism")), fmts[0])
    req = scripts.ScriptReq(format_id=fmt["id"], topic=topic, variations=2)
    for k in range(2):
        scripts.write_script(c, fmt, req, k)
    return f"I wrote 2 different {fmt['name']} scripts about {topic}. They're in Marketing, Scripts."


def a_draft_campaign(args, cid):
    import marketing
    c = _client(args, cid)
    k = marketing.CampaignIn(goal=str(args.get("goal") or "Bring back customers we haven't seen in a while"),
                             channel="email" if "email" in str(args.get("channel", "")).lower() else "sms")
    r = marketing.new_campaign(c["id"], k)
    return f"Drafted a {r['channel']} campaign for {r['audience']} opted-in customers. It won't send until you approve it in Marketing, Campaigns."


def a_add_job(args, cid):
    title = str(args.get("title") or "").strip()
    if not title:
        return "What's the job?"
    emp = None
    if args.get("employee"):
        emp = db.row("SELECT * FROM employees WHERE lower(name) LIKE ? AND active=1", (f"%{str(args['employee']).lower()}%",))
    date = datetime.now() + timedelta(days=1 if "tomorrow" in str(args.get("date", "")).lower() else 0)
    jid = db.run("INSERT INTO jobs(title,address,employee_id,date,start_time,client_id) VALUES(?,?,?,?,?,?)",
                 (title, str(args.get("address") or ""), emp["id"] if emp else None, date.strftime("%Y-%m-%d"),
                  str(args.get("time") or ""), (_client(args, cid) or {}).get("id")))
    db.audit("voice.add_job", jid)
    return f"Added {title}" + (f" for {emp['name']}" if emp else "") + (f" at {args['time']}" if args.get("time") else "") + \
        (" tomorrow." if "tomorrow" in str(args.get("date", "")).lower() else " today.") + " It's on their crew app now."


def a_call_next(args, cid):
    import tv
    c = _client(args, cid)
    num = args.get("number")
    q = tv.waiting(c["id"])
    w = next((x for x in q if str(x["number"]) == str(num)), None) if num else next((x for x in q if x["status"] == "waiting"), None)
    if not w:
        return "There's nobody waiting to call."
    r = tv.admin_action(w["id"], "notify")
    return f"Calling number {w['number']}, {tv.short_name(w['name'])}." + (" I texted them too." if r["texted"] else "")


def a_tv_message(args, cid):
    c = _client(args, cid)
    msg = str(args.get("message") or "").strip()[:200]
    db.run("UPDATE clients SET tv_message=? WHERE id=?", (msg, c["id"]))
    return f"The TV at {c['name']} now says: {msg}" if msg else f"Cleared the TV message at {c['name']}."


def a_cancel_booking(args, cid):
    c = _client(args, cid)
    who = str(args.get("name") or "").lower()
    b = db.row("SELECT * FROM bookings WHERE client_id=? AND status='booked' AND lower(name) LIKE ? ORDER BY start", (c["id"], f"%{who}%"))
    if not who or not b:
        return "I couldn't find that booking."
    db.run("UPDATE bookings SET status='cancelled' WHERE id=?", (b["id"],))
    db.audit("voice.cancel_booking", b["id"])
    return f"Cancelled {b['name']}'s booking on {datetime.fromisoformat(b['start']).strftime('%A at %-I:%M %p')}. Let them know."


def a_emergency(args, cid):
    import emergency
    c = _client(args, cid)
    on = str(args.get("on", "true")).lower() not in ("false", "off", "0", "no")
    st = emergency.set_mode(c["id"], on, str(args.get("message") or ("We're closed due to an emergency. Follow official instructions." if on else "")))
    return f"Emergency mode is {'ON' if st['on'] else 'off'} for {c['name']}." + (" The TV and website now show the notice." if st["on"] else "")


def a_safety(args, cid):
    import emergency
    c = _client(args, cid)
    st = emergency.status(c["id"])
    if not st["on"]:
        return "Emergency mode is off." + (f" Active alerts: {', '.join(a['event'] for a in st['alerts'])}." if st["alerts"] else " No official alerts right now.")
    safe = [x["name"] for x in st["crew"] if x["status"] == "safe"]
    help_ = [x["name"] for x in st["crew"] if x["status"] == "help"]
    unk = [x["name"] for x in st["crew"] if x["status"] == "unknown"]
    return (f"Safe: {', '.join(safe) or 'nobody yet'}. " + (f"NEED HELP: {', '.join(help_)}. " if help_ else "") +
            (f"Not checked in: {', '.join(unk)}." if unk else "Everyone has checked in."))


def a_square_sales(args, cid):
    import square
    c = _client(args, cid)
    days = 7 if "week" in str(args.get("days", "")).lower() else (int(args["days"]) if str(args.get("days", "")).isdigit() else 1)
    r = square.sales(c["id"], max(1, min(days, 31)))
    when = "today" if r["days"] == 1 else f"in the last {r['days']} days"
    return f"Square sales {when} at {c['name']}: ${r['total']:,.2f} from {_plural(r['count'], 'payment')}."


def a_square_link(args, cid):
    import square
    c = _client(args, cid)
    amt = float(str(args.get("amount", "0")).replace("$", "").replace(",", "") or 0)
    r = square.pay_link(c["id"], square.LinkIn(name=str(args.get("name") or "Payment")[:120], amount=amt))
    return f"Here's a Square pay link for {r['amount']}: {r['url']}"


def _square_variation(cid, item):
    import square
    item = str(item or "").lower().strip()
    for it in square.items(cid):
        if item and (item in it["name"].lower() or it["name"].lower() in item) and it["variations"]:
            return it, it["variations"][0]
    return None, None


def a_square_add_item(args, cid):
    import square
    c = _client(args, cid)
    price = float(str(args.get("price", "0")).replace("$", "").replace(",", "") or 0)
    it, var = _square_variation(c["id"], args.get("name"))
    if var:
        square.set_price(c["id"], square.PriceIn(variation_id=var["id"], price=price))
        return f"Changed {it['name']} to ${price:,.2f} in Square."
    r = square.add_item(c["id"], square.ItemIn(name=str(args.get("name"))[:80], price=price))
    return f"Added {r['name']} at {r['price']} to Square."


def a_edit_website(args, cid):
    import sites
    c = _client(args, cid)
    s = db.row("SELECT * FROM sites WHERE client_id=? ORDER BY version DESC LIMIT 1", (c["id"],))
    if not s:
        return "There's no website yet. Build one in the Website tab first."
    r = sites.ai_edit(s["id"], sites.AIEditIn(content=json.loads(s["content"]), instruction=str(args.get("instruction") or "")[:600]))
    if not r.get("ok") or not r.get("changed"):
        return r.get("summary") or "I couldn't make that change."
    db.run("UPDATE sites SET content=? WHERE id=?", (json.dumps(r["content"]), s["id"]))
    live = " It's live now." if s["published"] else " Publish it from the Website tab when you're ready."
    return r["summary"] + " Saved to the website." + live + (" Hours weren't changed; do that in the editor." if r.get("hours") else "")


ACTIONS = {
    "safety": (a_safety, False, "emergency status: official alerts and which crew checked in safe"),
    "emergency": (a_emergency, True, "turn emergency mode on or off for the shop TV/website. args: client, on (true/false), message"),
    # name: (function, needs_confirm, description for Ergo)
    "summary": (a_summary, False, "overall status: drafts waiting, leads, bookings, revenue"),
    "on_clock": (a_on_clock, False, "who is clocked in right now"),
    "bookings": (a_bookings, False, "bookings for a client today or tomorrow. args: client, day"),
    "jobs": (a_jobs, False, "today's crew jobs"),
    "leads": (a_leads, False, "new leads in the last 24h"),
    "money": (a_money, False, "this month's income, expenses, profit, GET"),
    "waitlist": (a_waitlist, False, "who's on the waitlist. args: client"),
    "draft_posts": (a_draft_posts, False, "draft Google posts (drafts only). args: client, count, focus"),
    "plan_week": (a_plan_week, False, "plan next week's social content calendar (drafts only). args: client"),
    "write_script": (a_write_script, False, "write viral video scripts (drafts). args: client, topic, format"),
    "draft_campaign": (a_draft_campaign, False, "draft a win-back text/email campaign (not sent). args: client, goal, channel"),
    "add_job": (a_add_job, True, "dispatch a crew job. args: title, address, employee, date (today/tomorrow), time, client"),
    "call_next": (a_call_next, True, "call the next party (or a number) on the waitlist; may text them. args: client, number"),
    "tv_message": (a_tv_message, True, "change the big message on the shop TV. args: client, message"),
    "cancel_booking": (a_cancel_booking, True, "cancel a customer's booking. args: client, name"),
    "square_sales": (a_square_sales, False, "Square sales today or recent days. args: client, days (1, 7, 'week')"),
    "square_link": (a_square_link, True, "make a Square pay link. args: client, name (what it's for), amount (dollars)"),
    "square_add_item": (a_square_add_item, True, "add an item to Square or change an existing item's price. args: client, name, price (dollars)"),
    "edit_website": (a_edit_website, True, "change the website (text, services, prices, FAQ, order). args: client, instruction (the change, in the owner's words)"),
}
CONFIRM_TEXT = {
    "emergency": lambda a: ("turn OFF emergency mode" if str(a.get("on", "true")).lower() in ("false", "off", "0", "no") else "turn ON emergency mode"),
    "add_job": lambda a: f"add the job {a.get('title', '')}" + (f" for {a['employee']}" if a.get("employee") else ""),
    "call_next": lambda a: f"call number {a['number']}" if a.get("number") else "call the next party on the waitlist",
    "tv_message": lambda a: f"change the TV message to: {a.get('message', '')}",
    "cancel_booking": lambda a: f"cancel {a.get('name', 'that')}'s booking",
    "square_link": lambda a: f"make a Square pay link for ${a.get('amount', '?')} for {a.get('name', 'this')}",
    "square_add_item": lambda a: f"set {a.get('name', 'that item')} to ${a.get('price', '?')} in Square",
    "edit_website": lambda a: f"change the website: {a.get('instruction', '')}",
}

KEYWORDS = [  # fallback when Ergo isn't reachable or returns something unparseable
    (r"emergency mode (on|off)|turn (on|off) emergency|(start|end|stop) emergency", "emergency"),
    (r"(is )?every(one|body) (safe|ok)|who'?s safe|checked in|tsunami|hurricane|alert", "safety"),
    (r"clock|working right now|who's in", "on_clock"), (r"booking|appointment", "bookings"), (r"\bjobs?\b|schedule", "jobs"),
    (r"lead", "leads"), (r"money|profit|income|revenue|made", "money"), (r"call (the )?next|call number", "call_next"),
    (r"wait ?list|line", "waitlist"), (r"plan.*week|calendar", "plan_week"), (r"\bpost", "draft_posts"),
    (r"script|video|tiktok", "write_script"), (r"campaign|text blast|win.?back", "draft_campaign"),
    (r"square.*(sales|made|sold)|(sales|sold).*square", "square_sales"),
    (r"status|how.*(we|it).*doing|summary|update", "summary"),
]
YES = re.compile(r"^\s*(yes|yeah|yep|yup|do it|go ahead|confirm|sure|ok(ay)?|please do|bet)\b", re.I)
NO = re.compile(r"^\s*(no|nope|cancel|stop|never ?mind|don't)\b", re.I)


def parse(text, cid):
    clients = [c["name"] for c in db.rows("SELECT name FROM clients")]
    emps = [e["name"] for e in db.rows("SELECT name FROM employees WHERE active=1")] if db.row(
        "SELECT name FROM sqlite_master WHERE name='employees'") else []
    menu = "\n".join(f"- {k}: {v[2]}" for k, v in ACTIONS.items())
    raw = ergo.once(
        "You turn a business owner's spoken command into exactly one action from this list, or 'chat' if none fits.\n"
        f"{menu}\n- chat: anything else (args: reply = a short helpful answer, under 40 words)\n"
        f"Clients: {clients}. Employees: {emps}. Today is {datetime.now():%A %B %d}.\n"
        'Reply with ONLY JSON: {"action":"...","args":{...}}. Speech-to-text may mishear names; pick the closest match.',
        text, max_tokens=300, temperature=0)
    try:
        j = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
        if j.get("action") in ACTIONS or j.get("action") == "chat":
            return j["action"], j.get("args") or {}
    except ValueError:
        pass
    for pat, act in KEYWORDS:
        if re.search(pat, text, re.I):
            args = {}
            if act == "write_script":
                args["topic"] = re.sub(r".*(script|video|tiktok)s?\s*(about|for|on)?\s*", "", text, flags=re.I).strip()
            if act == "emergency":
                args["on"] = not re.search(r"\boff\b|end|stop", text, re.I)
            if act == "call_next":
                m = re.search(r"number\s*(\d+)", text, re.I)
                if m:
                    args["number"] = int(m.group(1))
            return act, args
    return "chat", {"reply": "I can check bookings, crew, leads, money and the waitlist, draft posts, scripts and campaigns, "
                             "add jobs, call the waitlist or change the TV. What do you need?"}


class Cmd(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    client_id: int | None = None
    confirm_token: str | None = None


@router.post("/api/assistant", dependencies=[Depends(admin_dep)])
def command(cmd: Cmd):
    now = time.time()
    for k in [k for k, v in PENDING.items() if v[0] < now]:
        PENDING.pop(k, None)
    if cmd.confirm_token and cmd.confirm_token in PENDING:
        if YES.search(cmd.text):
            _, act, args, cid = PENDING.pop(cmd.confirm_token)
            db.audit("voice." + act, args)
            return {"say": ACTIONS[act][0](args, cid), "action": act, "done": True}
        if NO.search(cmd.text):
            PENDING.pop(cmd.confirm_token, None)
            return {"say": "Okay, I won't.", "action": "cancelled"}
    act, args = parse(cmd.text, cmd.client_id)
    if act == "chat":
        import kb
        cid = cmd.client_id or (db.row("SELECT id FROM clients ORDER BY id LIMIT 1") or {}).get("id")
        if cid and kb.search(cid, cmd.text, staff=True):
            a = kb.answer(cid, cmd.text, staff=True)
            return {"say": a["answer"] + (f" (From: {', '.join(a['sources'])})" if a["sources"] else ""), "action": "knowledge"}
        return {"say": str(args.get("reply") or "Okay.")[:400], "action": "chat"}
    fn, needs_confirm, _ = ACTIONS[act]
    if needs_confirm:
        tok = secrets.token_urlsafe(8)
        PENDING[tok] = (now + 120, act, args, cmd.client_id)
        return {"say": f"Want me to {CONFIRM_TEXT[act](args)}? Say yes or no.", "action": act, "confirm_token": tok}
    try:
        return {"say": fn(args, cmd.client_id), "action": act, "done": True}
    except HTTPException as e:
        return {"say": f"I couldn't do that: {e.detail}", "action": act}


# ---------------- crew hands-free ----------------
class CrewCmd(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    lat: float | None = None
    lng: float | None = None


@router.post("/api/crew/voice")
def crew_voice(c: CrewCmd, request: Request):
    import crew
    e = crew.employee(request.headers.get("x-crew-token", ""))
    t = c.text.lower()
    today = crew.crew_today(e)
    jobs = [j for j in today["jobs"] if j["status"] != "done"]
    on = today["on_clock"]
    if re.search(r"clock(ing)? (me )?out|i'?m (done|off)|end (my )?shift", t):
        if not on:
            return {"say": "You're not clocked in."}
        crew.clock_out(crew.ClockIn(lat=c.lat, lng=c.lng, note="done" if "done" in t else ""), e)
        return {"say": "Clocked out. Good work today.", "reload": True}
    if re.search(r"clock(ing)? (me )?in|start (my )?shift|i'?m here", t):
        if on:
            return {"say": "You're already on the clock."}
        job = jobs[0] if jobs else None
        crew.clock_in(crew.ClockIn(job_id=job["id"] if job else None, lat=c.lat, lng=c.lng), e)
        return {"say": "Clocked in" + (f" to {job['title']}." if job else "."), "reload": True}
    if re.search(r"\b(job|it|that)('?s| is)? (all )?(done|finished)|\bfinished\b|mark.*done", t):
        cur = next((j for j in jobs if j["status"] == "in_progress"), None)
        if not cur:
            return {"say": "No job in progress to mark done."}
        crew.crew_done(cur["id"], e)
        return {"say": f"Marked {cur['title']} done.", "reload": True}
    if re.search(r"next|where|direction|navigate|drive", t):
        if not jobs:
            return {"say": "No more jobs today."}
        j = jobs[0]
        return {"say": f"Next up: {j['title']}" + (f" at {j['start_time']}" if j["start_time"] else "") +
                       (f", {j['address']}. Opening directions." if j["address"] else "."), "open": j["directions"] if j["address"] else None}
    if re.search(r"how many|what.*(today|left)|my jobs", t):
        return {"say": f"You have {_plural(len(jobs), 'job')} left today." + (f" Next is {jobs[0]['title']}." if jobs else "")}
    return {"say": "Say: clock me in, clock me out, next job, or job done."}

"""AI phone receptionist (Twilio Voice).

How a call flows:
  1. Customer calls the business's Twilio number (or the owner forwards missed calls to it).
  2. Optional: the owner's cell rings first for N seconds. If nobody answers, the AI picks up.
  3. The AI says it's the virtual assistant (and that the call may be transcribed), then:
       - answers questions from the business info + Knowledge documents (never invents prices),
       - books appointments into the real calendar (offers 3 open times, confirms, optional text confirmation),
       - takes a message and alerts the owner by text/email,
       - transfers to a person if asked (when a forward number is set).
  4. During emergency mode it plays the emergency message first.
Every call is logged with a transcript, the outcome, and a lead for the caller's number.
"""
import json
import re
from datetime import datetime
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

import db
import ergo

router = APIRouter()
db.conn().executescript("""
CREATE TABLE IF NOT EXISTS calls(
  id INTEGER PRIMARY KEY, sid TEXT UNIQUE, client_id INTEGER, caller TEXT, state TEXT DEFAULT '{}', transcript TEXT DEFAULT '[]',
  outcome TEXT DEFAULT 'in progress', summary TEXT, started TEXT DEFAULT (datetime('now','localtime')), ended TEXT);
""")
_c = {r["name"] for r in db.rows("PRAGMA table_info(clients)")}
for col, ddl in (("voice_on", "INTEGER DEFAULT 0"), ("voice_number", "TEXT"), ("voice_forward", "TEXT"), ("voice_ring", "INTEGER DEFAULT 15"),
                 ("voice_greeting", "TEXT"), ("voice_voice", "TEXT DEFAULT 'Polly.Joanna-Neural'"), ("voice_textback", "INTEGER DEFAULT 0")):
    if col not in _c:
        db.run(f"ALTER TABLE clients ADD COLUMN {col} {ddl}")
MAX_TURNS = 12


def admin_dep(request: Request):
    from app import admin
    admin(request.headers.get("authorization", ""))


# ---------------- TwiML helpers ----------------
def twiml(*parts):
    return Response('<?xml version="1.0" encoding="UTF-8"?><Response>' + "".join(parts) + "</Response>", media_type="application/xml")


def say(c, text):
    return f'<Say voice="{escape(c.get("voice_voice") or "Polly.Joanna-Neural")}">{escape(text)}</Say>'


def gather(c, text, action="/voice/turn"):
    return (f'<Gather input="speech" action="{action}" method="POST" speechTimeout="auto" language="en-US" '
            f'hints="appointment, book, price, hours, message, person">{say(c, text)}</Gather>'
            f'{say(c, "Sorry, I did not catch that.")}<Redirect method="POST">/voice/turn?silent=1</Redirect>')


async def verified_form(request: Request):
    import channels
    form = dict((await request.form()).items())
    url = (channels.PUBLIC_URL + request.url.path + (("?" + request.url.query) if request.url.query else "")) if channels.PUBLIC_URL else str(request.url)
    if not channels.twilio_signature_ok(url, form, request.headers.get("X-Twilio-Signature", "")):
        raise HTTPException(403, "Bad signature")
    return form


def client_for(number):
    import marketing
    n = marketing.norm_phone(number)
    for c in db.rows("SELECT * FROM clients WHERE voice_on=1"):
        if marketing.norm_phone(c.get("voice_number") or "") == n:
            return c
    return None


def call_row(sid):
    r = db.row("SELECT * FROM calls WHERE sid=?", (sid,))
    if r:
        r["state"], r["transcript"] = json.loads(r["state"]), json.loads(r["transcript"])
    return r


def save(r):
    db.run("UPDATE calls SET state=?, transcript=?, outcome=? WHERE sid=?",
           (json.dumps(r["state"]), json.dumps(r["transcript"]), r["outcome"], r["sid"]))


def log(r, who, text):
    r["transcript"].append({"who": who, "text": text, "t": datetime.now().strftime("%H:%M:%S")})


def greeting(c):
    return c.get("voice_greeting") or (f"Aloha, thanks for calling {c['name']}. I'm the virtual assistant, and this call may be transcribed. "
                                       "I can answer questions, book an appointment, or take a message. How can I help?")


# ---------------- call entry ----------------
@router.post("/voice/incoming")
async def incoming(request: Request):
    f = await verified_form(request)
    c = client_for(f.get("To", ""))
    if not c:
        return twiml('<Say>Sorry, this number is not set up yet. Goodbye.</Say><Hangup/>')
    sid, caller = f.get("CallSid", ""), f.get("From", "")
    db.run("INSERT OR IGNORE INTO calls(sid,client_id,caller) VALUES(?,?,?)", (sid, c["id"], caller))
    db.run("INSERT INTO leads(client_id,name,contact,note,source) VALUES(?,?,?,?,?)", (c["id"], "", caller, "Phone call", "phone"))
    pre = ""
    if c.get("emergency_on"):
        pre = say(c, f"Important: {c.get('emergency_message') or 'we are closed due to an emergency.'} If this is an emergency, hang up and call 9 1 1.")
    if c.get("voice_forward") and (c.get("voice_ring") or 0) > 0 and not c.get("emergency_on"):
        return twiml(pre + f'<Dial timeout="{int(c["voice_ring"])}" action="/voice/after-dial" method="POST">{escape(c["voice_forward"])}</Dial>')
    r = call_row(sid)
    log(r, "ai", greeting(c))
    save(r)
    return twiml(pre + gather(c, greeting(c)))


@router.post("/voice/after-dial")
async def after_dial(request: Request):
    f = await verified_form(request)
    r = call_row(f.get("CallSid", ""))
    if not r:
        return twiml("<Hangup/>")
    c = db.row("SELECT * FROM clients WHERE id=?", (r["client_id"],))
    if f.get("DialCallStatus") in ("completed", "answered"):
        r["outcome"] = "answered by staff"
        save(r)
        return twiml("<Hangup/>")
    log(r, "ai", greeting(c))
    save(r)
    return twiml(gather(c, "Sorry we couldn't get to the phone. " + greeting(c)))


# ---------------- conversation ----------------
ORD = {"first": 0, "one": 0, "1": 0, "second": 1, "two": 1, "2": 1, "third": 2, "three": 2, "3": 2}
YES = re.compile(r"\b(yes|yeah|yep|sure|ok(ay)?|please|correct|sounds good|that works)\b", re.I)
NO = re.compile(r"\b(no|nope|nah|don't|not)\b", re.I)


def spoken_time(iso):
    d = datetime.fromisoformat(iso)
    return d.strftime("%A at %-I:%M %p").replace(":00 ", " ")


def spread(slots, n=3):
    """Offer variety: different days first, then different times of day."""
    out, days = [], set()
    for s in slots:
        if s[:10] not in days:
            out.append(s); days.add(s[:10])
        if len(out) == n:
            return out
    for s in slots:
        if s not in out and all(abs((datetime.fromisoformat(s) - datetime.fromisoformat(o)).total_seconds()) >= 3 * 3600 for o in out):
            out.append(s)
        if len(out) == n:
            break
    return sorted(out)


def pick_slot(text, slots):
    t = text.lower()
    for w, i in ORD.items():
        if re.search(rf"\b{w}\b", t) and i < len(slots):
            return slots[i]
    for s in slots:
        d = datetime.fromisoformat(s)
        if d.strftime("%A").lower() in t and (d.strftime("%-I") in t or len(slots) == 1):
            return s
    return None


def classify(c, text, history):
    import kb
    from app import profile
    ctx, _ = kb.context_for(c["id"], text)
    raw = ergo.once(
        f"You are the phone receptionist for {c['name']}. Classify the caller's latest words and reply for a PHONE call "
        "(short, natural, max 2 sentences, no lists, no URLs). Answer questions ONLY from the info below; if unsure, offer to take a message. "
        'Reply with ONLY JSON: {"intent":"answer|book|message|human|goodbye","reply":"..."}\n'
        f"BUSINESS INFO:\n{profile(c)}\nDOCUMENTS:\n{ctx[:3000] or '(none)'}\nRECENT CALL:\n{history[-6:]}",
        text, max_tokens=250, temperature=0.2)
    try:
        j = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
        if j.get("intent") in ("answer", "book", "message", "human", "goodbye"):
            return j["intent"], str(j.get("reply") or "")
    except ValueError:
        pass
    t = text.lower()
    if re.search(r"book|appointment|schedule|reserve|come in|available", t):
        return "book", ""
    if re.search(r"message|call me back|leave", t):
        return "message", ""
    if re.search(r"person|human|someone|owner|manager|representative", t):
        return "human", ""
    if re.search(r"\b(bye|that's all|thank you|thanks|no that's it)\b", t):
        return "goodbye", ""
    return "answer", raw if len(raw) < 300 else "I'm not sure about that one. Would you like me to take a message?"


def notify_owner(c, text):
    import channels
    import marketing
    if c.get("voice_forward"):
        channels.send_sms(marketing.norm_phone(c["voice_forward"]), f"WOD receptionist · {c['name']}: {text[:300]}")
    if c.get("owner_email"):
        channels.send_email(c["owner_email"], f"New phone message · {c['name']}", text)


@router.post("/voice/turn")
async def turn(request: Request):
    from app import open_slots
    f = await verified_form(request)
    r = call_row(f.get("CallSid", ""))
    if not r:
        return twiml("<Hangup/>")
    c = db.row("SELECT * FROM clients WHERE id=?", (r["client_id"],))
    st = r["state"]
    text = (f.get("SpeechResult") or "").strip()
    st["turns"] = st.get("turns", 0) + 1
    if text:
        log(r, "caller", text)
    elif request.query_params.get("silent"):
        st["silent"] = st.get("silent", 0) + 1
        if st["silent"] >= 2:
            r["outcome"] = r["outcome"] if r["outcome"] != "in progress" else "hung up / silent"
            save(r)
            return twiml(say(c, "I'll let you go. Call back anytime. Goodbye."), "<Hangup/>")
        save(r)
        return twiml(gather(c, "Are you still there? How can I help?"))

    def reply(msg, end=False):
        log(r, "ai", msg)
        r["state"] = st
        save(r)
        return twiml(say(c, msg), "<Hangup/>") if end else twiml(gather(c, msg))

    if st["turns"] > MAX_TURNS:
        st["step"] = "message"
        return reply("Let me take a message so the team can call you back. Go ahead.")

    step = st.get("step")
    if step == "name":
        st["name"] = re.sub(r"^(it's|this is|my name is|i'm)\s+", "", text, flags=re.I).strip(" .")[:60] or "Caller"
        slots = spread(open_slots(c, 10))
        if not slots:
            st["step"] = "message"
            return reply(f"Thanks {st['name']}. We don't have open times online this week. What message should I pass to the team?")
        st["slots"], st["step"] = slots, "slot"
        opts = ", ".join(spoken_time(s) for s in slots[:-1]) + (f", or {spoken_time(slots[-1])}" if len(slots) > 1 else spoken_time(slots[0]))
        return reply(f"Thanks {st['name']}. I have {opts}. Which works best?")
    if step == "slot":
        s = pick_slot(text, st.get("slots", []))
        if not s:
            if NO.search(text):
                st["step"] = "message"
                return reply("No problem. What message should I pass to the team so they can find a time with you?")
            return reply("Sorry, which one? You can say first, second, or third.")
        if s not in open_slots(c):
            st["slots"] = spread(open_slots(c, 10))
            return reply("That time just got taken. Want one of the other times?")
        bid = db.run("INSERT INTO bookings(client_id,name,contact,service,start) VALUES(?,?,?,?,?)",
                     (c["id"], st.get("name", "Caller"), r["caller"], "Booked by phone", s))
        import marketing
        marketing.on_booking(c, st.get("name", "Caller"), r["caller"], s, False, False, "phone")
        st.update(step="text_confirm", booked=s, booking_id=bid)
        r["outcome"] = "booked"
        notify_owner(c, f"New booking by phone: {st.get('name')} ({r['caller']}) on {spoken_time(s)}.")
        return reply(f"You're booked for {spoken_time(s)}. Would you like a text confirmation?")
    if step == "text_confirm":
        if YES.search(text) and not NO.search(text):
            import channels
            channels.send_sms(r["caller"], f"{c['name']}: you're booked for {spoken_time(st['booked'])}. Reply STOP to opt out.")
            st["step"] = None
            return reply("Done, I sent it. Anything else I can help with?")
        st["step"] = None
        return reply("No problem. Anything else I can help with?")
    if step == "message":
        db.run("INSERT INTO leads(client_id,name,contact,note,source) VALUES(?,?,?,?,?)", (c["id"], st.get("name", ""), r["caller"], text[:500], "phone message"))
        notify_owner(c, f"Message from {r['caller']}: {text}")
        r["outcome"] = "message taken"
        st["step"] = None
        return reply("Got it, I passed that along and someone will call you back. Mahalo for calling!", end=True)

    intent, msg = classify(c, text, r["transcript"])
    if intent == "book":
        st["step"] = "name"
        return reply("Happy to book that. What's your name?")
    if intent == "message":
        st["step"] = "message"
        return reply("Sure. Go ahead with your message, and include the best number to reach you if it's different.")
    if intent == "human":
        if c.get("voice_forward") and not st.get("transferred"):
            st["transferred"] = True
            log(r, "ai", "Transferring to staff")
            r["state"], r["outcome"] = st, "transferred"
            save(r)
            return twiml(say(c, "One moment, I'll try to connect you."),
                         f'<Dial timeout="20" action="/voice/after-dial" method="POST">{escape(c["voice_forward"])}</Dial>')
        st["step"] = "message"
        return reply("The team can't come to the phone right now. Leave a message and they'll call you back.")
    if intent == "goodbye":
        if r["outcome"] == "in progress":
            r["outcome"] = "answered by AI"
        return reply("Mahalo for calling. Have a great day!", end=True)
    if r["outcome"] == "in progress":
        r["outcome"] = "answered by AI"
    return reply((msg or "I'm not sure about that one.") + " Anything else?")


@router.post("/voice/status")
async def status_cb(request: Request):
    """Twilio call status callback: closes the log, summarizes, optional missed-call text-back."""
    f = await verified_form(request)
    r = call_row(f.get("CallSid", ""))
    if not r:
        return {"ok": True}
    c = db.row("SELECT * FROM clients WHERE id=?", (r["client_id"],))
    said = [t["text"] for t in r["transcript"] if t["who"] == "caller"]
    summary = "Caller said: " + " / ".join(said)[:400] if said else "No speech"
    if r["outcome"] == "in progress":
        r["outcome"] = "hung up"
        if c.get("voice_textback") and not said:
            import channels
            stopped = db.row("SELECT id FROM customers WHERE phone=? AND sms_stopped=1", (r["caller"],))
            if not stopped:
                channels.send_sms(r["caller"], f"{c['name']}: sorry we missed your call! Reply here or book online. Reply STOP to opt out.")
    db.run("UPDATE calls SET outcome=?, summary=?, ended=datetime('now','localtime') WHERE sid=?", (r["outcome"], summary, r["sid"]))
    return {"ok": True}


# ---------------- dashboard ----------------
class VoiceSettings(BaseModel):
    voice_on: bool = False
    voice_number: str = Field("", max_length=30)
    voice_forward: str = Field("", max_length=30)
    voice_ring: int = Field(15, ge=0, le=40)
    voice_greeting: str = Field("", max_length=400)
    voice_voice: str = Field("Polly.Joanna-Neural", max_length=60)
    voice_textback: bool = False


@router.get("/api/clients/{cid}/voice", dependencies=[Depends(admin_dep)])
def get_settings(cid: int, request: Request):
    import channels
    c = db.row("SELECT * FROM clients WHERE id=?", (cid,))
    base = channels.PUBLIC_URL or str(request.base_url).rstrip("/")
    calls = db.rows("SELECT id, caller, outcome, summary, started, ended FROM calls WHERE client_id=? ORDER BY id DESC LIMIT 50", (cid,))
    return {**{k: c.get(k) for k in VoiceSettings.model_fields}, "default_greeting": greeting(c),
            "webhook": f"{base}/voice/incoming", "status_webhook": f"{base}/voice/status", "calls": calls,
            "twilio_ready": bool(channels.TW_SID)}


@router.put("/api/clients/{cid}/voice", dependencies=[Depends(admin_dep)])
def put_settings(cid: int, v: VoiceSettings):
    import marketing
    num = marketing.norm_phone(v.voice_number) if v.voice_number else ""
    if v.voice_number and not num:
        raise HTTPException(400, "Twilio number must be a US number")
    if num and db.row("SELECT id FROM clients WHERE voice_number=? AND id!=?", (num, cid)):
        raise HTTPException(409, "Another client uses that number")
    fwd = marketing.norm_phone(v.voice_forward) if v.voice_forward else ""
    db.run("UPDATE clients SET voice_on=?, voice_number=?, voice_forward=?, voice_ring=?, voice_greeting=?, voice_voice=?, voice_textback=? WHERE id=?",
           (int(v.voice_on), num, fwd, v.voice_ring, v.voice_greeting, v.voice_voice, int(v.voice_textback), cid))
    db.audit("voice.settings", cid)
    return {"ok": True}


@router.get("/api/calls/{call_id}", dependencies=[Depends(admin_dep)])
def get_call(call_id: int):
    r = db.row("SELECT * FROM calls WHERE id=?", (call_id,))
    if not r:
        raise HTTPException(404)
    r["transcript"] = json.loads(r["transcript"])
    return r

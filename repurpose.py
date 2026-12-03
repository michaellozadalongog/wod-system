"""Long content → 30 (or 7–60) days of short-form scripts.

Input: a podcast/webinar/interview transcript (paste, .txt/.vtt/.srt/.pdf/.docx), or an audio/video file
(up to ~20 MB) that Gemini transcribes. Then:
  1. Ergo pulls the best moments from each part: stories, tips, opinions, myths, numbers, with the owner's
     exact words as anchors (it's their own content, so quoting them is the point).
  2. It picks the strongest ideas for the number of days and spreads them across different formats,
     angles and camera styles so no two days look alike.
  3. Each day becomes a full script (hooks, shots, captions) in Scripts, and optionally a draft in the
     content calendar on consecutive days.
Runs in the background; the dashboard shows progress.
"""
import base64
import json
import os
import threading
import urllib.request
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile

import db
import ergo

router = APIRouter()
db.conn().executescript("""
CREATE TABLE IF NOT EXISTS repurpose_jobs(
  id INTEGER PRIMARY KEY, client_id INTEGER, title TEXT, chars INTEGER, days INTEGER, schedule INTEGER DEFAULT 0,
  status TEXT DEFAULT 'queued', progress TEXT DEFAULT '', ideas TEXT DEFAULT '[]', script_ids TEXT DEFAULT '[]', error TEXT,
  created TEXT DEFAULT (datetime('now','localtime')));
""")
MEDIA_TYPES = {".mp3": "audio/mp3", ".m4a": "audio/mp4", ".wav": "audio/wav", ".aac": "audio/aac", ".ogg": "audio/ogg",
               ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}
GEMINI_TRANSCRIBE = os.getenv("GEMINI_TRANSCRIBE_MODEL", "gemini-2.5-flash")
SKIP_FORMATS = ("Reply to a comment", "Talking head: answer a question")  # need real comments/questions


def admin_dep(request: Request):
    from app import admin
    admin(request.headers.get("authorization", ""))


def transcribe(name, data):
    import media
    if media.MOCK:
        return f"[MOCK TRANSCRIPT of {name}] We started this shop because nobody on the West Side did ceramic coating right. " * 40
    if not media.GEMINI_KEY:
        raise HTTPException(400, "Audio/video needs GEMINI_API_KEY for transcription. Or upload a transcript instead")
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(413, "Audio/video over 20 MB: export the audio only (mp3) or upload the transcript")
    ext = os.path.splitext(name.lower())[1]
    body = {"contents": [{"parts": [{"inlineData": {"mimeType": MEDIA_TYPES[ext], "data": base64.b64encode(data).decode()}},
                                    {"text": "Transcribe this recording word for word. Label speakers if more than one. No commentary."}]}]}
    req = urllib.request.Request(f"{media.GEMINI_BASE}/models/{GEMINI_TRANSCRIBE}:generateContent", data=json.dumps(body).encode(),
                                 headers={"x-goog-api-key": media.GEMINI_KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        out = json.loads(r.read())
    return "".join(p.get("text", "") for p in out["candidates"][0]["content"]["parts"])


def _json(raw, opener):
    closer = "]" if opener == "[" else "}"
    try:
        return json.loads(raw[raw.index(opener): raw.rindex(closer) + 1])
    except ValueError:
        return None


def run(job_id, text):
    import scripts
    j = db.row("SELECT * FROM repurpose_jobs WHERE id=?", (job_id,))
    c = db.row("SELECT * FROM clients WHERE id=?", (j["client_id"],))
    upd = lambda **k: db.run("UPDATE repurpose_jobs SET " + ", ".join(f"{x}=?" for x in k) + " WHERE id=?", (*k.values(), job_id))
    try:
        upd(status="reading")
        parts = [text[i:i + 9000] for i in range(0, len(text), 9000)][:20]
        ideas = []
        for n, part in enumerate(parts, 1):
            upd(progress=f"Finding the best moments: part {n} of {len(parts)}")
            raw = ergo.once(
                f"You pull short-form video ideas out of {c['name']}'s own long-form content (their podcast, webinar or interview). "
                "Find moments that would stop a scroll: a story, a surprising number, a strong opinion, a myth they bust, a practical tip, "
                "a mistake customers make. Keep their real facts; never add new ones.",
                "Reply with ONLY a JSON array of up to 8 items: "
                '[{"idea":"one-line idea","type":"story|tip|stat|opinion|myth|mistake","quote":"their exact words, max 25 words",'
                '"why":"why it hooks"}]\n\nCONTENT:\n' + part, max_tokens=1500, temperature=0.4)
            got = _json(raw, "[") or [{"idea": part[:120].strip(), "type": "tip", "quote": part[:150].strip(), "why": ""}]
            ideas += [i for i in got if isinstance(i, dict) and i.get("idea")]
        if not ideas:
            raise RuntimeError("No usable ideas found in that content")
        upd(status="planning", progress=f"Picking the best {j['days']} from {len(ideas)} moments")
        if len(ideas) > j["days"]:
            raw = ergo.once("You are a short-form content strategist. Pick the strongest, most varied ideas.",
                            f"From these {len(ideas)} ideas, return ONLY a JSON array of the indexes (0-based) of the best {j['days']}, "
                            f"mixing types (story/tip/opinion/myth...). No two near-duplicates.\n" +
                            "\n".join(f"{k}. [{i.get('type')}] {i.get('idea')}" for k, i in enumerate(ideas)), max_tokens=400, temperature=0.2)
            idx = [k for k in (_json(raw, "[") or []) if isinstance(k, int) and 0 <= k < len(ideas)]
            seen = set(idx)
            idx += [k for k in range(len(ideas)) if k not in seen]  # top up if the model returned too few
            ideas = [ideas[k] for k in idx[: j["days"]]]
        while len(ideas) < j["days"]:  # short source: reuse ideas with different formats/angles
            ideas.append(dict(ideas[len(ideas) % max(1, len(ideas))]))
        upd(ideas=json.dumps(ideas))
        fmts = [f for f in db.rows("SELECT * FROM formats ORDER BY id") if not f["name"].startswith(SKIP_FORMATS)]
        by_type = {"story": ("AI story", "Talking head: founder story", "Storytime"), "tip": ("3 things", "Talking head: 3 quick tips", "Satisfying"),
                   "opinion": ("Talking head: hot take", "Hook → twist"), "myth": ("Myth vs fact", "Hook → twist"),
                   "stat": ("Hook → twist", "POV"), "mistake": ("Talking head: don't hire", "3 things", "POV")}
        ids, start = [], (datetime.now() + timedelta(days=1)).replace(hour=17, minute=30, second=0, microsecond=0)
        for day, idea in enumerate(ideas):
            upd(status="writing", progress=f"Writing day {day + 1} of {len(ideas)}")
            prefs = by_type.get(idea.get("type"), ())
            cands = [f for f in fmts if f["name"].startswith(prefs)] or fmts
            fmt = cands[day % len(cands)]
            req = scripts.ScriptReq(format_id=fmt["id"], topic=f"Day {day + 1}: {idea['idea']}", variations=1,
                                    real_story=f"From the owner's own content (use these facts and words): \"{idea.get('quote', '')}\". "
                                               f"Why it hooks: {idea.get('why', '')}", speaker="the owner")
            sid = scripts.write_script(c, fmt, req, day)  # day index rotates angle + camera style
            ids.append(sid)
            if j["schedule"]:
                scripts.to_calendar(sid, "tiktok", (start + timedelta(days=day)).strftime("%Y-%m-%d %H:%M"))
            upd(script_ids=json.dumps(ids))
        upd(status="done", progress=f"{len(ids)} scripts ready" + (" and scheduled as drafts" if j["schedule"] else ""))
        db.audit("repurpose.done", {"job": job_id, "scripts": len(ids)})
    except Exception as e:  # noqa: BLE001
        upd(status="failed", error=str(getattr(e, "detail", e))[:300])


@router.post("/api/clients/{cid}/repurpose", dependencies=[Depends(admin_dep)])
async def start(cid: int, days: int = Form(30), schedule: bool = Form(False), title: str = Form(""),
                text: str = Form(""), file: UploadFile | None = File(None)):
    import kb
    if not db.row("SELECT id FROM clients WHERE id=?", (cid,)):
        raise HTTPException(404)
    days = max(1, min(int(days), 60))
    if file is not None and file.filename:
        data = await file.read()
        ext = os.path.splitext(file.filename.lower())[1]
        text = transcribe(file.filename, data) if ext in MEDIA_TYPES else kb.extract(file.filename, data)
        title = title or file.filename
    if len(text.strip()) < 300:
        raise HTTPException(400, "Need more material: paste a transcript or upload a file (at least a few paragraphs)")
    jid = db.run("INSERT INTO repurpose_jobs(client_id,title,chars,days,schedule) VALUES(?,?,?,?,?)",
                 (cid, title or "Long-form content", len(text), days, int(schedule)))
    if os.getenv("REPURPOSE_SYNC") == "1":
        run(jid, text)
    else:
        threading.Thread(target=run, args=(jid, text), daemon=True).start()
    return job(jid)


@router.get("/api/repurpose/{jid}", dependencies=[Depends(admin_dep)])
def job(jid: int):
    j = db.row("SELECT * FROM repurpose_jobs WHERE id=?", (jid,))
    if not j:
        raise HTTPException(404)
    j["ideas"], j["script_ids"] = json.loads(j["ideas"]), json.loads(j["script_ids"])
    return j


@router.get("/api/clients/{cid}/repurpose", dependencies=[Depends(admin_dep)])
def jobs(cid: int):
    return [job(r["id"]) for r in db.rows("SELECT id FROM repurpose_jobs WHERE client_id=? ORDER BY id DESC LIMIT 10", (cid,))]

"""Knowledge bot: the business uploads its menus, price lists, manuals, policies and past Q&A,
and the website chat, the phone receptionist and staff can get accurate answers from them.

Documents are split into passages and indexed with SQLite full-text search (fast, free, offline, on the box).
For each question the best passages are handed to Ergo with strict instructions: answer only from them,
say "I'm not sure" otherwise, and name the source document.
"""
import io
import re
import zipfile

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

import db
import ergo

router = APIRouter()
db.conn().executescript("""
CREATE TABLE IF NOT EXISTS kb_docs(id INTEGER PRIMARY KEY, client_id INTEGER, name TEXT, chars INTEGER, audience TEXT DEFAULT 'public',
  created TEXT DEFAULT (datetime('now','localtime')));
CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(text, doc_id UNINDEXED, client_id UNINDEXED, audience UNINDEXED,
  tokenize='porter unicode61');
""")
MAX_BYTES = 25 * 1024 * 1024


def admin_dep(request: Request):
    from app import admin
    admin(request.headers.get("authorization", ""))


def extract(name, data):
    n = name.lower()
    if n.endswith(".pdf"):
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
    if n.endswith(".docx"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read("word/document.xml").decode("utf8", "ignore")
        xml = re.sub(r"</w:p>", "\n", xml)
        return re.sub(r"<[^>]+>", "", xml)
    if n.endswith((".txt", ".md", ".csv", ".vtt", ".srt", ".json", ".html", ".htm")):
        t = data.decode("utf8", "ignore")
        return re.sub(r"<[^>]+>", " ", t) if n.endswith((".html", ".htm")) else t
    raise HTTPException(400, "Upload a PDF, Word (.docx), or text file")


def chunks(text, size=900, overlap=150):
    text = re.sub(r"[ \t]+", " ", re.sub(r"\n{3,}", "\n\n", text)).strip()
    out, i = [], 0
    while i < len(text):
        j = min(len(text), i + size)
        if j < len(text):  # end on a sentence/paragraph if possible
            k = max(text.rfind("\n", i, j), text.rfind(". ", i, j))
            if k > i + size // 2:
                j = k + 1
        out.append(text[i:j].strip())
        i = max(j - overlap, i + 1) if j < len(text) else j
    return [c for c in out if len(c) > 20]


def add_text(cid, name, text, audience="public"):
    parts = chunks(text)
    if not parts:
        raise HTTPException(400, "No readable text found (scanned PDFs need OCR first)")
    did = db.run("INSERT INTO kb_docs(client_id,name,chars,audience) VALUES(?,?,?,?)", (cid, name, len(text), audience))
    with db.conn() as c:
        c.executemany("INSERT INTO kb_fts(text,doc_id,client_id,audience) VALUES(?,?,?,?)", [(p, did, cid, audience) for p in parts])
    db.audit("kb.add", {"client": cid, "doc": name, "passages": len(parts)})
    return {"id": did, "name": name, "passages": len(parts)}


@router.post("/api/clients/{cid}/kb/upload", dependencies=[Depends(admin_dep)])
async def upload(cid: int, file: UploadFile = File(...), audience: str = Form("public")):
    data = await file.read()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Max 25 MB per file")
    return add_text(cid, file.filename or "document", extract(file.filename or "", data), "staff" if audience == "staff" else "public")


class TextIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=20, max_length=500000)
    audience: str = Field("public", pattern="^(public|staff)$")


@router.post("/api/clients/{cid}/kb/text", dependencies=[Depends(admin_dep)])
def add_pasted(cid: int, t: TextIn):
    return add_text(cid, t.name, t.text, t.audience)


@router.get("/api/clients/{cid}/kb", dependencies=[Depends(admin_dep)])
def list_docs(cid: int):
    return db.rows("SELECT * FROM kb_docs WHERE client_id=? ORDER BY id DESC", (cid,))


@router.delete("/api/kb/{did}", dependencies=[Depends(admin_dep)])
def delete_doc(did: int):
    with db.conn() as c:
        c.execute("DELETE FROM kb_fts WHERE doc_id=?", (did,))
        c.execute("DELETE FROM kb_docs WHERE id=?", (did,))
    return {"ok": True}


STOP = set("a an and are as at be but by can do does for from how i if in is it me my of on or our please so that the this to "
           "was we what when where which who why will with you your yall have has had there their they them".split())


def search(cid, question, k=5, staff=False):
    words = [w for w in re.findall(r"[a-z0-9']+", question.lower()) if w not in STOP and len(w) > 1]
    if not words:
        return []
    q = " OR ".join(f'"{w}"' for w in words[:12])
    aud = "" if staff else " AND f.audience='public'"
    try:
        rows = db.rows(f"SELECT f.text, f.doc_id, d.name, bm25(kb_fts) AS score FROM kb_fts f JOIN kb_docs d ON d.id=f.doc_id "
                       f"WHERE kb_fts MATCH ? AND f.client_id=?{aud} ORDER BY score LIMIT ?", (q, cid, k))
    except Exception:  # noqa: BLE001
        return []
    return rows


def context_for(cid, question, staff=False):
    hits = search(cid, question, staff=staff)
    return "\n\n".join(f"[{h['name']}]\n{h['text']}" for h in hits), sorted({h["name"] for h in hits})


def answer(cid, question, staff=False, max_words=80):
    from app import profile
    c = db.row("SELECT * FROM clients WHERE id=?", (cid,))
    ctx, sources = context_for(cid, question, staff)
    out = ergo.once(
        f"You answer questions for {c['name']} using ONLY the business info and documents below. If the answer isn't there, "
        f"say you're not sure and suggest calling {c['phone'] or 'the business'}. Never invent prices, policies or hours. "
        f"Keep it under {max_words} words.\n\nBUSINESS INFO:\n{profile(c)}\n\nDOCUMENTS:\n{ctx or '(none matched)'}",
        question, max_tokens=400, temperature=0.2)
    return {"answer": out, "sources": sources}


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=500)
    staff: bool = True


@router.post("/api/clients/{cid}/kb/ask", dependencies=[Depends(admin_dep)])
def ask(cid: int, a: AskIn):
    return answer(cid, a.question, staff=a.staff, max_words=150)

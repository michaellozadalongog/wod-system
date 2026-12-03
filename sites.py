"""AI website maker.

Ergo writes the site's CONTENT as structured data (never raw HTML), and a fixed template renders it.
That keeps every site fast, mobile-first, consistent, and safe (all text is escaped, so a bad AI output
can't inject scripts onto the same server as the dashboard).

Every site includes: local-SEO schema (LocalBusiness JSON-LD), title/meta tags, click-to-call, hours,
FAQ, the WOD chat + booking widget, a text/email sign-up with consent, and Stripe pay buttons if set up.
Hosted at /site/<client key>, or download the HTML for Netlify.
"""
import html
import json
import os

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

import db
import ergo
import media

router = APIRouter()
db.conn().executescript("""
CREATE TABLE IF NOT EXISTS sites(
  id INTEGER PRIMARY KEY, client_id INTEGER, version INTEGER, content TEXT, published INTEGER DEFAULT 0,
  created TEXT DEFAULT CURRENT_TIMESTAMP);
""")
STYLES = {
    "island": {"primary": "#0b5f59", "accent": "#ff5a36", "bg": "#fbf8f3", "font": "Outfit"},
    "sunset": {"primary": "#7a2e12", "accent": "#ffb366", "bg": "#fff8f0", "font": "Fraunces"},
    "clean": {"primary": "#111827", "accent": "#2563eb", "bg": "#ffffff", "font": "Inter"},
    "bold": {"primary": "#1e1b4b", "accent": "#facc15", "bg": "#f8fafc", "font": "Archivo Black"},
}
SECTION_ORDER = ["services", "pay", "why", "faq", "contact"]
SECTION_LABELS = {"services": "Services", "pay": "Pay online (Stripe)", "why": "Why us + about", "faq": "Questions", "contact": "Hours, location + sign-up"}
DAYS = [("mon", "Monday"), ("tue", "Tuesday"), ("wed", "Wednesday"), ("thu", "Thursday"), ("fri", "Friday"),
        ("sat", "Saturday"), ("sun", "Sunday")]


def admin_dep(request: Request):
    from app import admin
    admin(request.headers.get("authorization", ""))


def e(x):
    return html.escape(str(x or ""), quote=True)


def safe_url(u):
    u = str(u or "").strip()
    return u if u.startswith(("https://", "http://", "/", "tel:", "mailto:")) else ""


class SiteReq(BaseModel):
    style: str = Field("island", pattern="^(island|sunset|clean|bold)$")
    notes: str = Field("", description="Anything the owner wants on the site")
    hero_image: bool = True


@router.post("/api/clients/{cid}/site", dependencies=[Depends(admin_dep)])
def make_site(cid: int, req: SiteReq):
    from app import BRAND, profile
    c = db.row("SELECT * FROM clients WHERE id=?", (cid,))
    if not c:
        raise HTTPException(404)
    raw = ergo.once(
        BRAND + "\n" + profile(c) + "\nYou write website copy that converts local visitors into calls and bookings, "
        "and ranks for '<service> near <town>' searches. Use only facts provided; never invent prices, awards, years, "
        "reviews or guarantees. Where a fact is missing, leave it out.",
        f"Owner notes: {req.notes or 'none'}\nReply with ONLY JSON:\n"
        '{"seo_title":"<60 chars incl. service + town","meta_description":"<155 chars","headline":"...","subhead":"...",'
        '"cta":"button text","about":"2 short paragraphs","services":[{"name":"...","description":"...","price":"only if given"}],'
        '"why_us":["3 short points"],"faq":[{"q":"...","a":"..."}],"service_area":["towns"],"hero_image_prompt":"realistic photo idea, no text"}',
        max_tokens=2500, temperature=0.6)
    try:
        content = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
    except ValueError:
        content = {"headline": c["name"], "subhead": c["services"] or "", "about": raw[:800], "services": [], "faq": [],
                   "why_us": [], "cta": "Call now", "seo_title": c["name"], "meta_description": (c["services"] or "")[:150]}
    content["style"] = req.style
    if req.hero_image:
        try:
            content["hero_image"] = media.image(content.get("hero_image_prompt") or f"{c['name']} {c['industry'] or ''} in Hawaii", "1536x1024" if not media.MOCK else "1024x1024")
        except Exception as ex:  # noqa: BLE001
            content["hero_note"] = f"image skipped: {ex}"[:200]
    ver = (db.row("SELECT MAX(version) v FROM sites WHERE client_id=?", (cid,))["v"] or 0) + 1
    sid = db.run("INSERT INTO sites(client_id,version,content) VALUES(?,?,?)", (cid, ver, json.dumps(content)))
    return {"id": sid, "version": ver, "content": content}


@router.get("/api/clients/{cid}/sites", dependencies=[Depends(admin_dep)])
def list_sites(cid: int):
    out = db.rows("SELECT * FROM sites WHERE client_id=? ORDER BY version DESC LIMIT 10", (cid,))
    for s in out:
        s["content"] = json.loads(s["content"])
    return out


@router.put("/api/sites/{sid}", dependencies=[Depends(admin_dep)])
def edit_site(sid: int, body: dict):
    s = db.row("SELECT * FROM sites WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404)
    db.run("UPDATE sites SET content=? WHERE id=?", (json.dumps(body.get("content", {})), sid))
    return {"ok": True}


@router.post("/api/sites/{sid}/publish", dependencies=[Depends(admin_dep)])
def publish_site(sid: int):
    s = db.row("SELECT * FROM sites WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404)
    db.run("UPDATE sites SET published=0 WHERE client_id=?", (s["client_id"],))
    db.run("UPDATE sites SET published=1 WHERE id=?", (sid,))
    db.audit("site.publish", sid)
    return {"ok": True}


def hours_rows(c):
    try:
        h = json.loads(c["hours"] or "{}")
    except ValueError:
        h = {}
    return [(name, f"{h[k][0]}–{h[k][1]}" if h.get(k) else "Closed", k, h.get(k)) for k, name in DAYS]


def render(c, content, base=""):
    st = STYLES.get(content.get("style"), STYLES["island"])
    base = base or os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
    key = c["public_key"]
    tel = "".join(ch for ch in (c["phone"] or "") if ch.isdigit() or ch == "+")
    hero = safe_url(content.get("hero_image"))
    if hero.startswith("/"):
        hero = base + hero
    pay = [p for p in db.rows("SELECT * FROM stripe_items WHERE client_id=? AND payment_link!='' AND show_on_site=1", (c["id"],))] \
        if db.row("SELECT name FROM sqlite_master WHERE name='stripe_items'") else []
    hrs = hours_rows(c)
    schema = {"@context": "https://schema.org", "@type": "LocalBusiness", "name": c["name"],
              "telephone": c["phone"] or None, "url": c["website"] or None,
              "address": {"@type": "PostalAddress", "streetAddress": c.get("address") or None,
                          "addressLocality": c["city"] or None, "addressRegion": "HI", "addressCountry": "US"},
              "areaServed": content.get("service_area") or None, "image": hero or None,
              "openingHoursSpecification": [{"@type": "OpeningHoursSpecification", "dayOfWeek": n, "opens": v[0], "closes": v[1]}
                                            for n, _, _, v in hrs if v]}
    faq_schema = {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": f.get("q"), "acceptedAnswer": {"@type": "Answer", "text": f.get("a")}}
        for f in content.get("faq", [])]}
    jl = lambda o: json.dumps(o).replace("</", "<\\/")
    font = st["font"].replace(" ", "+")
    blocks = {
        "services": f"""<section class="alt"><div class="w"><h2>Services</h2><div class="grid">{''.join(f'<div class="card"><h3>{e(s.get("name"))}</h3><p>{e(s.get("description"))}</p>{f"<div class=price>{e(s.get('price'))}</div>" if s.get("price") else ""}</div>' for s in content.get('services', []))}</div></div></section>""",
        "pay": f"""{f'<section><div class="w"><h2>Pay online</h2><div class="grid">' + ''.join(f'<div class="card"><h3>{e(p["name"])}</h3><div class="price">${p["amount_cents"]/100:,.2f}{"/mo" if p["kind"]=="monthly" else ""}</div><p><a class="btn" href="{e(safe_url(p["payment_link"]))}">Pay securely</a></p></div>' for p in pay) + '</div><p class="small">Payments processed by Stripe.</p></div></section>' if pay else ''}""",
        "why": f"""<section><div class="w"><h2>Why {e(c['name'])}</h2><div class="grid">{''.join(f'<div class="card">{e(x)}</div>' for x in content.get('why_us', []))}</div>
<p style="margin-top:20px">{'</p><p>'.join(e(p) for p in str(content.get('about', '')).split(chr(10)) if p.strip())}</p></div></section>""",
        "faq": f"""<section class="alt"><div class="w"><h2>Questions</h2>{''.join(f'<details><summary>{e(f.get("q"))}</summary><p>{e(f.get("a"))}</p></details>' for f in content.get('faq', []))}</div></section>""",
        "contact": f"""<section><div class="w grid"><div><h2>Hours</h2><table>{''.join(f'<tr><td>{n}</td><td>{t}</td></tr>' for n, t, _, _ in hrs)}</table>
<p>{e(c.get('address') or '')} {e(c['city'])}{', HI' if c['city'] else ''}</p>{f'<p>Serving {e(", ".join(content.get("service_area", [])))}</p>' if content.get('service_area') else ''}</div>
<div id="join"><h2>Get updates</h2><form id="sub"><input name="name" placeholder="Name"><input name="phone" placeholder="Mobile number"><input name="email" placeholder="Email">
<label class="small"><input type="checkbox" name="sms" style="width:auto"> <span id="ct">Text me offers and updates.</span></label><br>
<label class="small"><input type="checkbox" name="em" style="width:auto"> Email me offers and updates.</label><br><button class="btn" style="border:0;margin-top:8px">Sign up</button><p id="sm" class="small"></p></form></div></div></section>""",
    }
    order = [x for x in (content.get('sections') or SECTION_ORDER) if x in blocks] + [x for x in SECTION_ORDER if x not in (content.get('sections') or SECTION_ORDER)]
    body = ''.join(blocks[x] for x in order if x not in (content.get('hidden') or []))
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(content.get('seo_title') or c['name'])}</title><meta name="description" content="{e(content.get('meta_description'))}">
<meta property="og:title" content="{e(content.get('seo_title') or c['name'])}"><meta property="og:description" content="{e(content.get('meta_description'))}">
{f'<meta property="og:image" content="{e(hero)}">' if hero else ''}
<link href="https://fonts.googleapis.com/css2?family={font}:wght@400;700;800&family=Inter:wght@400;600&display=swap" rel="stylesheet">
<script type="application/ld+json">{jl(schema)}</script><script type="application/ld+json">{jl(faq_schema)}</script>
<style>
:root{{--p:{st['primary']};--a:{st['accent']};--bg:{st['bg']}}}*{{box-sizing:border-box}}
body{{margin:0;font:17px/1.6 Inter,system-ui,sans-serif;color:#1a1a1a;background:var(--bg)}}
h1,h2,h3{{font-family:'{st['font']}',system-ui,sans-serif;line-height:1.1;margin:0 0 12px}}
.w{{max-width:1100px;margin:auto;padding:0 20px}}nav{{display:flex;justify-content:space-between;align-items:center;padding:14px 20px;background:var(--p);color:#fff;position:sticky;top:0;z-index:5}}
nav b{{font-size:18px}}.btn{{display:inline-block;background:var(--a);color:#111;font-weight:700;padding:13px 22px;border-radius:12px;text-decoration:none;min-height:44px}}
.ghost{{background:transparent;border:2px solid currentColor;color:inherit}}
.hero{{display:grid;grid-template-columns:1.1fr 1fr;gap:30px;align-items:center;padding:56px 0}}@media(max-width:760px){{.hero{{grid-template-columns:1fr;padding:30px 0}}}}
.hero h1{{font-size:clamp(34px,5vw,56px);color:var(--p)}}.hero img{{width:100%;border-radius:22px;aspect-ratio:4/3;object-fit:cover;background:#ddd}}
section{{padding:44px 0}}.alt{{background:#fff}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:16px}}
.card{{background:var(--bg);border-radius:18px;padding:20px;border:1px solid #0001}}.price{{color:var(--p);font-weight:700}}
details{{background:#fff;border-radius:14px;padding:14px 18px;margin:8px 0;border:1px solid #0001}}summary{{font-weight:600;cursor:pointer}}
table{{border-collapse:collapse}}td{{padding:4px 16px 4px 0}}form input{{padding:12px;border:1px solid #ccc;border-radius:10px;font:16px Inter;width:100%;margin:4px 0}}
footer{{background:var(--p);color:#fff;padding:30px 0;font-size:15px}}.small{{font-size:13px;opacity:.75}}
</style></head><body>
{f'<div style="background:#b91c1c;color:#fff;padding:14px 20px;font-weight:700;text-align:center">⚠️ {e(c.get("emergency_message") or "We are closed due to an emergency.")} Follow official instructions. Danger? Call 911.</div>' if c.get('emergency_on') else ''}
<nav><b>{e(c['name'])}</b>{f'<a class="btn" href="tel:{e(tel)}">Call {e(c["phone"])}</a>' if tel else ''}</nav>
<div class="w"><div class="hero"><div><h1>{e(content.get('headline'))}</h1><p style="font-size:19px">{e(content.get('subhead'))}</p>
<a class="btn" href="#book" onclick="document.querySelector('.wod-btn')&&document.querySelector('.wod-btn').click();return false">{e(content.get('cta') or 'Book now')}</a>
{f' <a class="btn ghost" href="tel:{e(tel)}">Call</a>' if tel else ''}</div>{f'<img src="{e(hero)}" alt="{e(c["name"])}">' if hero else ''}</div></div>
{body}
<footer><div class="w"><b>{e(c['name'])}</b><br>{e(c['phone'])} · {e(c['city'])}, Hawaii<br>
{' · '.join(f'<a style="color:#fff" href="{e(safe_url(u))}" rel="noopener">{k.title()}</a>' for k, u in json.loads(c.get('social_links') or '{}').items() if safe_url(u))}<br>{policy_links(c, base)}<span class="small">Website by West Oahu Digital</span></div></footer>
<script src="{e(base)}/static/widget.js" data-key="{e(key)}" data-color="{st['primary']}"></script>
<script>{{const f=document.getElementById('sub'),api='{e(base)}/api/public/{e(key)}';
fetch(api+'/consent-text').then(r=>r.json()).then(d=>document.getElementById('ct').textContent=d.text).catch(()=>{{}});
f.onsubmit=ev=>{{ev.preventDefault();const d=new FormData(f);fetch(api+'/subscribe',{{method:'POST',headers:{{'Content-Type':'application/json'}},
body:JSON.stringify({{name:d.get('name'),phone:d.get('phone'),email:d.get('email'),sms_consent:!!d.get('sms'),email_consent:!!d.get('em')}})}})
.then(r=>r.json()).then(r=>{{document.getElementById('sm').textContent=r.message||r.detail;f.reset()}})}}}}</script>
</body></html>"""


def policy_links(c, base=""):
    try:
        import legal
        pol = legal.published_policies(c["id"])
    except Exception:  # noqa: BLE001
        return ""
    names = {"privacy": "Privacy Policy", "sms-terms": "Text Message Terms"}
    links = [f'<a style="color:#fff" href="{e(base)}/legal/{e(c["public_key"])}/{p}">{n}</a>' for p, n in names.items() if pol.get(p)]
    return (" · ".join(links) + "<br>") if links else ""


def _client_site(key, sid=None):
    from app import client_by_key
    c = client_by_key(key)
    s = db.row("SELECT * FROM sites WHERE id=? AND client_id=?", (sid, c["id"])) if sid else \
        db.row("SELECT * FROM sites WHERE client_id=? AND published=1", (c["id"],))
    if not s:
        raise HTTPException(404, "No published site yet")
    return c, json.loads(s["content"])


@router.get("/site/{key}", response_class=HTMLResponse)
def public_site(key: str, request: Request):
    c, content = _client_site(key)
    return HTMLResponse(render(c, content, str(request.base_url).rstrip("/")), headers={
        "Content-Security-Policy": "default-src 'self'; img-src 'self' data: https:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                                   "font-src https://fonts.gstatic.com; script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'"})


@router.get("/api/sites/{sid}/preview", dependencies=[Depends(admin_dep)], response_class=HTMLResponse)
def preview(sid: int, request: Request):
    s = db.row("SELECT * FROM sites WHERE id=?", (sid,))
    c = db.row("SELECT * FROM clients WHERE id=?", (s["client_id"],))
    return render(c, json.loads(s["content"]), str(request.base_url).rstrip("/"))


@router.get("/api/sites/{sid}/download", dependencies=[Depends(admin_dep)])
def download(sid: int):
    s = db.row("SELECT * FROM sites WHERE id=?", (sid,))
    c = db.row("SELECT * FROM clients WHERE id=?", (s["client_id"],))
    base = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
    if not base:
        raise HTTPException(400, "Set PUBLIC_BASE_URL so the downloaded site can reach the chat, booking and sign-up")
    return Response(render(c, json.loads(s["content"]), base), media_type="text/html",
                    headers={"Content-Disposition": f'attachment; filename="index.html"'})


# ---------------- visual editor helpers ----------------
from fastapi import File, UploadFile  # noqa: E402


class PreviewIn(BaseModel):
    client_id: int
    content: dict


@router.post("/api/sites/preview-content", dependencies=[Depends(admin_dep)], response_class=HTMLResponse)
def preview_content(p: PreviewIn, request: Request):
    c = db.row("SELECT * FROM clients WHERE id=?", (p.client_id,))
    if not c:
        raise HTTPException(404)
    return render(c, p.content, str(request.base_url).rstrip("/"))


class RewriteIn(BaseModel):
    text: str = Field("", max_length=4000)
    field: str = Field("", max_length=60)
    instruction: str = Field("make it punchier", max_length=300)


@router.post("/api/sites/{sid}/rewrite", dependencies=[Depends(admin_dep)])
def rewrite(sid: int, r: RewriteIn):
    from app import BRAND, profile
    s = db.row("SELECT * FROM sites WHERE id=?", (sid,))
    c = db.row("SELECT * FROM clients WHERE id=?", (s["client_id"],))
    out = ergo.once(BRAND + "\n" + profile(c) + "\nRewrite website copy. Keep every fact; never add prices, awards, years, "
                    "reviews or guarantees that aren't in the original or the business info. Reply with only the new text.",
                    f"Field: {r.field}\nInstruction: {r.instruction}\nCurrent text:\n{r.text}", max_tokens=700, temperature=0.7)
    return {"text": out.strip().strip('"')}


class AIEditIn(BaseModel):
    content: dict
    instruction: str = Field(..., min_length=2, max_length=600)
    history: list[str] = Field(default_factory=list, max_length=8)


EDITABLE = {"seo_title": str, "meta_description": str, "headline": str, "subhead": str, "cta": str, "about": str,
            "services": list, "why_us": list, "faq": list, "service_area": list, "style": str, "sections": list,
            "hidden": list, "hero_image_prompt": str}
LIMITS = {"seo_title": 70, "meta_description": 170, "headline": 120, "subhead": 300, "cta": 40, "about": 2500,
          "hero_image_prompt": 300}
DAY_KEYS = [k for k, _ in DAYS]


def _clean_edit(old, new):
    """Keep only known fields with the right shape, so an AI reply can never break the template."""
    out = dict(old)
    for k, typ in EDITABLE.items():
        if k not in new or not isinstance(new[k], typ):
            continue
        v = new[k]
        if typ is str:
            v = v.strip()[:LIMITS.get(k, 500)]
            if k == "style" and v not in STYLES:
                continue
        elif k == "services":
            v = [{"name": str(x.get("name", ""))[:80], "description": str(x.get("description", ""))[:400],
                  "price": str(x.get("price", "") or "")[:40]} for x in v[:20] if isinstance(x, dict) and x.get("name")]
        elif k == "faq":
            v = [{"q": str(x.get("q", ""))[:200], "a": str(x.get("a", ""))[:800]} for x in v[:15] if isinstance(x, dict) and x.get("q")]
        elif k in ("why_us", "service_area"):
            v = [str(x)[:160] for x in v[:12] if str(x).strip()]
        elif k in ("sections", "hidden"):
            v = [x for x in v if x in SECTION_ORDER]
            if k == "sections":
                v = list(dict.fromkeys(v)) + [x for x in SECTION_ORDER if x not in v]
        out[k] = v
    return out


def _clean_hours(h):
    if not isinstance(h, dict):
        return None
    out = {}
    for d in DAY_KEYS:
        v = h.get(d)
        if isinstance(v, list) and len(v) == 2 and all(isinstance(t, str) and len(t) == 5 and t[2] == ":" for t in v):
            out[d] = v
    return out


@router.post("/api/sites/{sid}/ai-edit", dependencies=[Depends(admin_dep)])
def ai_edit(sid: int, r: AIEditIn):
    """Live AI editor: the owner says what to change in plain words; Ergo returns the updated content.
    Nothing is saved here; the editor previews it and the owner saves or undoes."""
    from app import BRAND, profile
    s = db.row("SELECT * FROM sites WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404)
    c = db.row("SELECT * FROM clients WHERE id=?", (s["client_id"],))
    current = {k: r.content.get(k) for k in EDITABLE if k in r.content}
    hours = json.loads(c["hours"] or "{}")
    system = (BRAND + "\n" + profile(c) + "\nYou edit a small-business website by changing its content JSON. "
              "Make exactly the change the owner asks for and leave everything else word-for-word the same. "
              "Never invent prices, awards, years in business, reviews, licenses or guarantees; if the owner gives one, use it. "
              f"Sections you may reorder or hide: {SECTION_ORDER}. Styles: {list(STYLES)}. "
              "Opening hours are stored separately as {day:[open,close]} in 24h time with days " + ",".join(DAY_KEYS) +
              "; a closed day is left out. Only include \"hours\" if the owner changes them. "
              "If the request can't be done with these fields (e.g. new photos, a new page), say so in summary and change nothing.")
    prompt = ("Earlier requests this session: " + ("; ".join(r.history[-5:]) or "none") +
              f"\n\nCurrent hours: {json.dumps(hours)}\nCurrent content:\n{json.dumps(current, ensure_ascii=False)}"
              f"\n\nOwner's request: {r.instruction}\n\nReply with ONLY JSON: "
              '{"summary":"one short sentence of what you changed","content":{...full updated content...},"hours":{...only if changed}}')
    raw = ergo.once(system, prompt, max_tokens=4000, temperature=0.3)
    try:
        data = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
        new = data.get("content") or {}
        if not isinstance(new, dict):
            raise ValueError
    except ValueError:
        return {"ok": False, "summary": "I couldn't make that change. Try saying it another way.", "content": r.content}
    merged = _clean_edit(r.content, new)
    changed = sorted(k for k in EDITABLE if merged.get(k) != r.content.get(k))
    out = {"ok": True, "summary": str(data.get("summary", ""))[:300] or "Updated.", "content": merged, "changed": changed}
    h = _clean_hours(data.get("hours"))
    if h is not None and h != hours:
        out["hours"] = h
    db.audit("site.ai_edit", {"site": sid, "ask": r.instruction[:200]})
    return out


@router.put("/api/sites/{sid}/hours", dependencies=[Depends(admin_dep)])
def set_hours(sid: int, body: dict):
    s = db.row("SELECT * FROM sites WHERE id=?", (sid,))
    h = _clean_hours(body.get("hours"))
    if not s or h is None:
        raise HTTPException(400, "Bad hours")
    db.run("UPDATE clients SET hours=? WHERE id=?", (json.dumps(h), s["client_id"]))
    db.audit("client.hours", s["client_id"])
    return {"ok": True, "hours": h}


@router.post("/api/sites/{sid}/hero", dependencies=[Depends(admin_dep)])
async def hero(sid: int, request: Request, file: UploadFile | None = File(None)):
    s = db.row("SELECT * FROM sites WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404)
    content = json.loads(s["content"])
    if file is not None:
        data = await file.read()
        if len(data) > 15 * 1024 * 1024:
            raise HTTPException(413, "Max 15 MB")
        try:
            url = media.save_upload(data, file.filename or "hero.jpg")
        except ValueError as ex:
            raise HTTPException(400, str(ex))
    else:
        body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        try:
            url = media.image(body.get("prompt") or content.get("hero_image_prompt") or "local Hawaii business storefront", "1536x1024" if not media.MOCK else "1024x1024")
        except Exception as ex:  # noqa: BLE001
            raise HTTPException(502, f"Image failed: {ex}")
    content["hero_image"] = url
    db.run("UPDATE sites SET content=? WHERE id=?", (json.dumps(content), sid))
    return {"hero_image": url}


@router.post("/api/sites/{sid}/copy", dependencies=[Depends(admin_dep)])
def copy_version(sid: int):
    s = db.row("SELECT * FROM sites WHERE id=?", (sid,))
    ver = (db.row("SELECT MAX(version) v FROM sites WHERE client_id=?", (s["client_id"],))["v"] or 0) + 1
    nid = db.run("INSERT INTO sites(client_id,version,content) VALUES(?,?,?)", (s["client_id"], ver, s["content"]))
    return {"id": nid, "version": ver}


@router.get("/api/site-sections")
def site_sections():
    return {"order": SECTION_ORDER, "labels": SECTION_LABELS, "styles": list(STYLES)}


# ---------------- hosting: custom domains on this box + Netlify ----------------
_c = {r["name"] for r in db.rows("PRAGMA table_info(clients)")}
for col in ("custom_domain", "netlify_site_id", "netlify_url", "hosting_fee"):
    if col not in _c:
        db.run(f"ALTER TABLE clients ADD COLUMN {col} " + ("REAL DEFAULT 0" if col == "hosting_fee" else "TEXT"))
NETLIFY_TOKEN = os.getenv("NETLIFY_TOKEN", "")


def site_for_host(host):
    """Used by the app: a request whose Host is a client's custom domain gets that client's live site at '/'."""
    host = (host or "").split(":")[0].lower().removeprefix("www.")
    if not host or host in ("localhost", "127.0.0.1", "testserver"):
        return None
    c = db.row("SELECT * FROM clients WHERE lower(custom_domain)=?", (host,))
    if not c:
        return None
    s = db.row("SELECT * FROM sites WHERE client_id=? AND published=1", (c["id"],))
    return (c, json.loads(s["content"])) if s else None


class DomainIn(BaseModel):
    domain: str = Field("", max_length=120)
    hosting_fee: float = 0


@router.put("/api/clients/{cid}/domain", dependencies=[Depends(admin_dep)])
def set_domain(cid: int, d: DomainIn):
    import re as _re
    dom = d.domain.strip().lower().removeprefix("https://").removeprefix("http://").removeprefix("www.").strip("/")
    if dom and not _re.fullmatch(r"(?=.{4,120}$)([a-z0-9-]+\.)+[a-z]{2,}", dom):
        raise HTTPException(400, "Enter a domain like kaloandco.com")
    if dom and db.row("SELECT id FROM clients WHERE lower(custom_domain)=? AND id!=?", (dom, cid)):
        raise HTTPException(409, "Another client already uses that domain")
    db.run("UPDATE clients SET custom_domain=?, hosting_fee=? WHERE id=?", (dom or None, d.hosting_fee, cid))
    db.audit("hosting.domain", {"client": cid, "domain": dom})
    return hosting(cid)


@router.get("/api/clients/{cid}/hosting", dependencies=[Depends(admin_dep)])
def hosting(cid: int):
    c = db.row("SELECT * FROM clients WHERE id=?", (cid,))
    return {"domain": c.get("custom_domain"), "hosting_fee": c.get("hosting_fee") or 0, "netlify_url": c.get("netlify_url"),
            "netlify_ready": bool(NETLIFY_TOKEN) or MOCK_NET, "box_url": f"/site/{c['public_key']}",
            "steps": [
                "Buy the domain (Cloudflare Registrar is at-cost) or have the owner add it to your Cloudflare account.",
                "Cloudflare → Zero Trust → Tunnels → this box's tunnel → Public hostname: the domain (and www) → http://app:8000.",
                "Save the domain here. Visitors to the domain now get this client's live website, with HTTPS from Cloudflare.",
            ]}


MOCK_NET = os.getenv("ERGO_MOCK", "0") == "1"


def _netlify(path, data=None, method=None, ctype="application/json"):
    import urllib.request
    body = data if isinstance(data, (bytes, type(None))) else json.dumps(data).encode()
    r = urllib.request.Request("https://api.netlify.com/api/v1/" + path, data=body, method=method or ("POST" if body else "GET"),
                               headers={"Authorization": f"Bearer {NETLIFY_TOKEN}", "Content-Type": ctype})
    try:
        with urllib.request.urlopen(r, timeout=120) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as ex:
        raise HTTPException(502, f"Netlify: {ex.read().decode()[:200]}")


@router.post("/api/sites/{sid}/netlify", dependencies=[Depends(admin_dep)])
def deploy_netlify(sid: int):
    """Publishes the site as a static page on Netlify. Chat, booking, sign-up and pay buttons still call this box."""
    import io as _io
    import zipfile
    s = db.row("SELECT * FROM sites WHERE id=?", (sid,))
    c = db.row("SELECT * FROM clients WHERE id=?", (s["client_id"],))
    base = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
    if not base:
        raise HTTPException(400, "Set PUBLIC_BASE_URL (the box's public address) so the Netlify site can reach chat and booking")
    if not NETLIFY_TOKEN and not MOCK_NET:
        raise HTTPException(400, "Add NETLIFY_TOKEN to .env (Netlify → User settings → Applications → Personal access token)")
    page = render(c, json.loads(s["content"]), base)
    buf = _io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("index.html", page)
        z.writestr("_headers", "/*\n  X-Frame-Options: DENY\n  Referrer-Policy: strict-origin-when-cross-origin\n")
    if MOCK_NET and not NETLIFY_TOKEN:
        url = f"https://{c['public_key'].lower()[:8]}-wod.netlify.app"
        db.run("UPDATE clients SET netlify_site_id=?, netlify_url=? WHERE id=?", ("mock", url, c["id"]))
        return {"url": url, "bytes": len(buf.getvalue())}
    site_id = c.get("netlify_site_id")
    if not site_id:
        import re as _re
        slug = _re.sub(r"[^a-z0-9]+", "-", c["name"].lower()).strip("-")[:30] + "-" + c["public_key"].lower()[:5]
        created = _netlify("sites", {"name": slug, **({"custom_domain": c["custom_domain"]} if c.get("custom_domain") else {})})
        site_id = created["id"]
        db.run("UPDATE clients SET netlify_site_id=? WHERE id=?", (site_id, c["id"]))
    dep = _netlify(f"sites/{site_id}/deploys", buf.getvalue(), ctype="application/zip")
    url = dep.get("ssl_url") or dep.get("url") or ""
    db.run("UPDATE clients SET netlify_url=? WHERE id=?", (url, c["id"]))
    db.audit("hosting.netlify", {"client": c["id"], "site": site_id})
    return {"url": url}

"""Link social media accounts with 'Connect' buttons (OAuth), instead of pasting tokens.

  Facebook + Instagram (Meta)   → post to the Page and Instagram, read ad results
  Google                        → Business Profile posts + YouTube Shorts uploads
  TikTok                        → send finished videos to the owner's TikTok drafts (they tap Post in the app)

You register ONE developer app per platform for West Oahu Digital and put its keys in .env.
Each business owner then taps Connect and logs in with their own account.
Before Meta/Google/TikTok approve your app (app review), only accounts you add as testers can connect.
"""
import hashlib
import re
import hmac
import json
import os
import secrets
import time
import urllib.parse
import urllib.request

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

import db

router = APIRouter()
MOCK = os.getenv("ERGO_MOCK", "0") == "1"
META_V = os.getenv("META_API_VERSION", "v21.0")
CFG = {
    "meta": (os.getenv("META_APP_ID", ""), os.getenv("META_APP_SECRET", "")),
    "google": (os.getenv("GOOGLE_OAUTH_CLIENT_ID", ""), os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "")),
    "tiktok": (os.getenv("TIKTOK_CLIENT_KEY", ""), os.getenv("TIKTOK_CLIENT_SECRET", "")),
}
SCOPES = {
    "meta": "pages_show_list,pages_manage_posts,pages_read_engagement,instagram_basic,instagram_content_publish,business_management,ads_read",
    "google": "https://www.googleapis.com/auth/business.manage https://www.googleapis.com/auth/youtube.upload",
    "tiktok": "user.info.basic,video.upload",
}
LABEL = {"meta": "Facebook + Instagram", "google": "Google Business + YouTube", "tiktok": "TikTok"}

db.conn().executescript("""
CREATE TABLE IF NOT EXISTS social_accounts(
  id INTEGER PRIMARY KEY, client_id INTEGER, provider TEXT, account_name TEXT, access_token TEXT, refresh_token TEXT,
  expires_at REAL, extra TEXT DEFAULT '{}', connected TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(client_id, provider));
""")
if "social_links" not in {r["name"] for r in db.rows("PRAGMA table_info(clients)")}:
    db.run("ALTER TABLE clients ADD COLUMN social_links TEXT DEFAULT '{}'")


def admin_dep(request: Request):
    from app import admin
    admin(request.headers.get("authorization", ""))


def _secret():
    from app import ADMIN_TOKEN
    return (os.getenv("CREW_SECRET") or ADMIN_TOKEN).encode()


def base(request):
    return os.getenv("PUBLIC_BASE_URL", "").rstrip("/") or str(request.base_url).rstrip("/")


def redirect_uri(request, provider):
    return f"{base(request)}/oauth/{provider}/callback"


def _req(url, data=None, headers=None, form=True, method=None):
    h = dict(headers or {})
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode() if form else json.dumps(data).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json; charset=UTF-8"
    r = urllib.request.Request(url, data=body, headers=h, method=method or ("POST" if body is not None else "GET"))
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{e.code}: {e.read().decode()[:300]}")


def account(cid, provider):
    a = db.row("SELECT * FROM social_accounts WHERE client_id=? AND provider=?", (cid, provider))
    if a:
        a["extra"] = json.loads(a["extra"] or "{}")
    return a


def save(cid, provider, name, access, refresh, expires_in, extra):
    db.run("INSERT INTO social_accounts(client_id,provider,account_name,access_token,refresh_token,expires_at,extra) "
           "VALUES(?,?,?,?,?,?,?) ON CONFLICT(client_id,provider) DO UPDATE SET account_name=excluded.account_name, "
           "access_token=excluded.access_token, refresh_token=COALESCE(excluded.refresh_token, social_accounts.refresh_token), "
           "expires_at=excluded.expires_at, extra=excluded.extra, connected=CURRENT_TIMESTAMP",
           (cid, provider, name, access, refresh, time.time() + expires_in if expires_in else None, json.dumps(extra)))
    db.audit(f"social.connect.{provider}", cid)


# ---------------- connect flow ----------------
def make_state(cid, provider):
    nonce = secrets.token_urlsafe(8)
    raw = f"{cid}.{provider}.{int(time.time())}.{nonce}"
    return raw + "." + hmac.new(_secret(), raw.encode(), hashlib.sha256).hexdigest()[:24]


def read_state(state, provider):
    try:
        cid, prov, ts, nonce, sig = state.split(".")
    except ValueError:
        raise HTTPException(400, "Bad state")
    raw = f"{cid}.{prov}.{ts}.{nonce}"
    if prov != provider or not hmac.compare_digest(sig, hmac.new(_secret(), raw.encode(), hashlib.sha256).hexdigest()[:24]) \
            or time.time() - int(ts) > 900:
        raise HTTPException(400, "This connect link expired. Start again from the dashboard")
    return int(cid)


@router.post("/api/clients/{cid}/social/{provider}/start", dependencies=[Depends(admin_dep)])
def start(cid: int, provider: str, request: Request):
    if provider not in CFG:
        raise HTTPException(404)
    key, _ = CFG[provider]
    if not key and not MOCK:
        raise HTTPException(400, f"Add the {LABEL[provider]} developer app keys to .env first (see README)")
    state, ru = make_state(cid, provider), redirect_uri(request, provider)
    if provider == "meta":
        url = f"https://www.facebook.com/{META_V}/dialog/oauth?" + urllib.parse.urlencode(
            {"client_id": key, "redirect_uri": ru, "state": state, "scope": SCOPES["meta"], "response_type": "code"})
    elif provider == "google":
        url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(
            {"client_id": key, "redirect_uri": ru, "state": state, "scope": SCOPES["google"], "response_type": "code",
             "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"})
    else:
        url = "https://www.tiktok.com/v2/auth/authorize/?" + urllib.parse.urlencode(
            {"client_key": key, "redirect_uri": ru, "state": state, "scope": SCOPES["tiktok"], "response_type": "code"})
    return {"url": url}


def done_page(ok, text):
    color = "#0b5f59" if ok else "#b4321a"
    return HTMLResponse(f"<!doctype html><meta name=viewport content='width=device-width'><body style='font:18px system-ui;"
                        f"padding:40px;text-align:center'><h2 style='color:{color}'>{'Connected ✅' if ok else 'Not connected'}</h2>"
                        f"<p>{text}</p><p><a href='/'>Back to the dashboard</a></p><script>setTimeout(()=>{{try{{window.close()}}catch(e){{}}}},2500)</script>")


@router.get("/oauth/{provider}/callback", response_class=HTMLResponse)
def callback(provider: str, request: Request, code: str = "", state: str = "", error: str = "", error_description: str = ""):
    import html as _html
    if provider not in CFG:
        raise HTTPException(404)
    cid = read_state(state, provider)
    if error or not code:
        return done_page(False, _html.escape(error_description or error or "The login was cancelled."))
    try:
        name = {"meta": finish_meta, "google": finish_google, "tiktok": finish_tiktok}[provider](cid, code, redirect_uri(request, provider))
    except Exception as e:  # noqa: BLE001
        return done_page(False, "The platform said: " + _html.escape(str(e))[:300])
    return done_page(True, f"{LABEL[provider]} is linked: <b>{_html.escape(name)}</b>. You can close this tab.")


def finish_meta(cid, code, ru):
    key, sec = CFG["meta"]
    if MOCK:
        pages = [{"id": "111", "name": "Demo Page", "access_token": "mock-page-token", "ig_id": "222", "ig_username": "demo_ig"}]
        user_token, expires = "mock-user-token", 60 * 86400
    else:
        g = f"https://graph.facebook.com/{META_V}"
        short = _req(f"{g}/oauth/access_token?" + urllib.parse.urlencode(
            {"client_id": key, "client_secret": sec, "redirect_uri": ru, "code": code}))
        long = _req(f"{g}/oauth/access_token?" + urllib.parse.urlencode(
            {"grant_type": "fb_exchange_token", "client_id": key, "client_secret": sec, "fb_exchange_token": short["access_token"]}))
        user_token, expires = long["access_token"], long.get("expires_in") or 60 * 86400
        data = _req(f"{g}/me/accounts?" + urllib.parse.urlencode(
            {"fields": "id,name,access_token,instagram_business_account{id,username}", "access_token": user_token})).get("data", [])
        pages = [{"id": p["id"], "name": p["name"], "access_token": p["access_token"],
                  "ig_id": (p.get("instagram_business_account") or {}).get("id"),
                  "ig_username": (p.get("instagram_business_account") or {}).get("username")} for p in data]
    if not pages:
        raise RuntimeError("No Facebook Pages found on that login. The owner must be an admin of the business Page")
    save(cid, "meta", pages[0]["name"], user_token, None, expires, {"pages": pages, "selected": pages[0]["id"]})
    use_meta_page(cid, pages[0]["id"])
    return pages[0]["name"] + (f" + @{pages[0]['ig_username']}" if pages[0].get("ig_username") else "")


def use_meta_page(cid, page_id):
    a = account(cid, "meta")
    p = next((x for x in a["extra"]["pages"] if x["id"] == page_id), None)
    if not p:
        raise HTTPException(404, "Page not found")
    # page tokens from a long-lived user token don't expire; the existing publishers read these columns
    db.run("UPDATE clients SET meta_page_id=?, meta_page_token=?, ig_user_id=? WHERE id=?", (p["id"], p["access_token"], p.get("ig_id"), cid))
    a["extra"]["selected"] = page_id
    db.run("UPDATE social_accounts SET extra=?, account_name=? WHERE id=?", (json.dumps(a["extra"]), p["name"], a["id"]))


def finish_google(cid, code, ru):
    key, sec = CFG["google"]
    if MOCK:
        tok = {"access_token": "mock-g", "refresh_token": "mock-refresh", "expires_in": 3600}
        locs, chan = [{"name": "accounts/1/locations/2", "title": "Demo Location"}], "Demo Channel"
    else:
        tok = _req("https://oauth2.googleapis.com/token", {"code": code, "client_id": key, "client_secret": sec,
                                                           "redirect_uri": ru, "grant_type": "authorization_code"})
        auth = {"Authorization": f"Bearer {tok['access_token']}"}
        locs, chan = [], ""
        try:
            for acct in _req("https://mybusinessaccountmanagement.googleapis.com/v1/accounts", headers=auth).get("accounts", []):
                ls = _req(f"https://mybusinessbusinessinformation.googleapis.com/v1/{acct['name']}/locations?readMask=name,title",
                          headers=auth).get("locations", [])
                locs += [{"name": f"{acct['name']}/{l['name']}", "title": l.get("title", "")} for l in ls]
        except RuntimeError:
            pass  # Business Profile API not approved yet; YouTube can still work
        try:
            items = _req("https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true", headers=auth).get("items", [])
            chan = items[0]["snippet"]["title"] if items else ""
        except RuntimeError:
            pass
    if not tok.get("refresh_token"):
        raise RuntimeError("Google didn't return a refresh token. Remove the app's access in the Google account and connect again")
    save(cid, "google", (locs[0]["title"] if locs else chan) or "Google account", tok["access_token"], tok["refresh_token"],
         tok.get("expires_in", 3600), {"locations": locs, "youtube": chan})
    db.run("UPDATE clients SET gbp_refresh_token=?, gbp_location=COALESCE(?, gbp_location) WHERE id=?",
           (tok["refresh_token"], locs[0]["name"] if locs else None, cid))
    return ", ".join(x for x in [locs[0]["title"] if locs else "", f"YouTube: {chan}" if chan else ""] if x) or "Google account"


def google_token(cid):
    a = account(cid, "google")
    if not a:
        raise RuntimeError("Connect Google first")
    if a["expires_at"] and a["expires_at"] - 60 > time.time():
        return a["access_token"]
    key, sec = CFG["google"]
    t = _req("https://oauth2.googleapis.com/token", {"client_id": key, "client_secret": sec, "refresh_token": a["refresh_token"],
                                                     "grant_type": "refresh_token"})
    db.run("UPDATE social_accounts SET access_token=?, expires_at=? WHERE id=?", (t["access_token"], time.time() + t.get("expires_in", 3600), a["id"]))
    return t["access_token"]


def finish_tiktok(cid, code, ru):
    key, sec = CFG["tiktok"]
    if MOCK:
        t = {"access_token": "mock-tt", "refresh_token": "mock-tt-r", "expires_in": 86400, "open_id": "o1"}
        name = "demo_tiktok"
    else:
        t = _req("https://open.tiktokapis.com/v2/oauth/token/", {"client_key": key, "client_secret": sec, "code": code,
                                                                 "grant_type": "authorization_code", "redirect_uri": ru})
        if "access_token" not in t:
            raise RuntimeError(t.get("error_description") or "TikTok login failed")
        u = _req("https://open.tiktokapis.com/v2/user/info/?fields=display_name", headers={"Authorization": f"Bearer {t['access_token']}"})
        name = ((u.get("data") or {}).get("user") or {}).get("display_name") or "TikTok account"
    save(cid, "tiktok", name, t["access_token"], t.get("refresh_token"), t.get("expires_in", 86400), {"open_id": t.get("open_id")})
    return name


def tiktok_token(cid):
    a = account(cid, "tiktok")
    if not a:
        raise RuntimeError("Connect TikTok first")
    if a["expires_at"] and a["expires_at"] - 60 > time.time():
        return a["access_token"]
    key, sec = CFG["tiktok"]
    t = _req("https://open.tiktokapis.com/v2/oauth/token/", {"client_key": key, "client_secret": sec, "grant_type": "refresh_token",
                                                             "refresh_token": a["refresh_token"]})
    db.run("UPDATE social_accounts SET access_token=?, refresh_token=?, expires_at=? WHERE id=?",
           (t["access_token"], t.get("refresh_token", a["refresh_token"]), time.time() + t.get("expires_in", 86400), a["id"]))
    return t["access_token"]


# ---------------- video publishers ----------------
def _video_bytes(media_url):
    import media
    if not media_url or not media_url.lower().endswith((".mp4", ".mov")):
        raise RuntimeError("Needs an mp4 video. Render or upload one first")
    return (media.MEDIA_DIR / media_url.rsplit("/", 1)[-1]).read_bytes()


def post_tiktok(client, text, media_url=None):
    """Sends the video to the owner's TikTok inbox as a draft; they add sounds/caption and tap Post in the app."""
    if MOCK:
        return {"mode": "log-only"}
    data = _video_bytes(media_url)
    tok = tiktok_token(client["id"])
    init = _req("https://open.tiktokapis.com/v2/post/publish/inbox/video/init/",
                {"source_info": {"source": "FILE_UPLOAD", "video_size": len(data), "chunk_size": len(data), "total_chunk_count": 1}},
                headers={"Authorization": f"Bearer {tok}"}, form=False)
    up = init["data"]["upload_url"]
    r = urllib.request.Request(up, data=data, method="PUT", headers={
        "Content-Type": "video/mp4", "Content-Range": f"bytes 0-{len(data) - 1}/{len(data)}", "Content-Length": str(len(data))})
    urllib.request.urlopen(r, timeout=300).read()
    return {"tiktok": "sent to drafts", "publish_id": init["data"].get("publish_id"), "caption_to_paste": text[:2000]}


def post_youtube(client, text, media_url=None):
    """Uploads a YouTube Short. Private until your Google project passes YouTube's audit (YOUTUBE_PUBLIC=1 after)."""
    if MOCK:
        return {"mode": "log-only"}
    data = _video_bytes(media_url)
    tok = google_token(client["id"])
    title = (text.split("\n")[0][:90] or client["name"]) + " #Shorts"
    meta = {"snippet": {"title": title, "description": text[:4900], "categoryId": "22"},
            "status": {"privacyStatus": "public" if os.getenv("YOUTUBE_PUBLIC") == "1" else "private", "selfDeclaredMadeForKids": False}}
    r = urllib.request.Request("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
                               data=json.dumps(meta).encode(), method="POST", headers={
                                   "Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=UTF-8",
                                   "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(len(data))})
    with urllib.request.urlopen(r, timeout=60) as resp:
        loc = resp.headers["Location"]
    with urllib.request.urlopen(urllib.request.Request(loc, data=data, method="PUT", headers={"Content-Type": "video/mp4"}), timeout=600) as resp:
        v = json.loads(resp.read())
    return {"youtube": v.get("id"), "privacy": meta["status"]["privacyStatus"]}


# ---------------- dashboard API ----------------
@router.get("/api/clients/{cid}/social", dependencies=[Depends(admin_dep)])
def status(cid: int):
    c = db.row("SELECT * FROM clients WHERE id=?", (cid,))
    out = {"links": json.loads(c.get("social_links") or "{}"), "accounts": {}}
    for p in CFG:
        a = account(cid, p)
        out["accounts"][p] = {
            "label": LABEL[p], "app_ready": bool(CFG[p][0]) or MOCK, "connected": bool(a),
            "name": a["account_name"] if a else "", "since": a["connected"] if a else "",
            "pages": [{"id": x["id"], "name": x["name"], "ig": x.get("ig_username")} for x in (a["extra"].get("pages", []) if a else [])],
            "selected": a["extra"].get("selected") if a else None,
            "locations": a["extra"].get("locations", []) if a else [], "youtube": a["extra"].get("youtube") if a else ""}
    return out


@router.post("/api/clients/{cid}/social/meta/page", dependencies=[Depends(admin_dep)])
def choose_page(cid: int, body: dict):
    use_meta_page(cid, str(body.get("page_id")))
    return status(cid)


@router.post("/api/clients/{cid}/social/google/location", dependencies=[Depends(admin_dep)])
def choose_location(cid: int, body: dict):
    db.run("UPDATE clients SET gbp_location=? WHERE id=?", (str(body.get("location")), cid))
    return status(cid)


@router.delete("/api/clients/{cid}/social/{provider}", dependencies=[Depends(admin_dep)])
def disconnect(cid: int, provider: str):
    db.run("DELETE FROM social_accounts WHERE client_id=? AND provider=?", (cid, provider))
    if provider == "meta":
        db.run("UPDATE clients SET meta_page_id=NULL, meta_page_token=NULL, ig_user_id=NULL WHERE id=?", (cid,))
    if provider == "google":
        db.run("UPDATE clients SET gbp_refresh_token=NULL WHERE id=?", (cid,))
    db.audit(f"social.disconnect.{provider}", cid)
    return status(cid)


class Links(BaseModel):
    instagram: str = ""
    facebook: str = ""
    tiktok: str = ""
    youtube: str = ""


@router.put("/api/clients/{cid}/social/links", dependencies=[Depends(admin_dep)])
def set_links(cid: int, l: Links):
    clean = {}
    for k, v in l.model_dump().items():
        v = v.strip()
        if v and not v.startswith("https://"):
            handle = v.lstrip("@")
            if not re.fullmatch(r"[A-Za-z0-9._-]{1,60}", handle):
                raise HTTPException(400, f"That {k} handle doesn't look right")
            v = {"instagram": f"https://instagram.com/{handle}", "tiktok": f"https://www.tiktok.com/@{handle}",
                 "facebook": f"https://facebook.com/{handle}", "youtube": f"https://youtube.com/@{handle}"}[k]
        if v:
            clean[k] = v
    db.run("UPDATE clients SET social_links=? WHERE id=?", (json.dumps(clean), cid))
    return {"links": clean}

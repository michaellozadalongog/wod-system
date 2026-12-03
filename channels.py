"""Outbound channels: email (Amazon SES), text (Twilio), Facebook/Instagram (Meta Graph API),
Google Business Profile posts. Anything not configured runs in 'log only' mode so nothing breaks."""
import base64
import hashlib
import hmac
import json
import os
import urllib.parse
import urllib.request

MOCK = os.getenv("ERGO_MOCK", "0") == "1"
SES_FROM = os.getenv("SES_FROM_EMAIL", "")
TW_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TW_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
TW_FROM = os.getenv("TWILIO_FROM_NUMBER", "")
META_V = os.getenv("META_API_VERSION", "v21.0")
G_CLIENT = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "")
G_SECRET = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "")
PUBLIC_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")


class NotConfigured(Exception):
    pass


def _req(url, data=None, headers=None, method=None, form=False, auth=None):
    h = dict(headers or {})
    body = None
    if data is not None:
        if form:
            body = urllib.parse.urlencode(data).encode()
            h["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            body = json.dumps(data).encode()
            h["Content-Type"] = "application/json"
    if auth:
        h["Authorization"] = "Basic " + base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
    r = urllib.request.Request(url, data=body, headers=h, method=method or ("POST" if body else "GET"))
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{e.code}: {e.read().decode()[:300]}")


def public(path):
    """Absolute URL for a /media file (Instagram/Google need a public link)."""
    if path and path.startswith("/") and PUBLIC_URL:
        return PUBLIC_URL + path
    return path


# ---------- email ----------
def send_email(to, subject, text, html=None):
    if MOCK or not SES_FROM:
        return {"mode": "log-only", "to": to}
    import boto3
    body = {"Text": {"Data": text}}
    if html:
        body["Html"] = {"Data": html}
    r = boto3.client("sesv2").send_email(
        FromEmailAddress=SES_FROM, Destination={"ToAddresses": [to]},
        Content={"Simple": {"Subject": {"Data": subject}, "Body": body}})
    return {"id": r["MessageId"]}


# ---------- text ----------
def send_sms(to, body):
    if MOCK or not (TW_SID and TW_TOKEN and TW_FROM):
        return {"mode": "log-only", "to": to}
    r = _req(f"https://api.twilio.com/2010-04-01/Accounts/{TW_SID}/Messages.json",
             {"To": to, "From": TW_FROM, "Body": body}, form=True, auth=(TW_SID, TW_TOKEN))
    return {"id": r.get("sid")}


def twilio_signature_ok(url, params, signature):
    """Verifies an inbound Twilio webhook really came from Twilio."""
    if not TW_TOKEN:
        return MOCK
    s = url + "".join(k + params[k] for k in sorted(params))
    digest = base64.b64encode(hmac.new(TW_TOKEN.encode(), s.encode(), hashlib.sha1).digest()).decode()
    return hmac.compare_digest(digest, signature or "")


# ---------- Facebook / Instagram ----------
def post_facebook(client, text, media_url=None):
    page, token = client.get("meta_page_id"), client.get("meta_page_token")
    if MOCK:
        return {"mode": "log-only"}
    if not (page and token):
        raise NotConfigured("Add the Facebook Page ID and token in client settings")
    base = f"https://graph.facebook.com/{META_V}/{page}"
    if media_url and media_url.endswith(".png"):
        return _req(base + "/photos", {"url": public(media_url), "caption": text, "access_token": token}, form=True)
    return _req(base + "/feed", {"message": text, "access_token": token}, form=True)


def post_instagram(client, text, media_url=None):
    ig, token = client.get("ig_user_id"), client.get("meta_page_token")
    if MOCK:
        return {"mode": "log-only"}
    if not (ig and token):
        raise NotConfigured("Add the Instagram user ID in client settings")
    if not media_url:
        raise NotConfigured("Instagram posts need an image or video, so generate one first")
    base = f"https://graph.facebook.com/{META_V}/{ig}"
    params = {"caption": text, "access_token": token}
    if media_url.endswith(".mp4"):
        params.update(media_type="REELS", video_url=public(media_url))
    else:
        params["image_url"] = public(media_url)
    c = _req(base + "/media", params, form=True)
    return _req(base + "/media_publish", {"creation_id": c["id"], "access_token": token}, form=True)


def ad_insights(client, days=30):
    acct, token = client.get("meta_ad_account"), client.get("meta_page_token")
    if MOCK or not (acct and token):
        return None
    q = urllib.parse.urlencode({"access_token": token, "date_preset": f"last_{days}d", "level": "campaign",
                                "fields": "campaign_name,spend,impressions,clicks,ctr,cpc,actions"})
    return _req(f"https://graph.facebook.com/{META_V}/act_{acct.removeprefix('act_')}/insights?{q}").get("data", [])


# ---------- Google Business Profile ----------
def post_google(client, text, media_url=None):
    loc, refresh = client.get("gbp_location"), client.get("gbp_refresh_token")
    if MOCK:
        return {"mode": "log-only"}
    if not (loc and refresh and G_CLIENT):
        raise NotConfigured("Google posting needs API approval + client OAuth. Until then: Copy & paste into GBP")
    tok = _req("https://oauth2.googleapis.com/token", {"client_id": G_CLIENT, "client_secret": G_SECRET,
               "refresh_token": refresh, "grant_type": "refresh_token"}, form=True)["access_token"]
    body = {"languageCode": "en-US", "summary": text[:1500], "topicType": "STANDARD"}
    if client.get("phone"):
        body["callToAction"] = {"actionType": "CALL"}
    if media_url and media_url.endswith(".png"):
        body["media"] = [{"mediaFormat": "PHOTO", "sourceUrl": public(media_url)}]
    return _req(f"https://mybusiness.googleapis.com/v4/{loc}/localPosts", body,
                headers={"Authorization": f"Bearer {tok}"})


PUBLISHERS = {"google": post_google, "facebook": post_facebook, "instagram": post_instagram}

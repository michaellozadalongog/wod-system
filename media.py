"""Images and video for marketing. Ergo is text-only, so visuals come from:

  Google (default when GEMINI_API_KEY is set): Veo 3.1 video with native audio (the same model
         Google Flow uses), and Gemini image generation. Via the Gemini API.
  Amazon: Nova Canvas images, Nova Reel video. Via Bedrock (same AWS account as Ergo).

Google Flow itself has no API, so scripts also export a 'Flow prompt pack' to paste into Flow,
and finished clips can be uploaded back (see scripts.py).
Model IDs are settings because providers rename them often.
"""
import base64
import json
import os
import secrets
import urllib.request
from pathlib import Path

MEDIA_DIR = Path(os.getenv("MEDIA_DIR", "media"))
REGION = os.getenv("AWS_REGION", "us-east-1")
MOCK = os.getenv("ERGO_MOCK", "0") == "1"

GEMINI_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
VEO_MODEL = os.getenv("VEO_MODEL_ID", "veo-3.1-generate-preview")
GEMINI_IMAGE_MODEL = os.getenv("GEMINI_IMAGE_MODEL_ID", "gemini-2.5-flash-image")
NOVA_IMAGE = os.getenv("IMAGE_MODEL_ID", "amazon.nova-canvas-v1:0")
NOVA_VIDEO = os.getenv("VIDEO_MODEL_ID", "amazon.nova-reel-v1:1")
MEDIA_BUCKET = os.getenv("MEDIA_BUCKET", "")
DEFAULT = "google" if GEMINI_KEY else "amazon"
VIDEO_PROVIDER = os.getenv("VIDEO_PROVIDER", DEFAULT)
IMAGE_PROVIDER = os.getenv("IMAGE_PROVIDER", DEFAULT)

_MOCK_PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk2Pr/PwAFZgKoWMZ1qQAAAABJRU5ErkJggg==")


def providers():
    return {"image": IMAGE_PROVIDER, "video": VIDEO_PROVIDER, "google_ready": bool(GEMINI_KEY),
            "amazon_video_ready": bool(MEDIA_BUCKET), "veo_model": VEO_MODEL}


def _save(data: bytes, ext: str) -> str:
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_hex(8)}.{ext}"
    (MEDIA_DIR / name).write_bytes(data)
    return f"/media/{name}"


def save_upload(data: bytes, filename: str) -> str:
    ext = (filename.rsplit(".", 1)[-1] if "." in filename else "bin").lower()
    if ext not in ("mp4", "mov", "webm", "png", "jpg", "jpeg", "webp"):
        raise ValueError("Upload an mp4, mov, webm, png, jpg or webp")
    return _save(data, ext)


def _bedrock():
    import boto3
    return boto3.client("bedrock-runtime", region_name=REGION)


def _gemini(path, body=None, method=None):
    req = urllib.request.Request(f"{GEMINI_BASE}/{path}", data=json.dumps(body).encode() if body else None,
                                 headers={"x-goog-api-key": GEMINI_KEY, "Content-Type": "application/json"},
                                 method=method or ("POST" if body else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Gemini API {e.code}: {e.read().decode()[:300]}")


# ---------------- images ----------------
def image(prompt: str, size: str = "1024x1024", provider: str = "") -> str:
    """Returns a /media/... path to a generated image."""
    provider = provider or IMAGE_PROVIDER
    if MOCK:
        return _save(_MOCK_PNG, "png")
    w, h = (int(x) for x in size.split("x"))
    if provider == "google":
        aspect = "9:16" if h > w else "16:9" if w > h else "1:1"
        r = _gemini(f"models/{GEMINI_IMAGE_MODEL}:generateContent", {
            "contents": [{"parts": [{"text": f"{prompt}\nPhotorealistic, no text or logos in the image."}]}],
            "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": aspect}}})
        for part in r["candidates"][0]["content"]["parts"]:
            data = part.get("inlineData") or part.get("inline_data")
            if data:
                return _save(base64.b64decode(data["data"]), "png")
        raise RuntimeError("Gemini returned no image (it may have been blocked by safety filters)")
    body = {"taskType": "TEXT_IMAGE",
            "textToImageParams": {"text": prompt[:1000],
                                  "negativeText": "text, words, letters, logos, watermark, distorted faces, extra fingers"},
            "imageGenerationConfig": {"numberOfImages": 1, "width": w, "height": h, "cfgScale": 7.0}}
    resp = _bedrock().invoke_model(modelId=NOVA_IMAGE, body=json.dumps(body))
    return _save(base64.b64decode(json.loads(resp["body"].read())["images"][0]), "png")


# ---------------- video ----------------
def start_video(prompt: str, provider: str = "", aspect: str = "9:16") -> str:
    """Starts a clip (Veo: 8s with audio; Nova Reel: 6s silent). Returns a job id for video_status()."""
    provider = provider or VIDEO_PROVIDER
    if MOCK:
        return f"mock:{secrets.token_hex(4)}"
    if provider == "google":
        if not GEMINI_KEY:
            raise RuntimeError("Set GEMINI_API_KEY to use Veo")
        op = _gemini(f"models/{VEO_MODEL}:predictLongRunning", {
            "instances": [{"prompt": prompt[:2000]}],
            "parameters": {"aspectRatio": aspect if aspect in ("9:16", "16:9") else "9:16"}})
        return "veo:" + op["name"]
    if not MEDIA_BUCKET:
        raise RuntimeError("Set MEDIA_BUCKET (an S3 bucket) to generate Nova Reel videos")
    resp = _bedrock().start_async_invoke(
        modelId=NOVA_VIDEO,
        modelInput={"taskType": "TEXT_VIDEO", "textToVideoParams": {"text": prompt[:512]},
                    "videoGenerationConfig": {"durationSeconds": 6, "fps": 24, "dimension": "1280x720",
                                              "seed": secrets.randbelow(2_000_000_000)}},
        outputDataConfig={"s3OutputDataConfig": {"s3Uri": f"s3://{MEDIA_BUCKET}/videos/"}})
    return "nova:" + resp["invocationArn"]


def video_status(job: str):
    """Returns ('running', None) | ('done', '/media/x.mp4') | ('failed', reason)."""
    kind, _, ref = job.partition(":")
    if kind == "mock" or job.startswith("mock-"):
        return "done", _save(b"", "mp4")
    if kind == "veo":
        op = _gemini(ref)
        if not op.get("done"):
            return "running", None
        if op.get("error"):
            return "failed", op["error"].get("message", "Veo error")
        samples = op.get("response", {}).get("generateVideoResponse", {}).get("generatedSamples", [])
        if not samples:
            return "failed", "Veo returned no video (prompt may have been filtered)"
        req = urllib.request.Request(samples[0]["video"]["uri"], headers={"x-goog-api-key": GEMINI_KEY})
        with urllib.request.urlopen(req, timeout=300) as r:
            return "done", _save(r.read(), "mp4")
    import boto3
    arn = ref if kind == "nova" else job
    r = _bedrock().get_async_invoke(invocationArn=arn)
    if r["status"] == "InProgress":
        return "running", None
    if r["status"] != "Completed":
        return "failed", r.get("failureMessage", r["status"])
    uri = r["outputDataConfig"]["s3OutputDataConfig"]["s3Uri"].rstrip("/") + "/output.mp4"
    bucket, key = uri[5:].split("/", 1)
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_hex(8)}.mp4"
    boto3.client("s3", region_name=REGION).download_file(bucket, key, str(MEDIA_DIR / name))
    return "done", f"/media/{name}"

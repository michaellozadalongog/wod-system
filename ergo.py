"""AI brain for the whole system. One function, ask(), used everywhere.

Providers (set AI_PROVIDER in .env):
  bedrock     Amazon Ergo on AWS Bedrock (default). Needs AWS keys.
  nvidia      NVIDIA Nemotron 3 Ultra on build.nvidia.com. Needs NVIDIA_API_KEY (free trial tier).
  openrouter  Nemotron 3 Ultra (or any model) on OpenRouter. Needs OPENROUTER_API_KEY.
  opencode    Nemotron 3 Ultra Free on OpenCode Zen. Needs OPENCODE_API_KEY.
  custom      Any OpenAI-compatible server: AI_BASE_URL + AI_API_KEY + AI_MODEL.

AI_FALLBACK (optional) is tried if the main provider errors, e.g. AI_PROVIDER=bedrock AI_FALLBACK=nvidia.

Privacy: the *free* NVIDIA/OpenRouter/OpenCode endpoints log prompts and say not to send personal data.
Use them for testing and WOD's own marketing. For real client data (customer names, phones, messages),
use Bedrock or a paid endpoint (OpenRouter's paid Nemotron route, AI_MODEL without ":free").

Set ERGO_MOCK=1 to run without any AI (placeholder text) for local testing.
"""
import json
import os
import re
import urllib.error
import urllib.request

MODEL_ID = os.getenv("ERGO_MODEL_ID", "us.amazon.ergo-1.0")
REGION = os.getenv("AWS_REGION", "us-east-1")
MOCK = os.getenv("ERGO_MOCK", "0") == "1"
PROVIDER = os.getenv("AI_PROVIDER", "bedrock").lower()
FALLBACK = os.getenv("AI_FALLBACK", "").lower()

OPENAI_PRESETS = {
    "nvidia": ("https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY", "nvidia/nemotron-3-ultra-550b-a55b"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "nvidia/nemotron-3-ultra-550b-a55b:free"),
    "opencode": ("https://opencode.ai/zen/v1", "OPENCODE_API_KEY", "nemotron-3-ultra-free"),
    "custom": (os.getenv("AI_BASE_URL", ""), "AI_API_KEY", ""),
}
LABEL = {"bedrock": "Amazon Ergo", "nvidia": "NVIDIA Nemotron 3 Ultra", "openrouter": "Nemotron 3 Ultra (OpenRouter)",
         "opencode": "Nemotron 3 Ultra (OpenCode Zen)", "custom": "Custom model"}

_client = None


def _bedrock(system, messages, max_tokens, temperature):
    global _client
    if _client is None:
        import boto3
        _client = boto3.client("bedrock-runtime", region_name=REGION)
    resp = _client.converse(
        modelId=MODEL_ID,
        system=[{"text": system}],
        messages=[{"role": m["role"], "content": [{"text": m["content"]}]} for m in messages],
        inferenceConfig={"maxTokens": max_tokens, "temperature": temperature},
    )
    parts = resp["output"]["message"]["content"]
    return "".join(p.get("text", "") for p in parts).strip()


def _openai(provider, system, messages, max_tokens, temperature):
    base, key_env, default_model = OPENAI_PRESETS[provider]
    model = os.getenv("AI_MODEL") or default_model
    key = os.getenv(key_env, "")
    if not base or not key or not model:
        raise RuntimeError(f"{LABEL[provider]} isn't set up: add {key_env}" + (" and AI_BASE_URL/AI_MODEL" if provider == "custom" else ""))
    body = {"model": model, "temperature": temperature,
            # reasoning models think before answering; leave room so the answer isn't cut off
            "max_tokens": max(max_tokens * 4, 2048),
            "messages": [{"role": "system", "content": system}] + [{"role": m["role"], "content": m["content"]} for m in messages]}
    if provider == "nvidia":
        body["chat_template_kwargs"] = {"enable_thinking": False}
    if provider == "openrouter":
        body["reasoning"] = {"exclude": True}
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", json.dumps(body).encode(),
                                 {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                  "HTTP-Referer": "https://westoahudigital.com", "X-Title": "WOD System"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{LABEL[provider]} error {e.code}: {e.read()[:300].decode('utf-8', 'replace')}") from None
    text = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


def _call(provider, system, messages, max_tokens, temperature):
    if provider == "bedrock":
        return _bedrock(system, messages, max_tokens, temperature)
    if provider in OPENAI_PRESETS:
        return _openai(provider, system, messages, max_tokens, temperature)
    raise RuntimeError(f"Unknown AI_PROVIDER '{provider}'")


def ask(system: str, messages: list[dict], max_tokens: int = 800, temperature: float = 0.6) -> str:
    """messages: [{"role": "user"|"assistant", "content": "text"}]"""
    if MOCK:
        last = messages[-1]["content"] if messages else ""
        return f"[MOCK ERGO] Draft for: {last[:120]}"
    try:
        return _call(PROVIDER, system, messages, max_tokens, temperature)
    except Exception:
        if not FALLBACK or FALLBACK == PROVIDER:
            raise
        return _call(FALLBACK, system, messages, max_tokens, temperature)


def once(system: str, prompt: str, **kw) -> str:
    return ask(system, [{"role": "user", "content": prompt}], **kw)


def status():
    return {"provider": PROVIDER, "label": LABEL.get(PROVIDER, PROVIDER), "fallback": FALLBACK or None,
            "fallback_label": LABEL.get(FALLBACK) if FALLBACK else None, "mock": MOCK}

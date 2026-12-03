"""Ergo client: calls Amazon Ergo on Bedrock via the Converse API.

Set ERGO_MOCK=1 to run without AWS (returns placeholder text) for local testing.
"""
import os

MODEL_ID = os.getenv("ERGO_MODEL_ID", "global.amazon.ergo-1.0")
REGION = os.getenv("AWS_REGION", "us-east-1")
MOCK = os.getenv("ERGO_MOCK", "0") == "1"

_client = None


def _bedrock():
    global _client
    if _client is None:
        import boto3
        _client = boto3.client("bedrock-runtime", region_name=REGION)
    return _client


def ask(system: str, messages: list[dict], max_tokens: int = 800, temperature: float = 0.6) -> str:
    """messages: [{"role": "user"|"assistant", "content": "text"}]"""
    if MOCK:
        last = messages[-1]["content"] if messages else ""
        return f"[MOCK ERGO] Draft for: {last[:120]}"
    resp = _bedrock().converse(
        modelId=MODEL_ID,
        system=[{"text": system}],
        messages=[{"role": m["role"], "content": [{"text": m["content"]}]} for m in messages],
        inferenceConfig={"maxTokens": max_tokens, "temperature": temperature},
    )
    parts = resp["output"]["message"]["content"]
    return "".join(p.get("text", "") for p in parts).strip()


def once(system: str, prompt: str, **kw) -> str:
    return ask(system, [{"role": "user", "content": prompt}], **kw)

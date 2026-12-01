"""AI Chatbot — a fast, streaming chat app over free-tier LLM providers.

Providers (both OpenAI-compatible, keys in .env, never exposed to clients):
  - Groq      — the default engine (own free quota, fast).
  - UnoRouter — a free relay; its free models ride a SHARED pool, so a
                UnoRouter request that hits the pool's per-minute limit
                (or a consent gate) falls back once to the Groq default.

Backend: FastAPI. Frontend: a single static page (static/index.html).

Run:  uvicorn app:app --host 0.0.0.0 --port 8000
"""

import base64
import io
import json
import os
import urllib.parse

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

load_dotenv()

GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
UNOROUTER_API_KEY = os.environ.get("UNOROUTER_API_KEY", "")

PROVIDERS = {
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "key": GROQ_API_KEY,
        "name": "Groq",
    },
    "unorouter": {
        "base_url": "https://api.unorouter.com/v1",
        "key": UNOROUTER_API_KEY,
        "name": "UnoRouter",
    },
}

DEFAULT_MODEL = os.environ.get("GROQ_MODEL", "qwen/qwen3.8-27b")
DEFAULT_VALUE = f"groq:{DEFAULT_MODEL}"

# Chat models offered in the UI picker. Groq's list was verified live
# against the Groq API (2026-12-01). The UnoRouter ":free" models were
# each verified live the same day to answer WITHOUT a dashboard consent;
# consent-gated or flaky free models are deliberately not listed.
MODELS = [
    {"provider": "groq", "id": "qwen/qwen3.8-27b", "label": "Qwen 3.8 27B — balanced (default)"},
    {"provider": "groq", "id": "openai/gpt-oss-120b", "label": "GPT-OSS 120B — strongest reasoning"},
    {"provider": "groq", "id": "openai/gpt-oss-20b", "label": "GPT-OSS 20B — fast"},
    {"provider": "groq", "id": "allam-2-7b", "label": "ALLaM 2 7B — Arabic specialist"},
    {"provider": "unorouter", "id": "gemini-3.6-flash:free", "label": "Gemini 3.6 Flash — free relay, 1M ctx (claimed)"},
    {"provider": "unorouter", "id": "claude-haiku-5-5:free", "label": "Claude Haiku 5.5 — free relay"},
    {"provider": "unorouter", "id": "codestral-latest:free", "label": "Codestral — free relay, code"},
    {"provider": "unorouter", "id": "allam-2-7b:free", "label": "ALLaM 2 7B — free relay, Arabic"},
]
for _m in MODELS:
    _m["value"] = f"{_m['provider']}:{_m['id']}"
_BY_VALUE = {m["value"]: m for m in MODELS}

SYSTEM_PROMPT = (
    "You are a helpful, friendly assistant. Answer clearly and concisely, "
    "in the language the user writes in. Use Markdown when it helps readability."
)

MAX_HISTORY = 20  # keep the last N messages to bound token usage

MAX_FILE_BYTES = 8 * 1024 * 1024  # decoded attachment size cap
MAX_FILE_CHARS = 40_000  # extracted-text cap folded into the prompt


def extract_attachment(att: dict) -> str | None:
    """Turn an attachment {name, data_b64} into prompt text, or None.

    PDFs are parsed with pypdf; text-like files are decoded as UTF-8.
    Returns None for anything else (e.g. images — handled separately).
    """
    if not isinstance(att, dict):
        return None
    name = str(att.get("name") or "file")
    try:
        raw = base64.b64decode(att.get("data_b64") or "", validate=True)
    except Exception:
        return None
    if not raw or len(raw) > MAX_FILE_BYTES:
        return None
    text = ""
    if name.lower().endswith(".pdf") or raw[:5] == b"%PDF-":
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw))
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
        except Exception:
            return None
    elif name.lower().endswith((".txt", ".md", ".csv", ".log", ".json")):
        text = raw.decode("utf-8", errors="replace")
    else:
        return None
    text = text.strip()
    if not text:
        return None
    if len(text) > MAX_FILE_CHARS:
        text = text[:MAX_FILE_CHARS] + "\n[... file truncated ...]"
    return f"[Attached file: {name}]\n{text}\n[End of attached file]"


def fold_attachments(messages: list) -> list:
    """Prepend each message's extracted attachment text to its content."""
    out = []
    for m in messages:
        if isinstance(m, dict) and m.get("attachment"):
            extracted = extract_attachment(m["attachment"])
            if extracted:
                m = {**m, "content": extracted + "\n\n" + str(m.get("content") or "")}
        out.append(m)
    return out

app = FastAPI(title="AI Chatbot (Groq + UnoRouter)")


def make_client(timeout: float) -> httpx.AsyncClient:
    """Build an httpx client that honours a standard https_proxy env var.

    Some proxy passwords contain characters httpx's strict URL parser
    rejects, so the proxy URL is rebuilt with percent-encoded credentials.
    With no proxy env (e.g. on the VPS), this is a plain direct client.
    """
    kwargs: dict = {"timeout": timeout, "trust_env": False}
    raw = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
    if raw:
        p = urllib.parse.urlparse(raw)
        if p.hostname:
            auth = ""
            if p.username:
                auth = urllib.parse.quote(p.username, safe="")
                if p.password:
                    auth += ":" + urllib.parse.quote(p.password, safe="")
                auth += "@"
            kwargs["proxy"] = f"{p.scheme or 'http'}://{auth}{p.hostname}:{p.port}"
    ca_bundle = os.environ.get("SSL_CERT_FILE")
    if ca_bundle:
        kwargs["verify"] = ca_bundle
    return httpx.AsyncClient(**kwargs)


def resolve(value: str | None) -> dict:
    """Map a picker value ('provider:model-id') to a model entry."""
    if value and value in _BY_VALUE:
        return _BY_VALUE[value]
    if value and ":" not in value:  # tolerate a bare Groq model id
        for m in MODELS:
            if m["provider"] == "groq" and m["id"] == value:
                return m
    return _BY_VALUE[DEFAULT_VALUE]


def headers_for(provider: str) -> dict:
    return {
        "Authorization": f"Bearer {PROVIDERS[provider]['key']}",
        "Content-Type": "application/json",
    }


def error_code(body: str) -> str:
    try:
        return (json.loads(body).get("error") or {}).get("code") or ""
    except Exception:
        return ""


def friendly_error(provider: str, status: int, body: str) -> str:
    name = PROVIDERS[provider]["name"]
    code = error_code(body)
    if code == "consent_required":
        return (
            "This UnoRouter model needs a one-time consent in the UnoRouter "
            "dashboard before it can run — pick another model for now."
        )
    if status == 429 or code == "usage_limit_reached":
        if provider == "unorouter":
            return (
                "UnoRouter's shared free pool is at its per-minute limit — "
                "wait a minute, or switch to a Groq model."
            )
        return "Groq free-tier limit reached for this model — wait a moment or pick another model."
    if status in (401, 403):
        return f"{name} rejected the API key. Check the server .env configuration."
    if status == 404:
        return f"That model is not available on {name} right now — pick another model."
    return f"{name} error ({status}). Please try again."


def fallible(provider: str, status: int, body: str) -> bool:
    """True when a UnoRouter failure should fall back to the Groq default."""
    return provider == "unorouter" and (
        status in (403, 429) or error_code(body) in ("usage_limit_reached", "consent_required")
    )


@app.get("/")
async def index():
    return FileResponse("static/index.html")


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "default_model": DEFAULT_MODEL,
        "groq_configured": bool(GROQ_API_KEY),
        "unorouter_configured": bool(UNOROUTER_API_KEY),
    }


@app.get("/api/models")
async def models():
    return {"models": MODELS, "default": DEFAULT_VALUE}


@app.post("/api/chat")
async def chat(request: Request):
    payload = await request.json()
    messages = payload.get("messages") or []
    entry = resolve(payload.get("model"))
    stream = bool(payload.get("stream", True))
    thinking = bool(payload.get("thinking", False))

    provider = entry["provider"]
    if not PROVIDERS[provider]["key"]:
        return JSONResponse(
            {"error": f"{PROVIDERS[provider]['name']} is not configured on the server."},
            status_code=500,
        )

    # Fold any file attachments into their messages, then keep only
    # well-formed user/assistant turns, cap the history, add the system prompt.
    messages = fold_attachments(messages)
    clean = [
        {"role": m["role"], "content": str(m["content"])}
        for m in messages
        if isinstance(m, dict) and m.get("role") in ("user", "assistant") and m.get("content")
    ][-MAX_HISTORY:]
    if not clean:
        return JSONResponse({"error": "No message to send."}, status_code=400)

    def make_body(prov: str, model_id: str) -> dict:
        body = {
            "model": model_id,
            "messages": [{"role": "system", "content": SYSTEM_PROMPT}] + clean,
            "temperature": 0.7,
            "stream": stream,
        }
        if thinking and prov == "groq":
            # Ask Groq's reasoning models to expose their reasoning trace;
            # the UI renders it in a collapsible "Thinking" panel.
            if model_id.startswith("qwen/"):
                body["reasoning_format"] = "parsed"
            elif model_id.startswith("openai/gpt-oss"):
                body["reasoning_effort"] = "medium"
        return body

    if not stream:
        async with make_client(60) as client:
            r = await client.post(
                f"{PROVIDERS[provider]['base_url']}/chat/completions",
                headers=headers_for(provider),
                json=make_body(provider, entry["id"]),
            )
            served = provider
            last_provider = provider
            if r.status_code != 200 and fallible(provider, r.status_code, r.text):
                # One fallback attempt on the Groq default model.
                r = await client.post(
                    f"{PROVIDERS['groq']['base_url']}/chat/completions",
                    headers=headers_for("groq"),
                    json=make_body("groq", DEFAULT_MODEL),
                )
                served = "groq-fallback"
                last_provider = "groq"
        if r.status_code != 200:
            return JSONResponse(
                {"error": friendly_error(last_provider, r.status_code, r.text)},
                status_code=r.status_code,
            )
        return JSONResponse(r.json(), headers={"X-Served-By": served})

    async def stream_from(client: httpx.AsyncClient, prov: str, model_id: str):
        """Yield (ok, line) tuples; ok=False with an error payload comes first."""
        async with client.stream(
            "POST",
            f"{PROVIDERS[prov]['base_url']}/chat/completions",
            headers=headers_for(prov),
            json=make_body(prov, model_id),
        ) as r:
            if r.status_code != 200:
                raw = (await r.aread()).decode(errors="replace")
                yield False, (r.status_code, raw)
                return
            async for line in r.aiter_lines():
                if line:
                    yield True, line

    async def event_stream():
        try:
            async with make_client(120) as client:
                async for ok, item in stream_from(client, provider, entry["id"]):
                    if not ok:
                        status, raw = item
                        if fallible(provider, status, raw) and GROQ_API_KEY:
                            note = {
                                "fallback": True,
                                "note": "UnoRouter was busy or gated — this answer comes from Groq instead.",
                            }
                            yield f"data: {json.dumps(note)}\n\n"
                            async for ok2, item2 in stream_from(client, "groq", DEFAULT_MODEL):
                                if not ok2:
                                    status2, raw2 = item2
                                    err = {"error": friendly_error("groq", status2, raw2)}
                                    yield f"data: {json.dumps(err)}\n\n"
                                    yield "data: [DONE]\n\n"
                                    return
                                yield item2 + "\n\n"
                            yield "data: [DONE]\n\n"
                            return
                        err = {"error": friendly_error(provider, status, raw)}
                        yield f"data: {json.dumps(err)}\n\n"
                        yield "data: [DONE]\n\n"
                        return
                    yield item + "\n\n"
                yield "data: [DONE]\n\n"
        except httpx.HTTPError:
            err = {"error": "Could not reach the model provider. Check the server connection and try again."}
            yield f"data: {json.dumps(err)}\n\n"
            yield "data: [DONE]\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")

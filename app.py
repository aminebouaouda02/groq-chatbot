"""Groq Chatbot — a fast, streaming chat app powered by Groq's free-tier LLMs.

Backend: FastAPI. Frontend: a single static page (static/index.html).
The browser talks only to this server; the server calls Groq's
OpenAI-compatible API with the key from .env (never exposed to the client).

Run:  uvicorn app:app --host 0.0.0.0 --port 8000
"""

import json
import os
import urllib.parse

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

load_dotenv()

GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = os.environ.get("GROQ_MODEL", "qwen/qwen3.8-27b")

# Chat models offered in the UI picker — the chat-capable models Groq's
# free tier currently serves (verified live against the API, 2026-12-01).
MODELS = [
    {"id": "qwen/qwen3.8-27b", "label": "Qwen 3.8 27B — balanced (default)"},
    {"id": "openai/gpt-oss-120b", "label": "GPT-OSS 120B — strongest reasoning"},
    {"id": "openai/gpt-oss-20b", "label": "GPT-OSS 20B — fast"},
    {"id": "allam-2-7b", "label": "ALLaM 2 7B — Arabic specialist"},
]

SYSTEM_PROMPT = (
    "You are a helpful, friendly assistant. Answer clearly and concisely, "
    "in the language the user writes in. Use Markdown when it helps readability."
)

MAX_HISTORY = 20  # keep the last N messages to bound token usage

app = FastAPI(title="Groq Chatbot")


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


def groq_headers() -> dict:
    return {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }


def friendly_error(status: int, body: str) -> str:
    if status == 429:
        return "Groq free-tier limit reached for this model — wait a moment or pick another model."
    if status in (401, 403):
        return "Groq rejected the API key. Check GROQ_API_KEY in the server .env file."
    if status == 404:
        return "That model is not available on Groq right now — pick another model."
    return f"Groq error ({status}). Please try again."


@app.get("/")
async def index():
    return FileResponse("static/index.html")


@app.get("/health")
async def health():
    return {"status": "ok", "default_model": DEFAULT_MODEL, "key_configured": bool(GROQ_API_KEY)}


@app.get("/api/models")
async def models():
    return {"models": MODELS, "default": DEFAULT_MODEL}


@app.post("/api/chat")
async def chat(request: Request):
    if not GROQ_API_KEY:
        return JSONResponse({"error": "GROQ_API_KEY is not set on the server."}, status_code=500)

    payload = await request.json()
    messages = payload.get("messages") or []
    model = payload.get("model") or DEFAULT_MODEL
    stream = bool(payload.get("stream", True))

    # Keep only well-formed user/assistant turns, cap the history, add the system prompt.
    clean = [
        {"role": m["role"], "content": str(m["content"])}
        for m in messages
        if isinstance(m, dict) and m.get("role") in ("user", "assistant") and m.get("content")
    ][-MAX_HISTORY:]
    if not clean:
        return JSONResponse({"error": "No message to send."}, status_code=400)

    body = {
        "model": model,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}] + clean,
        "temperature": 0.7,
        "stream": stream,
    }

    if not stream:
        async with make_client(60) as client:
            r = await client.post(
                f"{GROQ_BASE_URL}/chat/completions", headers=groq_headers(), json=body
            )
        if r.status_code != 200:
            return JSONResponse(
                {"error": friendly_error(r.status_code, r.text)}, status_code=r.status_code
            )
        return JSONResponse(r.json())

    async def event_stream():
        try:
            async with make_client(120) as client:
                async with client.stream(
                    "POST",
                    f"{GROQ_BASE_URL}/chat/completions",
                    headers=groq_headers(),
                    json=body,
                ) as r:
                    if r.status_code != 200:
                        raw = (await r.aread()).decode(errors="replace")
                        err = {"error": friendly_error(r.status_code, raw)}
                        yield f"data: {json.dumps(err)}\n\n"
                        yield "data: [DONE]\n\n"
                        return
                    async for line in r.aiter_lines():
                        if line:
                            yield line + "\n\n"
        except httpx.HTTPError:
            err = {"error": "Could not reach Groq. Check the server connection and try again."}
            yield f"data: {json.dumps(err)}\n\n"
            yield "data: [DONE]\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")

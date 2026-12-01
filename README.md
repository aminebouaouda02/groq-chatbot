# Groq Chatbot

A fast, streaming chatbot over **free-tier LLMs from two providers**:
**Groq** (the default engine — own free quota, LPU-fast) and **UnoRouter**
(a free relay whose models ride a shared pool). FastAPI backend + a
single-page chat UI. The browser only talks to this server — API keys stay
server-side in `.env` and are never exposed to the client.

## Features

- **Streaming answers** (server-sent events) — replies appear token by
  token, almost instantly thanks to Groq's LPU inference
- **Model picker, two providers** (every model verified live on 2026-12-01):
  - Groq: `qwen/qwen3.8-27b` (default) · `openai/gpt-oss-120b` ·
    `openai/gpt-oss-20b` · `allam-2-7b` (Arabic)
  - UnoRouter free relay: `gemini-3.6-flash:free` · `claude-haiku-5-5:free` ·
    `codestral-latest:free` (code) · `allam-2-7b:free` (Arabic).
    Only free models that answer **without a dashboard consent** are
    listed — several others are consent-gated, and some are flaky or
    pool-limited, so they are deliberately excluded
- **Automatic fallback** — a UnoRouter pick that hits the shared pool's
  per-minute limit (or a consent gate) is retried once on the Groq
  default, with a note shown in the UI
- **Thinking mode** — a header toggle; when a model exposes a reasoning
  trace (dedicated reasoning fields, e.g. GPT-OSS on Groq, or `<think>`
  blocks), it streams into a collapsible "Thinking" panel, separate from
  the answer. Models that don't expose a trace simply answer normally
- **File attachments** — attach a PDF or text file (`.pdf`, `.txt`,
  `.md`, `.csv`, `.log`, `.json`; max 8 MB): the server extracts the text
  (pypdf) and folds it into the prompt, so **every** model can answer
  questions about the document, and follow-up questions keep the file in
  context. Extracted text is capped at 40,000 characters. Photos are not
  supported yet: Groq's current free catalog has no vision model, and
  UnoRouter's free lane does not pass images through (its dedicated VL
  models sit behind the dashboard consent gate)
- **Conversation memory** in the browser session (last 20 turns are sent
  as context; the backend itself is stateless)
- **Friendly error handling** — provider 429s and consent gates become
  plain-language messages instead of raw errors
- `/health` endpoint reporting status, default model and key presence

> ⚠️ Groq rotates its free catalog without notice (Llama 3.3 70B and
> Llama 3.1 8B disappeared from it in late 2026). If a model starts
> returning "not available", check `GET https://api.groq.com/openai/v1/models`
> with the key and update the `MODELS` list in `app.py`.

> ⚠️ This app shares one Groq key with the Legal RAG deployment, so both
> apps draw from the **same** free daily quotas (e.g. 1,000 requests/day
> and 200K tokens/day on Qwen 3.8 27B).

## Run locally

```bash
cd groq-chatbot
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env   # then put your real GROQ_API_KEY in .env
.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8000
# open http://127.0.0.1:8000
```

## Deploy on the Oracle VPS (amine-vps-01) — DEPLOYED 2026-12-01

**Live at http://130.110.246.177:8502** (systemd service `groq-chatbot`,
verified from outside: page 200, chat + streaming OK).

Ports used on the server: **8000** (test app), **8501** (Legal RAG),
**8502** (this chatbot). Opening 8502 took both firewall layers: a host
iptables ACCEPT rule (saved with `netfilter-persistent save`, which also
persisted the previously unsaved 8000/8501 rules) and an ingress rule in
the OCI security list ("Default Security List for amine-vps-01-vcn",
0.0.0.0/0 TCP 8502, mirroring the 8501 rule).

```bash
# on the server
git clone <this repo> ~/groq-chatbot   # or copy the folder up
cd ~/groq-chatbot
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
nano .env                              # GROQ_API_KEY=... (chmod 600 .env)
sudo cp groq-chatbot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now groq-chatbot
# then open port 8502 in the Oracle security list (same as 8000/8501 before)
# → http://130.110.246.177:8502
```

## Files

| File | Purpose |
|---|---|
| `app.py` | FastAPI backend: `/`, `/health`, `/api/models`, `/api/chat` (stream + non-stream) |
| `static/index.html` | Chat UI (no build step, no framework) |
| `requirements.txt` | fastapi, uvicorn, httpx, python-dotenv |
| `.env.example` | Template for the server-side secrets file |
| `groq-chatbot.service` | systemd unit for the VPS deployment |

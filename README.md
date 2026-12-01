# Groq Chatbot

A fast, streaming chatbot built on **Groq's free-tier LLMs**.
FastAPI backend + a single-page chat UI. The browser only talks to this
server — the Groq API key stays server-side in `.env` and is never exposed
to the client.

## Features

- **Streaming answers** (server-sent events relayed from Groq) — replies
  appear token by token, almost instantly thanks to Groq's LPU inference
- **Model picker** — the chat models Groq's free tier currently serves
  (verified live on 2026-12-01):
  - `qwen/qwen3.8-27b` — balanced (default)
  - `openai/gpt-oss-120b` — strongest reasoning
  - `openai/gpt-oss-20b` — fast
  - `allam-2-7b` — Arabic specialist
- **Conversation memory** in the browser session (last 20 turns are sent
  as context; the backend itself is stateless)
- **Friendly error handling** — a Groq 429 becomes "free-tier limit
  reached, wait or switch model" instead of a raw error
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

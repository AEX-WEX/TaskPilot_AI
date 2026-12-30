# TaskPilot AI

A free, local-first AI task manager with a LangGraph copilot, a job application tracker and grounded email drafting.

Write what's on your mind in plain language and TaskPilot turns it into prioritised, categorised tasks. The copilot can plan with you, but it asks before it carries out a plan. It uses local models through [Ollama](https://ollama.com) by default, and cloud models only if you enable them.

## Features

- **Natural-language capture:** one sentence can become several tasks with priorities, categories and due dates.
- **AI copilot:** ask about your tasks, or have it propose a plan that you approve or reject.
- **Task management:** subtasks, dependencies, recurring tasks, reminders, attachments, and calendar, today and upcoming views.
- **Job application tracker:** track stages and notes, parse job descriptions, and draft emails.
- **Email drafts:** nothing is sent without your confirmation. Gmail sending is optional.
- **Dashboard and analytics:** see what matters now and how your work is trending.
- **Works without a model:** if no AI provider is available, TaskPilot falls back to built-in rules.

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 16, React 19, TypeScript, Tailwind CSS 4, TanStack Query |
| Backend | FastAPI, SQLAlchemy (async), Alembic |
| AI | LangGraph, LangChain, Ollama |
| Data | PostgreSQL 16 with pgvector, Valkey (Redis-compatible) |
| Background work | Celery worker and a separate reminder scheduler |

## Getting started

You need [Docker](https://www.docker.com/products/docker-desktop/) for either option. Local development also needs Python 3.12 and Node.js 22 or later.

### 1. Clone and configure

```bash
git clone https://github.com/AEX-WEX/TaskPilot_AI.git
cd TaskPilot_AI
cp .env.example backend/.env
```

In `backend/.env`, replace the placeholder values of these two keys:

| Key | How to generate it |
|---|---|
| `APP_SECRET_KEY` | `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `ENCRYPTION_KEY` | `python -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"` |

### 2. Run it

Choose one option.

#### Option A: everything in Docker

```bash
docker compose up -d --build
```

#### Option B: local development

Start the database and Valkey:

```bash
docker compose up -d db redis
```

Start the backend:

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --port 8000 --reload
```

Create `frontend/.env.local` so the frontend can find the backend:

```ini
BACKEND_URL=http://127.0.0.1:8000
NEXT_PUBLIC_APP_URL=http://localhost:3000
```

Then start the frontend in a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Reminders and background jobs run as separate processes. Start each one from `backend` in its own terminal, with the virtual environment activated:

```bash
# Reminders
python -m app.workers.scheduler

# Background jobs, such as embeddings (--pool=solo is needed on Windows)
celery -A app.workers.celery_app:celery_app worker --loglevel=info --pool=solo
```

### 3. Open the app

- App: http://localhost:3000
- API docs: http://localhost:8000/api/docs

Create an account on the sign-in page to begin.

## AI models

Install Ollama and download the suggested model (about 2.5 GB):

```bash
ollama pull qwen3:4b
```

If the model fails to load with an out-of-memory error, lower the context length in Ollama's settings (for example, to 4K) and close other memory-heavy apps.

You can also add a cloud provider in **Settings**: OpenAI, Google Gemini, Anthropic, Groq, OpenRouter, NVIDIA, or any OpenAI-compatible server. When you use a cloud provider, the content of your requests is sent to it. API keys are encrypted before they are stored.

## Optional: Gmail

To send approved drafts through Gmail, create a Google Cloud OAuth client and set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in `backend/.env`. Without it, you can copy drafts into any mail client.

## Tests

Backend tests use a temporary SQLite database, so they don't need Docker or Ollama:

```bash
cd backend
python -m pytest
```

Frontend tests and type check:

```bash
cd frontend
npm test
npm run typecheck
```

## Project structure

```text
backend/
  app/
    agents/          Prompts, schemas and rule-based fallbacks
    api/             REST routes
    graphs/          LangGraph workflow and checkpointing
    integrations/    Gmail
    llm_providers/   Model providers and routing
    services/        Business logic
    workers/         Celery tasks and reminder scheduler
  migrations/        Database migrations
  tests/
frontend/
  src/
    app/             Pages
    components/      UI components
    lib/             API client, hooks and utilities
scripts/
  live_smoke.py      End-to-end check against a running backend
docker-compose.yml
```

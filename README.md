# Param

Param is an AI chatbot that helps people in India find government and private jobs. It signs users
in, learns their preferences, searches job sources, and replies with ranked jobs, deadlines, sources
and official apply links. One LangChain agent serves both a website and WhatsApp.

Param never submits an application. It links to the official page and tracks a draft.

- [Quick start](#quick-start)
- [Configuration](#configuration)
- [How it works](#how-it-works)
- [Project structure](#project-structure)
- [Testing](#testing)
- [Deployment](#deployment)
- [Scope and limitations](#scope-and-limitations)

## Quick start

You need [uv](https://docs.astral.sh/uv/) and an API key for Anthropic, OpenAI or Google. uv installs
Python for you. No database, Redis or Docker is needed for local use.

1. Go to the project and install dependencies.

   ```bash
   cd ~/Documents/genAI/param
   ```
   ```bash
   uv sync
   ```

2. Create your settings file, then open `.env` and fill in **one** LLM key (see
   [LLM](#1-llm-required)).

   ```bash
   cp .env.example .env
   ```

3. Create the database and load sample jobs.

   ```bash
   uv run alembic upgrade head
   ```
   ```bash
   uv run python -m app.cli seed
   ```

4. Start the server.

   ```bash
   uv run uvicorn app.main:app --reload
   ```

5. Open <http://localhost:8000> and create an account. Without SMTP configured, the 6-digit code is
   printed in the server's terminal under `--- DEV EMAIL`. API docs are at
   <http://localhost:8000/docs>.

Sample jobs are fictional and labelled `[Sample]`. The importer refuses them in production.

## Configuration

All settings are environment variables, read from `.env`. [.env.example](.env.example) lists every
one. Never commit `.env`. Restart the server after changing it.

### 1. LLM (required)

Set `LLM_MODEL` as `provider:model` and that provider's key. Use a model that supports tool calling.

| Provider | `LLM_MODEL` | Key variable | Get a key |
| --- | --- | --- | --- |
| Anthropic | `anthropic:claude-sonnet-5-5` (default) | `ANTHROPIC_API_KEY` | <https://console.anthropic.com> |
| OpenAI | `openai:<model>` | `OPENAI_API_KEY` | <https://platform.openai.com> |
| Google | `google_genai:<model>` | `GOOGLE_API_KEY` | <https://aistudio.google.com> |

Chat uses paid API calls. Set a spending limit with your provider. Param also caps each user
(`CHAT_LIMIT_PER_MINUTE`, `CHAT_LIMIT_PER_DAY`) and each reply (`AGENT_MAX_MODEL_CALLS`).

### 2. JWT secret (required in production)

Generate a value and put it in `JWT_SECRET`. Changing it signs everyone out.

```bash
uv run python -c "import secrets; print(secrets.token_urlsafe(48))"
```

### 3. PostgreSQL and Redis (required in production)

Local development uses SQLite, in-memory rate limits and in-process background tasks. To use the
full stack, either use Docker ([Deployment](#deployment)) or install both and set:

```dotenv
DATABASE_URL=postgresql+psycopg://param:PASSWORD@localhost:5432/param
REDIS_URL=redis://localhost:6379/0
```

Run `uv run alembic upgrade head`, then start a worker and scheduler next to the server, each in its
own terminal. (`--pool=solo` avoids fork problems on macOS; omit it on Linux.)

```bash
uv run celery -A app.worker.celery_app worker --pool=solo
```
```bash
uv run celery -A app.worker.celery_app beat
```

Once `REDIS_URL` is set, the worker must be running or WhatsApp messages will wait in the queue.

### 4. Job sources

**Private jobs (Adzuna's official API):** register at <https://developer.adzuna.com>, create an app,
and set `ADZUNA_APP_ID` and `ADZUNA_APP_KEY`. Check its terms and quota for your use.

**Government jobs:** National Career Service and API Setu need an approved registration and have no
open job-search API to call by default, so Param starts with a curated list. Copy real vacancies from
official notifications into a JSON file shaped like [data/sample_jobs.json](data/sample_jobs.json),
with `"is_sample": false` and the notification's URL in `apply_url`, then import it. Re-importing the
same `external_id` updates it.

```bash
uv run python -m app.cli import-jobs my_jobs.json --source curated
```

**Adding an API:** implement `fetch()` from [app/connectors/base.py](app/connectors/base.py), as
[adzuna.py](app/connectors/adzuna.py) does, and add it to
[registry.py](app/connectors/registry.py). Nothing else changes.

### 5. Email (required in production)

Set the `SMTP_*` variables from any provider supporting STARTTLS on port 587. `SMTP_FROM` must be an
address that provider lets you send from. Set `WEB_LOGIN_OTP_REQUIRED=true` to also require an
emailed code at every web login.

### 6. WhatsApp (optional)

1. Create a developer account and a **Business** app at <https://developers.facebook.com>.
2. Add the **WhatsApp** product and connect a WhatsApp Business Account.
3. From **WhatsApp > API Setup**, copy the **Phone number ID** into `WHATSAPP_PHONE_NUMBER_ID`. On a
   test number, add your own phone as an allowed recipient.
4. Create a permanent token: Business Settings > System users > generate a token with
   `whatsapp_business_messaging`. Put it in `WHATSAPP_ACCESS_TOKEN`. (The API Setup token is
   temporary.)
5. Copy **App settings > Basic > App secret** into `WHATSAPP_APP_SECRET`.
6. Invent a random string for `WHATSAPP_VERIFY_TOKEN`.
7. Set `WHATSAPP_GRAPH_VERSION` to the version shown in your dashboard.
8. Meta needs a public HTTPS address. Deploy, or tunnel your local server:

   ```bash
   cloudflared tunnel --url http://localhost:8000
   ```
9. In **WhatsApp > Configuration**, set the callback URL to
   `https://YOUR-DOMAIN/whatsapp/webhook`, enter your verify token, click **Verify and save**, and
   subscribe to the **messages** field.
10. In WhatsApp Manager, create two templates in the language of `WHATSAPP_TEMPLATE_LANGUAGE` and wait
    for approval:

    | Name | Category | Body |
    | --- | --- | --- |
    | `param_job_alert` | Utility or Marketing (Meta decides) | `Hi {{1}}, Param found {{2}} new jobs for you. Reply to see them.` |
    | `param_otp` | Authentication, copy-code button | Meta's fixed text |

11. Send "hi" to the number. Param should ask for consent.

### 7. Monitoring (optional)

- **LangSmith:** create a key at <https://smith.langchain.com>, set `LANGSMITH_TRACING=true` and
  `LANGSMITH_API_KEY`. Inputs and outputs are hidden by default because they contain user
  conversations. Show them only when using test data.
- **Sentry:** set `SENTRY_DSN`. Request bodies, variables and AI content are not sent.

## How it works

### The big picture

```mermaid
flowchart TD
    Web[Website] -->|"POST /api/chat/stream + JWT"| API[FastAPI]
    WA[WhatsApp] --> Meta[Meta Cloud API]
    Meta -->|signed webhook| API
    API -->|verify and enqueue| Queue[Redis + Celery]
    Queue --> Onboard{Number registered?}
    Onboard -->|no| Steps[Onboarding steps, no LLM]
    Onboard -->|yes| Chat
    API --> Chat[chat_service]
    Chat --> Gate{Answering a pending action?}
    Gate -->|yes or no| Run[Run or cancel in code]
    Gate -->|anything else| Agent[LangChain agent]
    Agent <--> Tools[10 validated tools]
    Tools --> Services[Services]
    Run --> Services
    Services --> DB[(PostgreSQL)]
    Services --> Adzuna[Adzuna API]
```

Both channels call [chat_service.py](app/services/chat_service.py). Only delivery differs.

### What happens to one message

1. The channel establishes *who* is talking: a JWT on the web, or a Meta-signed phone number.
2. Per-user rate limits are checked.
3. If Param was waiting for a yes/no, the answer is handled in code and the LLM is not called.
4. Otherwise the last 20 messages are loaded from the database and sent to the agent.
5. The agent loops: the model picks a tool, the tool returns JSON, the model decides what is next. It
   stops when it answers, or after 8 model calls.
6. The reply is saved and delivered: streamed on the web, sent through the Cloud API on WhatsApp.

### LangChain, piece by piece

| Concept | Where | What it does here |
| --- | --- | --- |
| `init_chat_model` | [param_agent.py](app/agent/param_agent.py) | Makes the LLM provider a setting |
| `create_agent` | [param_agent.py](app/agent/param_agent.py) | Builds the model/tool loop, which runs as a LangGraph graph |
| `@tool` | [app/tools/](app/tools) | Type hints become the JSON schema that validates the model's arguments |
| `ToolRuntime` + `context_schema` | [context.py](app/agent/context.py) | Passes the user's identity to tools, hidden from the model |
| `@dynamic_prompt` | [middleware.py](app/agent/middleware.py) | Adds today's date, name and channel to the system prompt |
| `@wrap_tool_call` | [middleware.py](app/agent/middleware.py) | Logs tools without values and turns failures into tool messages |
| `ModelCallLimitMiddleware` | [param_agent.py](app/agent/param_agent.py) | Stops runaway loops |
| `astream` | [chat_service.py](app/services/chat_service.py) | Streams tokens to the browser |
| Memory | [memory.py](app/agent/memory.py) | History in the app database, shared by channels and erased with the account |

| Tool | Effect |
| --- | --- |
| `get_user_profile`, `search_jobs`, `get_job_details`, `list_saved_jobs`, `list_official_portals`, `check_application_eligibility` | Read |
| `save_job` | Bookmarks immediately |
| `update_user_preferences`, `start_job_application`, `send_notification` | **Proposes only**; runs after you confirm |

### The confirmation gate

Job descriptions are third-party text and could try to manipulate the model, so a prompt that says
"ask first" is not enough. Tools that change something only store a pending action.
[action_service.py](app/services/action_service.py) executes it, in ordinary code, only if the
user's **next message on the same channel** is an explicit yes. The summary shown is also generated
by code. Anything else cancels it.

### Job search

`search_jobs` refreshes matching results from connectors (at most once an hour per query), stores
them, filters in SQL (sector, location, salary, experience, deadline), then ranks by keyword, skill,
role and location. If a source fails, stored results are still returned and Param says they may be
incomplete. Salaries that Adzuna only estimates are dropped.

### Authentication

| Channel | Flow |
| --- | --- |
| Web | Email + password, then an emailed code. 15-minute access token in memory; 30-day rotating refresh token in an HttpOnly cookie |
| WhatsApp | Consent, name, email, then an emailed code. An existing account with that email is linked |
| Web, linking WhatsApp | Code sent to the phone by WhatsApp template (Profile page) |

Passwords use Argon2. OTPs are stored as keyed hashes, expire in 10 minutes, allow 5 attempts and
work once. Reusing an old refresh token signs out every session. Accounts created on WhatsApp can set
a web password with **Forgot password**.

Users can erase their account from the Profile page, or by sending `DELETE ACCOUNT` on WhatsApp.
`STOP` turns alerts off.

### Alerts

Celery beat runs daily (08:00 IST) and weekly (Monday 08:30 IST). Each job is sent to a user once.
Inside Meta's 24-hour window alerts are normal messages; outside it, the approved template; if that
fails or no phone is linked, email. To run one now:

```bash
uv run python -m app.cli send-alerts daily
```

## Project structure

```text
app/
  main.py            FastAPI app, security headers, health checks
  config.py          Validated settings; refuses unsafe production config
  database.py        Async engine and sessions
  models/            Database tables
  schemas/           Request, response and tool validation
  api/               HTTP routes: auth, chat, jobs
  whatsapp/          Webhook, signature check, onboarding, sender
  agent/             LangChain agent, prompt, middleware, memory
  tools/             What the LLM may call
  services/          Business logic (no HTTP, no LLM)
  connectors/        Job APIs
  worker/            Celery tasks and schedule
  cli.py             Seed, import, alerts
frontend/            Website: plain HTML, CSS and JS, no build step
migrations/          Alembic migrations
tests/
```

Dependencies point one way: channels → chat service → agent → tools → services → database.

After changing a model, create and review a migration:

```bash
uv run alembic revision --autogenerate -m "describe the change"
```

After changing dependencies, refresh the file Docker installs from:

```bash
uv export --no-dev --format requirements-txt -o requirements.txt
```

## Testing

Tests use a scripted model and mocked APIs, so they need no keys and cost nothing.

```bash
uv run pytest
```
```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy app
```

Set `TEST_DATABASE_URL` to run against PostgreSQL. **It drops all tables**, so use an empty database.
CI runs both databases.

## Deployment

**Docker, whole stack locally:** install Docker Desktop, set `POSTGRES_PASSWORD` in `.env` to letters
and digits only (it is placed in a URL), then:

```bash
docker compose up --build
```

**Railway, Render or Fly.io:**

1. Create managed PostgreSQL and Redis.
2. Deploy the Dockerfile three times with the same environment: the API (default command), the worker
   and beat (commands in [docker-compose.yml](docker-compose.yml)). Run exactly one beat.
3. Set `APP_ENV=production`, `JWT_SECRET`, `DATABASE_URL` (must start `postgresql+psycopg://`),
   `REDIS_URL`, the LLM key and `SMTP_*`. The app refuses to start if these are unsafe or missing
   (the LLM key is checked when the first message arrives).
4. Run `alembic upgrade head` as the release command.
5. Set `FORWARDED_ALLOW_IPS` to your platform's proxy address so per-IP limits see real clients.
6. Use `/health` for liveness and `/ready` for readiness. Enable database backups.

## Scope and limitations

Implemented: milestones 1-5 of the project document, plus the safe parts of 6 (eligibility checks,
application drafts, consent records, official-link redirection).

Not implemented: resume upload and storage (needs encrypted document storage), an admin panel (use
the CLI), WhatsApp voice and images, and automatic submission (deliberately).

- Government coverage is only as good as the curated list you import.
- Search is keyword-based and ranks the newest 300 matches. Move to PostgreSQL full-text search or
  embeddings when the catalogue outgrows that.
- Eligibility is indicative and never judges degree equivalence, age or category.
- WhatsApp messages are processed at most once. After a worker crash, the user must resend.
- User messages are sent to your LLM provider. Review its data terms and India's DPDP Act before
  launch; this project is not legal compliance on its own.

Differences from the project document: PyJWT and Argon2 replace `python-jose` and `passlib`, which
are poorly maintained; `uv.lock` pins versions and `requirements.txt` is generated from it; a single
`search_jobs` tool takes a `sector` instead of separate private/government search tools, and
connectors hold the source-specific code.

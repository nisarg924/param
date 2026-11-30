import json
import os
import tempfile
from pathlib import Path

# Must run before any app import: settings and the engine are created at import time.
_db = Path(tempfile.mkdtemp()) / "test.db"
os.environ.update(
    APP_ENV="test",
    DATABASE_URL=os.getenv("TEST_DATABASE_URL", f"sqlite+aiosqlite:///{_db}"),
    JWT_SECRET="test-secret-that-is-long-enough-for-hs256",
    WHATSAPP_ACCESS_TOKEN="test-token",
    WHATSAPP_PHONE_NUMBER_ID="1000",
    WHATSAPP_VERIFY_TOKEN="verify-me",
    WHATSAPP_APP_SECRET="app-secret",
    REDIS_URL="",
    SMTP_HOST="",
    ADZUNA_APP_ID="",
    ADZUNA_APP_KEY="",
    LANGSMITH_TRACING="false",
)

import httpx
import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult

import app.models  # noqa: F401
from app import rate_limit
from app.agent.param_agent import build_agent
from app.api import auth as auth_api
from app.database import Base, engine, session_factory
from app.main import app as fastapi_app
from app.schemas.job import JobIn
from app.services import auth_service, chat_service, job_service, notification_service
from app.whatsapp import onboarding, sender


class ScriptedModel(BaseChatModel):
    """Returns queued responses and records the prompts it was given."""

    responses: list[AIMessage] = []
    calls: list[list] = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.calls.append(messages)
        return ChatResult(generations=[ChatGeneration(message=self.responses.pop(0))])

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        message = self._generate(messages).generations[0].message
        for index, call in enumerate(message.tool_calls):
            chunk = {
                "name": call["name"],
                "args": json.dumps(call["args"]),
                "id": call["id"],
                "index": index,
            }
            yield ChatGenerationChunk(message=AIMessageChunk("", tool_call_chunks=[chunk]))
        for word in message.text.split(" "):
            yield ChatGenerationChunk(message=AIMessageChunk(word + " "))


def tool_call(name: str, **args) -> AIMessage:
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": f"call-{name}"}])


@pytest.fixture(autouse=True)
async def database():
    rate_limit._limiter.cache_clear()
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    yield
    await engine.dispose()


@pytest.fixture
async def session():
    async with session_factory() as session:
        yield session


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
def outbox(monkeypatch):
    sent: list[tuple[str, str]] = []

    async def fake_send(to, subject, body):
        sent.append((to, body))

    for module in (auth_api, onboarding, notification_service):
        monkeypatch.setattr(module, "send_email", fake_send)
    return sent


@pytest.fixture
def whatsapp_outbox(monkeypatch):
    sent: list[tuple[str, str]] = []

    async def fake_text(phone, text):
        sent.append((phone, text))

    async def fake_buttons(phone, text, buttons):
        sent.append((phone, f"BUTTONS:{','.join(buttons)}"))

    monkeypatch.setattr(sender, "send_text", fake_text)
    monkeypatch.setattr(sender, "send_buttons", fake_buttons)
    return sent


@pytest.fixture
def script(monkeypatch):
    """Use: model = script(AIMessage(...), ...)"""

    def install(*responses: AIMessage) -> ScriptedModel:
        model = ScriptedModel(responses=list(responses), calls=[])
        agent = build_agent(model)
        monkeypatch.setattr(chat_service, "get_agent", lambda: agent)
        return model

    return install


@pytest.fixture
async def user(session):
    user = await auth_service.create_user(
        session,
        name="Asha",
        email="asha@example.com",
        channel="web",
        password_hash=await auth_service.hash_password("correct-horse-1"),
        email_verified=True,
    )
    await session.commit()
    return user


@pytest.fixture
def headers(user):
    return {"Authorization": f"Bearer {auth_service.create_access_token(user.id)}"}


def make_job(external_id: str = "1", **overrides) -> JobIn:
    values = {
        "external_id": external_id,
        "title": "Data Analyst",
        "organization": "Acme",
        "sector": "private",
        "location": "Pune",
        "skills": ["SQL"],
        "apply_url": "https://example.com/apply",
        "attribution": "Test",
    }
    return JobIn(**(values | overrides))


@pytest.fixture
async def job(session):
    await job_service.upsert_jobs(session, "test", [make_job()])
    return (await job_service.search(session, job_service.JobQuery()))[0]

import json

from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from sqlalchemy import select

from app.models import Application, Preference
from app.services import chat_service
from app.tools import ALL_TOOLS
from tests.conftest import tool_call


async def preference(session):
    return await session.scalar(select(Preference).execution_options(populate_existing=True))


def test_llm_never_controls_identity():
    for tool in ALL_TOOLS:
        properties = tool.tool_call_schema.model_json_schema().get("properties", {})
        assert not {"user_id", "runtime", "channel"} & set(properties), tool.name


async def test_agent_searches_and_gets_structured_results(user, job, script):
    model = script(tool_call("search_jobs", query="analyst"), AIMessage("Found one."))
    reply = await chat_service.get_reply(user.id, "web", "find analyst jobs")
    assert reply.reply == "Found one."
    result = next(m for m in model.calls[1] if isinstance(m, ToolMessage))
    assert json.loads(result.content)["jobs"][0]["apply_url"] == "https://example.com/apply"
    system = next(m for m in model.calls[0] if isinstance(m, SystemMessage))
    assert "Asha" in system.text and user.email not in str(model.calls)


async def test_memory_is_shared_across_channels(user, script):
    model = script(AIMessage("Noted."), AIMessage("Pune."))
    await chat_service.get_reply(user.id, "web", "I like Pune")
    await chat_service.get_reply(user.id, "whatsapp", "Which city?")
    assert "I like Pune" in [m.text for m in model.calls[1]]


async def test_preferences_change_only_after_yes(session, user, script):
    script(tool_call("update_user_preferences", changes={"location": "Pune"}), AIMessage("Okay."))
    reply = await chat_service.get_reply(user.id, "web", "I want Pune")
    assert reply.needs_confirmation and "location: Pune" in reply.reply
    assert (await preference(session)).location is None
    done = await chat_service.get_reply(user.id, "web", "Yes!")
    assert "updated" in done.reply
    assert (await preference(session)).location == "Pune"


async def test_no_or_changing_topic_cancels(session, user, script):
    propose = tool_call("update_user_preferences", changes={"location": "Pune"})
    script(propose, AIMessage("Ok"), AIMessage("Hi"), AIMessage("Yes to what?"))
    await chat_service.get_reply(user.id, "web", "I want Pune")
    await chat_service.get_reply(user.id, "web", "actually hello")
    await chat_service.get_reply(user.id, "web", "yes")
    assert (await preference(session)).location is None


async def test_confirmation_does_not_cross_channels(session, user, script):
    propose = tool_call("update_user_preferences", changes={"location": "Pune"})
    script(propose, AIMessage("Ok"), AIMessage("What?"))
    await chat_service.get_reply(user.id, "web", "I want Pune")
    await chat_service.get_reply(user.id, "whatsapp", "yes")
    assert (await preference(session)).location is None


async def test_application_is_draft_only_and_needs_yes(session, user, job, script):
    script(tool_call("start_job_application", job_id=str(job.id)), AIMessage("Sure."))
    await chat_service.get_reply(user.id, "web", "apply to it")
    assert await session.scalar(select(Application)) is None
    reply = await chat_service.get_reply(user.id, "web", "confirm")
    assert "Nothing has been submitted" in reply.reply and job.apply_url in reply.reply
    assert (await session.scalar(select(Application))).status == "draft"


async def test_tool_errors_stay_in_the_conversation(user, script):
    missing = "00000000-0000-0000-0000-000000000000"
    model = script(tool_call("get_job_details", job_id=missing), AIMessage("Not found."))
    await chat_service.get_reply(user.id, "web", "details")
    assert "Job not found" in str(model.calls[1][-1].content)


async def test_invalid_tool_arguments_are_rejected(session, user, script):
    script(
        tool_call("update_user_preferences", changes={"email_verified": True}), AIMessage("Sorry.")
    )
    reply = await chat_service.get_reply(user.id, "web", "hack")
    assert not reply.needs_confirmation


async def test_runaway_tool_loop_is_stopped(user, job, script):
    model = script(*[tool_call("get_user_profile") for _ in range(30)])
    await chat_service.get_reply(user.id, "web", "loop")
    assert len(model.calls) == 8


async def test_chat_api_and_stream(client, user, headers, script):
    script(AIMessage("Hello there"), AIMessage("Streaming now"))
    body = {"message": "hi"}
    reply = await client.post("/api/chat", json=body, headers=headers)
    assert reply.json() == {"reply": "Hello there", "needs_confirmation": False}
    stream = await client.post("/api/chat/stream", json=body, headers=headers)
    assert "event: token" in stream.text and "event: done" in stream.text
    history = (await client.get("/api/chat/history", headers=headers)).json()
    assert [m["role"] for m in history] == ["user", "assistant", "user", "assistant"]


async def test_llm_failure_is_a_clean_503(client, headers, script):
    script()  # no responses queued: the model raises
    reply = await client.post("/api/chat", json={"message": "hi"}, headers=headers)
    assert reply.status_code == 503 and "unavailable" in reply.json()["detail"]


async def test_chat_rate_limit(client, headers, script):
    script(*[AIMessage("ok")] * 20)
    codes = [
        (await client.post("/api/chat", json={"message": "hi"}, headers=headers)).status_code
        for _ in range(16)
    ]
    assert codes[14] == 200 and codes[15] == 429

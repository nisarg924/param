"""The one entry point for conversation; web and WhatsApp differ only in delivery."""

import logging
import uuid
from collections.abc import AsyncIterator
from typing import Any

from langchain_core.messages import AIMessage, AIMessageChunk

from app import rate_limit
from app.agent import memory
from app.agent.context import AgentContext
from app.agent.param_agent import get_agent
from app.config import get_settings
from app.database import session_factory
from app.errors import AppError, RateLimitError
from app.schemas.chat import ChatReply
from app.services import action_service, preference_service

logger = logging.getLogger(__name__)
UNAVAILABLE = "Param's AI service is unavailable right now. Please try again shortly."
EMPTY_REPLY = "Sorry, I could not work that out. Could you rephrase?"


async def _enforce_limits(user_id: uuid.UUID) -> None:
    settings = get_settings()
    key = str(user_id)
    if not await rate_limit.try_acquire(f"{settings.chat_limit_per_minute}/minute", "chat", key):
        raise RateLimitError("You're sending messages too quickly. Please wait a minute.")
    if not await rate_limit.try_acquire(f"{settings.chat_limit_per_day}/day", "chat-day", key):
        raise RateLimitError("You've reached today's message limit. Please come back tomorrow.")


async def _run_agent(context: AgentContext, history: list[Any]) -> AsyncIterator[str | AIMessage]:
    """Yield text tokens, then the final AIMessage."""
    final: AIMessage | None = None
    try:
        stream = get_agent().astream(
            {"messages": history}, context=context, stream_mode=["messages", "values"]
        )
        async for mode, data in stream:
            if mode == "values":
                last = data["messages"][-1]
                final = last if isinstance(last, AIMessage) else final
            else:
                chunk, _metadata = data
                if isinstance(chunk, AIMessageChunk) and chunk.text:
                    yield str(chunk.text)
    except Exception as exc:
        logger.error("Agent run failed: %s", type(exc).__name__, exc_info=True)
        raise AppError(UNAVAILABLE, 503) from exc
    if final is not None:
        yield final


async def stream_reply(
    user_id: uuid.UUID, channel: str, text: str
) -> AsyncIterator[str | ChatReply]:
    """Yield tokens as they arrive, then one ChatReply with the authoritative text."""
    await _enforce_limits(user_id)
    async with session_factory() as session:
        user = await preference_service.get_user(session, user_id)
        context = AgentContext(user_id=user_id, name=user.name, channel=channel)
        action = await action_service.take(session, user_id, channel)
        decision = action_service.parse_decision(text) if action else None
        await memory.append(session, user_id, channel, "user", text)

        if action and decision is not None:
            try:
                reply = (
                    await action_service.execute(session, action)
                    if decision
                    else "Okay, cancelled. Nothing was changed."
                )
            except AppError as exc:
                reply = f"I couldn't do that: {exc.message}"
            if not (decision and action.kind == "delete_account"):
                await memory.append(session, user_id, channel, "assistant", reply)
            yield ChatReply(reply=reply)
            return
        history = await memory.as_langchain(session, user_id, get_settings().chat_history_messages)

    # No session is held open during the (slow) LLM call; tools open their own.
    reply = ""
    async for item in _run_agent(context, history):
        if isinstance(item, str):
            yield item
        else:
            reply = str(item.text).strip()

    async with session_factory() as session:
        pending = await action_service.peek(session, user_id, channel)
        if pending:
            reply = f"{reply}\n\n{pending.summary}\n\nReply YES to confirm or NO to cancel.".strip()
        reply = reply or EMPTY_REPLY
        await memory.append(session, user_id, channel, "assistant", reply)
    yield ChatReply(reply=reply, needs_confirmation=pending is not None)


async def get_reply(user_id: uuid.UUID, channel: str, text: str) -> ChatReply:
    async for item in stream_reply(user_id, channel, text):
        if isinstance(item, ChatReply):
            return item
    raise AppError(UNAVAILABLE, 503)

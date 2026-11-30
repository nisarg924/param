"""Conversation memory, stored in the application database and shared across channels."""

import uuid

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ChatMessage


async def append(
    session: AsyncSession, user_id: uuid.UUID, channel: str, role: str, content: str
) -> None:
    session.add(ChatMessage(user_id=user_id, channel=channel, role=role, content=content))
    await session.commit()


async def recent(session: AsyncSession, user_id: uuid.UUID, limit: int) -> list[ChatMessage]:
    rows = await session.scalars(
        select(ChatMessage)
        .where(ChatMessage.user_id == user_id)
        .order_by(ChatMessage.id.desc())
        .limit(limit)
    )
    return list(rows)[::-1]


async def as_langchain(session: AsyncSession, user_id: uuid.UUID, limit: int) -> list[AnyMessage]:
    messages: list[AnyMessage] = [
        HumanMessage(row.content) if row.role == "user" else AIMessage(row.content)
        for row in await recent(session, user_id, limit)
    ]
    while messages and isinstance(messages[0], AIMessage):  # providers expect a user turn first
        messages.pop(0)
    return messages


async def clear(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(delete(ChatMessage).where(ChatMessage.user_id == user_id))
    await session.commit()

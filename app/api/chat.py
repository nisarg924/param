import json
from collections.abc import AsyncIterator

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.agent import memory
from app.api.deps import CurrentUser
from app.database import SessionDep
from app.errors import AppError
from app.schemas.auth import MessageResponse
from app.schemas.chat import ChatMessageOut, ChatReply, ChatRequest
from app.services import chat_service

router = APIRouter(prefix="/api/chat", tags=["chat"])
CHANNEL = "web"


@router.post("")
async def chat(body: ChatRequest, user: CurrentUser) -> ChatReply:
    return await chat_service.get_reply(user.id, CHANNEL, body.message)


def _sse(event: str, data: object) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@router.post("/stream")
async def chat_stream(body: ChatRequest, user: CurrentUser) -> StreamingResponse:
    """Server-sent events: `token`*, then `done` (authoritative reply) or `error`."""

    async def events() -> AsyncIterator[str]:
        try:
            async for item in chat_service.stream_reply(user.id, CHANNEL, body.message):
                if isinstance(item, ChatReply):
                    yield _sse("done", item.model_dump())
                else:
                    yield _sse("token", item)
        except AppError as exc:
            yield _sse("error", {"detail": exc.message, "status": exc.status_code})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/history")
async def history(user: CurrentUser, session: SessionDep) -> list[ChatMessageOut]:
    rows = await memory.recent(session, user.id, 50)
    return [ChatMessageOut.model_validate(row) for row in rows]


@router.delete("/history")
async def clear_history(user: CurrentUser, session: SessionDep) -> MessageResponse:
    await memory.clear(session, user.id)
    return MessageResponse(message="Conversation cleared.")

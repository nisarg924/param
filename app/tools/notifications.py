from typing import Any

from langchain_core.tools import tool
from pydantic import Field

from app.database import session_factory
from app.services import action_service
from app.tools.user_profile import Runtime


@tool
async def send_notification(
    runtime: Runtime, message: str = Field(min_length=1, max_length=1000)
) -> dict[str, Any]:
    """Propose sending a message to the user's own WhatsApp or email."""
    context = runtime.context
    async with session_factory() as session:
        await action_service.propose(
            session,
            context.user_id,
            context.channel,
            "send_notification",
            {"message": message},
            f"Send yourself this message:\n{message}",
        )
    return {"status": "awaiting_user_confirmation"}

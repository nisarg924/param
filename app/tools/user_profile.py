from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.tools import tool

from app.agent.context import AgentContext
from app.database import session_factory
from app.errors import AppError
from app.schemas.preference import PreferenceOut, PreferenceUpdate
from app.services import action_service, preference_service

Runtime = ToolRuntime[AgentContext]


@tool
async def get_user_profile(runtime: Runtime) -> dict[str, Any]:
    """Read the current user's saved job preferences."""
    async with session_factory() as session:
        user = await preference_service.get_user(session, runtime.context.user_id)
        # Email and phone are deliberately not sent to the LLM.
        return {
            "name": user.name,
            "preferences": PreferenceOut.model_validate(user.preference).model_dump(),
        }


@tool
async def update_user_preferences(changes: PreferenceUpdate, runtime: Runtime) -> dict[str, Any]:
    """Propose changes to the user's job preferences. Include only the fields that change."""
    payload = changes.model_dump(exclude_unset=True, exclude_none=True)
    if not payload:
        raise AppError("No changes supplied.")
    lines = [
        f"- {field.replace('_', ' ')}: {', '.join(value) if isinstance(value, list) else value}"
        for field, value in payload.items()
    ]
    context = runtime.context
    async with session_factory() as session:
        await action_service.propose(
            session,
            context.user_id,
            context.channel,
            "update_preferences",
            payload,
            "Update your preferences:\n" + "\n".join(lines),
        )
    return {"status": "awaiting_user_confirmation"}

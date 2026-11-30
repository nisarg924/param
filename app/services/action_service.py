"""Confirmation gate for writes the agent proposes.

The LLM can only *propose*: it stores a PendingAction. Code here executes it, and only when the
user's very next message is an explicit yes. A prompt-injected model cannot skip this step.
"""

import re
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import utcnow
from app.errors import AppError
from app.models import PendingAction
from app.schemas.preference import PreferenceUpdate
from app.services import auth_service, job_service, notification_service, preference_service

TTL = timedelta(minutes=15)
YES = {"yes", "y", "confirm", "yes confirm", "haan", "ha"}
NO = {"no", "n", "cancel", "nahi"}


def parse_decision(text: str) -> bool | None:
    normalized = " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())
    if normalized in YES:
        return True
    return False if normalized in NO else None


async def propose(
    session: AsyncSession,
    user_id: uuid.UUID,
    channel: str,
    kind: str,
    payload: dict[str, Any],
    summary: str,
) -> None:
    session.add(
        PendingAction(
            user_id=user_id,
            channel=channel,
            kind=kind,
            payload=payload,
            summary=summary,
            expires_at=utcnow() + TTL,
        )
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise AppError(
            "Another action is already waiting for confirmation; propose one at a time.", 409
        ) from exc


async def peek(session: AsyncSession, user_id: uuid.UUID, channel: str) -> PendingAction | None:
    return await session.scalar(
        select(PendingAction).where(
            PendingAction.user_id == user_id, PendingAction.channel == channel
        )
    )


async def take(session: AsyncSession, user_id: uuid.UUID, channel: str) -> PendingAction | None:
    """Atomically remove the pending action, so a double-submitted yes runs it once."""
    action = await session.scalar(
        delete(PendingAction)
        .where(PendingAction.user_id == user_id, PendingAction.channel == channel)
        .returning(PendingAction)
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    return action if action and action.expires_at > utcnow() else None


async def execute(session: AsyncSession, action: PendingAction) -> str:
    user_id, payload = action.user_id, action.payload
    match action.kind:
        case "update_preferences":
            changes = PreferenceUpdate.model_validate(payload)
            await preference_service.update_preferences(session, user_id, changes)
            return "Done. Your preferences are updated."
        case "start_application":
            job = await job_service.start_application(
                session, user_id, uuid.UUID(payload["job_id"]), action.channel
            )
            return (
                f'I added "{job.title}" to your tracker as a draft. Nothing has been submitted. '
                f"Apply on the official page: {job.apply_url}"
            )
        case "send_notification":
            user = await preference_service.get_user(session, user_id)
            via = await notification_service.notify_user(user, payload["message"])
            return f"Sent to you by {via}."
        case "delete_account":
            user = await preference_service.get_user(session, user_id)
            await auth_service.delete_user(session, user)
            return "Your Param account and all its data have been deleted."
    raise AppError("Unknown action.", 500)

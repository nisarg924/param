import uuid
from typing import Any

from langchain_core.tools import tool

from app.database import session_factory
from app.services import action_service, job_service, preference_service
from app.tools.user_profile import Runtime


@tool
async def check_application_eligibility(job_id: uuid.UUID, runtime: Runtime) -> dict[str, Any]:
    """Compare the user's profile with a job's stated requirements. Indicative only."""
    async with session_factory() as session:
        job = await job_service.get_job(session, job_id)
        user = await preference_service.get_user(session, runtime.context.user_id)
        return job_service.check_eligibility(job, user.preference).model_dump()


@tool
async def start_job_application(job_id: uuid.UUID, runtime: Runtime) -> dict[str, Any]:
    """Propose tracking an application draft for a job. Never submits anything."""
    context = runtime.context
    async with session_factory() as session:
        job = await job_service.get_job(session, job_id)
        await action_service.propose(
            session,
            context.user_id,
            context.channel,
            "start_application",
            {"job_id": str(job_id)},
            f'Add "{job.title}" at {job.organization} to your application tracker. '
            "Nothing will be submitted for you.",
        )
    return {"status": "awaiting_user_confirmation"}

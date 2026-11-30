import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app import rate_limit
from app.api.deps import CurrentUser
from app.database import SessionDep
from app.schemas.auth import MessageResponse
from app.schemas.job import (
    ApplicationOut,
    ApplicationUpdate,
    Eligibility,
    JobDetail,
    JobOut,
    JobQuery,
)
from app.services import job_service

router = APIRouter(prefix="/api", tags=["jobs"])


@router.get("/jobs")
async def search_jobs(
    query: Annotated[JobQuery, Query()], user: CurrentUser, session: SessionDep
) -> list[JobOut]:
    await rate_limit.enforce("30/minute", "job-search", str(user.id))
    await job_service.refresh_from_connectors(query)
    jobs = await job_service.search(session, query, user.preference)
    return [JobOut.model_validate(job) for job in jobs]


@router.get("/jobs/recommended")
async def recommended_jobs(user: CurrentUser, session: SessionDep) -> list[JobOut]:
    query = job_service.query_from_preference(user.preference)
    jobs = await job_service.search(session, query, user.preference)
    return [JobOut.model_validate(job) for job in jobs]


@router.get("/jobs/saved")
async def saved_jobs(user: CurrentUser, session: SessionDep) -> list[JobOut]:
    return [JobOut.model_validate(job) for job in await job_service.list_saved(session, user.id)]


@router.get("/jobs/{job_id}")
async def job_details(job_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> JobDetail:
    return JobDetail.model_validate(await job_service.get_job(session, job_id))


@router.get("/jobs/{job_id}/eligibility")
async def eligibility(job_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> Eligibility:
    job = await job_service.get_job(session, job_id)
    return job_service.check_eligibility(job, user.preference)


@router.put("/jobs/{job_id}/saved")
async def save_job(job_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> MessageResponse:
    await job_service.save_job(session, user.id, job_id)
    return MessageResponse(message="Saved.")


@router.delete("/jobs/{job_id}/saved")
async def unsave_job(job_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> MessageResponse:
    await job_service.unsave_job(session, user.id, job_id)
    return MessageResponse(message="Removed.")


@router.post("/jobs/{job_id}/application")
async def track_application(
    job_id: uuid.UUID, user: CurrentUser, session: SessionDep
) -> MessageResponse:
    """Called by an explicit click; creates a tracker draft and submits nothing."""
    await job_service.start_application(session, user.id, job_id, "web")
    return MessageResponse(message="Added to your tracker as a draft.")


@router.get("/applications")
async def applications(user: CurrentUser, session: SessionDep) -> list[ApplicationOut]:
    return await job_service.list_applications(session, user.id)


@router.patch("/applications/{application_id}")
async def update_application(
    application_id: uuid.UUID, body: ApplicationUpdate, user: CurrentUser, session: SessionDep
) -> MessageResponse:
    await job_service.update_application(session, user.id, application_id, body.status)
    return MessageResponse(message="Updated.")

import uuid
from typing import Any

from langchain_core.tools import tool
from pydantic import Field

from app.database import session_factory
from app.schemas.job import JobDetail, JobOut, JobQuery
from app.schemas.preference import JobType, Sector
from app.services import job_service, preference_service
from app.tools.user_profile import Runtime


@tool
async def search_jobs(
    runtime: Runtime,
    query: str = Field(description="Role or keywords, e.g. 'data analyst'", max_length=200),
    location: str | None = Field(default=None, description="City or state", max_length=120),
    experience_years: int | None = Field(default=None, ge=0, le=60),
    sector: Sector = "any",
    job_type: JobType = "any",
    remote: bool = False,
    min_salary: int | None = Field(default=None, ge=0, description="INR per year"),
) -> dict[str, Any]:
    """Search current government and private job openings, ranked for the user."""
    job_query = JobQuery(
        query=query,
        location=location,
        experience_years=experience_years,
        sector=sector,
        job_type=job_type,
        remote=remote,
        min_salary=min_salary,
        limit=8,
    )
    async with session_factory() as session:
        failed = await job_service.refresh_from_connectors(job_query)
        user = await preference_service.get_user(session, runtime.context.user_id)
        jobs = await job_service.search(session, job_query, user.preference)
        results = [JobOut.model_validate(job).model_dump(mode="json") for job in jobs]
    return {"jobs": results, "count": len(results), "unavailable_sources": failed}


@tool
async def get_job_details(job_id: uuid.UUID) -> dict[str, Any]:
    """Get one job's description, requirements, deadline and apply link."""
    async with session_factory() as session:
        job = await job_service.get_job(session, job_id)
        details = JobDetail.model_validate(job).model_dump(mode="json")
    details["description"] = details["description"][:4000]
    return details


@tool
async def save_job(job_id: uuid.UUID, runtime: Runtime) -> dict[str, Any]:
    """Bookmark a job when the user asks to save it."""
    async with session_factory() as session:
        job = await job_service.save_job(session, runtime.context.user_id, job_id)
        return {"status": "saved", "title": job.title}


@tool
async def list_saved_jobs(runtime: Runtime) -> dict[str, Any]:
    """List the jobs the user has bookmarked."""
    async with session_factory() as session:
        jobs = await job_service.list_saved(session, runtime.context.user_id)
        return {"jobs": [JobOut.model_validate(job).model_dump(mode="json") for job in jobs[:20]]}

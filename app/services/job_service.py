"""Job ingestion, search, ranking, bookmarks, eligibility and the application tracker."""

import logging
import re
import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import ColumnElement, String, cast, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import rate_limit
from app.config import get_settings
from app.connectors.registry import get_connectors
from app.database import session_factory, utcnow
from app.errors import AppError
from app.models import Application, ConsentRecord, Job, Preference, SavedJob
from app.schemas.job import ApplicationOut, Eligibility, JobIn, JobOut, JobQuery

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
MAX_CANDIDATES = 300
STOPWORDS = {
    "a", "an", "and", "any", "for", "find", "government", "govt", "in", "job", "jobs",
    "me", "of", "opening", "openings", "or", "private", "the", "vacancies", "vacancy", "with",
}  # fmt: skip


def today() -> date:
    return datetime.now(IST).date()


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[\w+#.]+", text.lower())
    return [word for word in dict.fromkeys(w.strip(".") for w in words) if word not in STOPWORDS]


# --- Ingestion ---


async def upsert_jobs(session: AsyncSession, source: str, jobs: list[JobIn]) -> int:
    """Insert or refresh jobs by (source, external_id)."""
    by_id = {job.external_id: job for job in jobs}
    existing = {
        job.external_id: job
        for job in await session.scalars(
            select(Job).where(Job.source == source, Job.external_id.in_(by_id))
        )
    }
    for external_id, item in by_id.items():
        values = item.model_dump()
        if job := existing.get(external_id):
            for field, value in values.items():
                setattr(job, field, value)
            job.last_seen_at, job.is_active = utcnow(), True
        else:
            session.add(Job(source=source, **values))
    try:
        await session.commit()
    except IntegrityError:  # another worker stored the same results first
        await session.rollback()
        logger.info("Concurrent ingest for %s; kept the other copy", source)
    return len(by_id)


async def refresh_from_connectors(query: JobQuery) -> list[str]:
    """Pull fresh results, at most once per query per cache window. Returns failed sources."""
    failed = []
    for connector in get_connectors():
        if query.sector not in ("any", connector.sector):
            continue
        window = f"1/{get_settings().job_cache_minutes}minutes"
        key = (connector.source, query.query.lower().strip(), (query.location or "").lower())
        if not await rate_limit.try_acquire(window, "jobs", *key):
            continue
        if not await rate_limit.try_acquire("20/minute", "jobs-api", connector.source):
            await rate_limit.release(window, "jobs", *key)
            failed.append(connector.source)
            continue
        try:
            jobs = await connector.fetch(query)
            # Own session: a rollback here must not expire the caller's objects.
            async with session_factory() as session:
                await upsert_jobs(session, connector.source, jobs)
        except (httpx.HTTPError, ValueError) as exc:
            # Never log the exception text: it contains the URL and its API key.
            logger.error("Job source %s failed: %s", connector.source, type(exc).__name__)
            await rate_limit.release(window, "jobs", *key)
            failed.append(connector.source)
    return failed


# --- Search ---


def _filters(query: JobQuery) -> list[ColumnElement[bool]]:
    filters: list[ColumnElement[bool]] = [
        Job.is_active.is_(True),
        or_(Job.deadline.is_(None), Job.deadline >= today()),
    ]
    if query.sector != "any":
        filters.append(Job.sector == query.sector)
    if query.job_type != "any":
        filters.append(Job.job_type.in_([query.job_type, "any"]))
    if query.remote:
        filters.append(Job.remote.is_(True))
    elif query.location:
        filters.append(
            or_(
                Job.location.icontains(query.location, autoescape=True),
                Job.location.icontains("all india"),
                Job.remote.is_(True),
            )
        )
    if query.experience_years is not None:
        filters.append(
            or_(
                Job.min_experience_years.is_(None),
                Job.min_experience_years <= query.experience_years,
            )
        )
    if query.min_salary:
        top = or_(Job.salary_max >= query.min_salary, Job.salary_min >= query.min_salary)
        undisclosed = Job.salary_max.is_(None) & Job.salary_min.is_(None)
        filters.append(or_(undisclosed, top))
    if tokens := tokenize(query.query):
        filters.append(
            or_(
                *(
                    column.icontains(token, autoescape=True)
                    for token in tokens
                    for column in (
                        Job.title,
                        Job.organization,
                        Job.description,
                        cast(Job.skills, String),
                    )
                )
            )
        )
    return filters


def score(job: Job, query: JobQuery, preference: Preference | None) -> int:
    title, body = job.title.lower(), f"{job.organization} {job.description}".lower()
    skills = {skill.lower() for skill in job.skills}
    total = 0
    for token in tokenize(query.query):
        total += 5 * (token in title) + 3 * (token in skills) + (token in body)
    if query.location and query.location.lower() in job.location.lower():
        total += 4
    if preference:
        total += 2 * len(skills & {skill.lower() for skill in preference.skills})
        total += 3 * any(role.lower() in title for role in preference.preferred_roles)
    return total


async def search(
    session: AsyncSession, query: JobQuery, preference: Preference | None = None
) -> list[Job]:
    """Filter in SQL, then rank a bounded candidate set by relevance and deadline."""
    statement = (
        select(Job).where(*_filters(query)).order_by(Job.first_seen_at.desc()).limit(MAX_CANDIDATES)
    )
    jobs = list(await session.scalars(statement))
    jobs.sort(key=lambda job: (-score(job, query, preference), job.deadline or date.max))
    return jobs[: query.limit]


def query_from_preference(preference: Preference, limit: int = 10) -> JobQuery:
    return JobQuery(
        query=" ".join(preference.preferred_roles)[:200],
        location=preference.location,
        experience_years=preference.experience_years,
        sector=preference.sector,  # type: ignore[arg-type]
        job_type=preference.job_type,  # type: ignore[arg-type]
        remote=preference.remote,
        min_salary=preference.min_salary,
        limit=limit,
    )


async def get_job(session: AsyncSession, job_id: uuid.UUID) -> Job:
    job = await session.get(Job, job_id)
    if job is None:
        raise AppError("Job not found.", 404)
    return job


# --- Bookmarks ---


async def save_job(session: AsyncSession, user_id: uuid.UUID, job_id: uuid.UUID) -> Job:
    job = await get_job(session, job_id)
    if await session.get(SavedJob, (user_id, job_id)) is None:
        session.add(SavedJob(user_id=user_id, job_id=job_id))
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            return await get_job(session, job_id)
    return job


async def unsave_job(session: AsyncSession, user_id: uuid.UUID, job_id: uuid.UUID) -> None:
    if saved := await session.get(SavedJob, (user_id, job_id)):
        await session.delete(saved)
        await session.commit()


async def list_saved(session: AsyncSession, user_id: uuid.UUID) -> list[Job]:
    statement = (
        select(Job)
        .join(SavedJob, SavedJob.job_id == Job.id)
        .where(SavedJob.user_id == user_id)
        .order_by(SavedJob.created_at.desc())
    )
    return list(await session.scalars(statement))


# --- Eligibility and applications ---


def check_eligibility(job: Job, preference: Preference) -> Eligibility:
    met, unmet, unknown = [], [], []
    if job.deadline:
        if job.deadline < today():
            unmet.append("Application deadline has passed")
        else:
            met.append(f"Open until {job.deadline.isoformat()}")
    if job.min_experience_years is not None:
        requirement = f"{job.min_experience_years}+ years of experience"
        if preference.experience_years is None:
            unknown.append(requirement)
        elif preference.experience_years >= job.min_experience_years:
            met.append(requirement)
        else:
            unmet.append(requirement)
    if job.education:
        # Degree equivalence is a legal question for many posts, so never guess it.
        unknown.append(f"Education: {job.education} (yours: {preference.education or 'not set'})")
    mine = {skill.lower() for skill in preference.skills}
    for skill in job.skills:
        (met if skill.lower() in mine else unknown).append(f"Skill: {skill}")
    unknown.append("Age, category, nationality and other criteria in the official notice")
    if unmet:
        return Eligibility(verdict="likely_not_eligible", met=met, unmet=unmet, unknown=unknown)
    verdict = "check_requirements" if len(unknown) > 1 or not met else "likely_eligible"
    return Eligibility(verdict=verdict, met=met, unmet=unmet, unknown=unknown)


async def start_application(
    session: AsyncSession, user_id: uuid.UUID, job_id: uuid.UUID, channel: str
) -> Job:
    """Track a draft and record consent. Submission happens on the official site only."""
    job = await get_job(session, job_id)
    if not job.is_active or (job.deadline and job.deadline < today()):
        raise AppError("This job is no longer open.")
    existing = await session.scalar(
        select(Application).where(Application.user_id == user_id, Application.job_id == job_id)
    )
    if existing is None:
        session.add(Application(user_id=user_id, job_id=job_id))
        session.add(
            ConsentRecord(
                user_id=user_id,
                purpose="application_draft",
                detail=f"job:{job_id}",
                channel=channel,
            )
        )
        await session.commit()
    return job


async def list_applications(session: AsyncSession, user_id: uuid.UUID) -> list[ApplicationOut]:
    rows = await session.execute(
        select(Application, Job)
        .join(Job, Job.id == Application.job_id)
        .where(Application.user_id == user_id)
        .order_by(Application.created_at.desc())
    )
    return [
        ApplicationOut(
            id=application.id,
            status=application.status,
            created_at=application.created_at,
            job=JobOut.model_validate(job),
        )
        for application, job in rows
    ]


async def update_application(
    session: AsyncSession, user_id: uuid.UUID, application_id: uuid.UUID, status: str
) -> None:
    application = await session.get(Application, application_id)
    if application is None or application.user_id != user_id:
        raise AppError("Application not found.", 404)
    application.status = status
    await session.commit()

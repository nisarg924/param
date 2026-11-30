"""Daily and weekly alerts for jobs a user has not been told about yet."""

import logging
import uuid
from datetime import timedelta

from sqlalchemy import delete, select, update

from app.database import session_factory, utcnow
from app.errors import AppError
from app.models import (
    AlertDelivery,
    Job,
    OnboardingSession,
    OtpCode,
    PendingAction,
    Preference,
    ProcessedWebhook,
    RefreshToken,
    User,
)
from app.services import job_service, notification_service

logger = logging.getLogger(__name__)
JOBS_PER_ALERT = 5


def format_alert(name: str, jobs: list[Job]) -> str:
    lines = [f"Hi {name}, Param (AI) found {len(jobs)} new job(s) for you:"]
    for job in jobs:
        deadline = job.deadline.isoformat() if job.deadline else "not stated"
        label = "[SAMPLE] " if job.is_sample else ""
        lines.append(
            f"\n{label}{job.title} - {job.organization}, {job.location}\n"
            f"Deadline: {deadline}\nSource: {job.attribution}\n{job.apply_url}"
        )
    lines.append("\nChange alerts in your profile, or send STOP on WhatsApp.")
    return "\n".join(lines)


async def _alert_user(user_id: uuid.UUID) -> bool:
    async with session_factory() as session:
        user = await session.get(User, user_id)
        if user is None:
            return False
        query = job_service.query_from_preference(user.preference, limit=50)
        await job_service.refresh_from_connectors(query)
        seen = set(
            await session.scalars(
                select(AlertDelivery.job_id).where(AlertDelivery.user_id == user_id)
            )
        )
        matches = await job_service.search(session, query, user.preference)
        jobs = [job for job in matches if job.id not in seen][:JOBS_PER_ALERT]
        if not jobs:
            return False
        await notification_service.send_job_alert(user, len(jobs), format_alert(user.name, jobs))
        session.add_all(AlertDelivery(user_id=user_id, job_id=job.id) for job in jobs)
        await session.commit()
        return True


async def send_alerts(frequency: str) -> int:
    async with session_factory() as session:
        user_ids = list(
            await session.scalars(
                select(User.id)
                .join(Preference)
                .where(User.email_verified.is_(True), Preference.alert_frequency == frequency)
            )
        )
    sent = 0
    for user_id in user_ids:
        try:
            sent += await _alert_user(user_id)
        except AppError as exc:
            logger.warning("Alert skipped: %s", exc.message)
        except Exception:  # one user's failure must not block the rest
            logger.exception("Alert failed")
    return sent


async def purge_expired() -> None:
    now = utcnow()
    async with session_factory() as session:
        for statement in (
            delete(OtpCode).where(OtpCode.expires_at < now),
            delete(RefreshToken).where(RefreshToken.expires_at < now),
            delete(PendingAction).where(PendingAction.expires_at < now),
            delete(ProcessedWebhook).where(ProcessedWebhook.received_at < now - timedelta(days=7)),
            delete(OnboardingSession).where(OnboardingSession.updated_at < now - timedelta(days=7)),
            delete(User).where(
                User.email_verified.is_(False), User.created_at < now - timedelta(days=7)
            ),
            update(Job)
            .where(Job.source == "adzuna", Job.last_seen_at < now - timedelta(days=30))
            .values(is_active=False),
        ):
            await session.execute(statement)
        await session.commit()

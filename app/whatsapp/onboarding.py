"""Deterministic sign-up for new WhatsApp numbers. No LLM sees this data or makes decisions."""

import re

from pydantic import TypeAdapter, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import rate_limit
from app.errors import AppError
from app.models import ConsentRecord, OnboardingSession, User
from app.schemas.auth import Email
from app.schemas.preference import PreferenceUpdate
from app.services import auth_service, preference_service
from app.services.notification_service import send_email

CONSENT = (
    "Namaste! I'm Param, an AI assistant that helps you find government and private jobs.\n\n"
    "To recommend jobs I store your name, email, phone and job preferences, and send your messages "
    "to an AI provider. You can erase everything anytime by sending DELETE ACCOUNT.\n\n"
    "Reply AGREE to continue."
)
READY = (
    'You\'re all set! Ask me things like "find data analyst jobs in Pune". '
    'Say "send me daily alerts" for job alerts, or STOP to turn them off.'
)
QUESTIONS = {
    "name": "What's your name?",
    "email": "What's your email? I'll send a code there to verify it.",
    "location": "Which city or state do you want to work in? (or SKIP)",
    "education": "What's your highest education? e.g. B.Tech CSE (or SKIP)",
    "skills": "List your main skills, separated by commas. (or SKIP)",
    "experience_years": "How many years of experience do you have? Send a number. (or SKIP)",
    "preferred_roles": "Which roles are you looking for? Separate with commas. (or SKIP)",
    "min_salary": "Minimum yearly salary in rupees? e.g. 600000 (or SKIP)",
    "job_type": "Job type: full time, part time, contract, internship or any? (or SKIP)",
    "sector": "Sector: government, private or any? (or SKIP)",
}
PREFERENCE_STEPS = list(QUESTIONS)[2:]
_email = TypeAdapter(Email)


def _parse_preference(step: str, text: str) -> PreferenceUpdate:
    value: object = text
    if step in ("skills", "preferred_roles"):
        value = [item.strip() for item in text.split(",") if item.strip()]
    elif step in ("experience_years", "min_salary"):
        value = re.sub(r"[,\s]", "", text)
    elif step in ("job_type", "sector"):
        value = text.lower().replace(" ", "_").replace("-", "_")
    return PreferenceUpdate.model_validate({step: value})


async def _send_code(session: AsyncSession, phone: str, email: str) -> None:
    # Cap by phone as well, so one number can't email codes to many strangers.
    await rate_limit.enforce("5/day", "onboarding-otp", phone)
    code = await auth_service.issue_otp(session, email, f"whatsapp:{phone}")
    await send_email(
        email,
        "Your Param verification code",
        f"WhatsApp number {phone} asked to connect to a Param account with this email.\n"
        f"Code: {code}\nNever share it. If this wasn't you, ignore this email.",
    )


async def _link_or_create(session: AsyncSession, phone: str, name: str, email: str) -> bool:
    """Attach the phone to the verified email's account. True if the account is new."""
    user = await auth_service.get_by_email(session, email)
    if user and not user.email_verified:
        # Unverified sign-up by someone who never proved this email: drop its password.
        user.password_hash, user.email_verified, user.name = None, True, name
    elif user and user.phone and user.phone != phone:
        raise AppError("That account already has another WhatsApp number. Change it on the web.")
    created = user is None
    if user is None:
        user = await auth_service.create_user(
            session, name=name, email=email, channel="whatsapp", email_verified=True
        )
    user.phone = phone
    session.add(ConsentRecord(user_id=user.id, purpose="whatsapp_messages", channel="whatsapp"))
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise AppError("Something changed while linking. Please try again.", 409) from exc
    return created


async def handle(session: AsyncSession, phone: str, text: str, user: User | None) -> str:
    state = await session.get(OnboardingSession, phone)
    if state is None or text.upper() == "RESTART":
        if state:
            await session.delete(state)
            await session.flush()
        if user:
            await session.commit()
            return READY
        session.add(OnboardingSession(phone=phone, step="consent", data={}))
        await session.commit()
        return CONSENT

    if state.step in PREFERENCE_STEPS and user:
        return await _handle_preference(session, state, user, text)
    reply = await _handle_identity(session, state, text)
    await session.commit()
    return reply


async def _handle_identity(session: AsyncSession, state: OnboardingSession, text: str) -> str:
    match state.step:
        case "consent":
            if text.upper() != "AGREE":
                return CONSENT
            state.step = "name"
            return QUESTIONS["name"]
        case "name":
            state.data, state.step = {"name": text[:80]}, "email"
            return QUESTIONS["email"]
        case "email":
            try:
                email = _email.validate_python(text)
            except ValidationError:
                return "That doesn't look like an email address. Please try again."
            await _send_code(session, state.phone, email)
            state.data, state.step = {**state.data, "email": email}, "otp"
            return "I emailed you a 6-digit code. Send it here, or RESTART to change your email."
        case "otp":
            phone, email = state.phone, state.data["email"]
            if not await auth_service.verify_otp(session, email, f"whatsapp:{phone}", text):
                return f"{auth_service.INVALID_OTP} Try again, or send RESTART."
            if await _link_or_create(session, phone, state.data["name"], email):
                state.step, state.data = PREFERENCE_STEPS[0], {}
                return "Verified! A few questions so I can match jobs.\n\n" + QUESTIONS[state.step]
            await session.delete(state)
            return "Your WhatsApp is now linked to your existing account. " + READY
    state.step, state.data = "consent", {}
    return CONSENT


async def _handle_preference(
    session: AsyncSession, state: OnboardingSession, user: User, text: str
) -> str:
    if text.upper() != "SKIP":
        try:
            changes = _parse_preference(state.step, text)
        except ValidationError:
            return "Sorry, I didn't get that.\n" + QUESTIONS[state.step]
        await preference_service.update_preferences(session, user.id, changes)
    position = PREFERENCE_STEPS.index(state.step) + 1
    if position == len(PREFERENCE_STEPS):
        await session.delete(state)
        await session.commit()
        return READY
    state.step = PREFERENCE_STEPS[position]
    await session.commit()
    return QUESTIONS[state.step]

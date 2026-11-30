"""Passwords, OTPs, access tokens and rotating refresh tokens."""

import asyncio
import hashlib
import hmac
import secrets
import uuid
from datetime import timedelta

import jwt
import phonenumbers
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import rate_limit
from app.config import get_settings
from app.database import utcnow
from app.errors import AppError
from app.models import ConsentRecord, OnboardingSession, OtpCode, Preference, RefreshToken, User

_hasher = PasswordHasher()
_DUMMY_HASH = _hasher.hash(secrets.token_hex())
REUSE_GRACE = timedelta(seconds=10)  # two tabs refreshing together is not token theft
INVALID_OTP = "Invalid or expired code."


def _keyed_hash(value: str) -> str:
    key = get_settings().jwt_secret.get_secret_value().encode()
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()


def normalize_phone(raw: str) -> str:
    try:
        parsed = phonenumbers.parse(raw, "IN")
    except phonenumbers.NumberParseException as exc:
        raise AppError("Enter a valid phone number with country code.") from exc
    if not phonenumbers.is_valid_number(parsed):
        raise AppError("Enter a valid phone number with country code.")
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


# --- Passwords ---


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_hasher.hash, password)


async def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        await asyncio.to_thread(_hasher.verify, password_hash or _DUMMY_HASH, password)
    except (VerificationError, InvalidHashError):
        return False
    return password_hash is not None


# --- Users ---


async def get_by_email(session: AsyncSession, email: str) -> User | None:
    return await session.scalar(select(User).where(User.email == email))


async def get_by_phone(session: AsyncSession, phone: str) -> User | None:
    return await session.scalar(select(User).where(User.phone == phone))


async def create_user(
    session: AsyncSession,
    *,
    name: str,
    email: str,
    channel: str,
    password_hash: str | None = None,
    phone: str | None = None,
    email_verified: bool = False,
) -> User:
    user = User(
        name=name,
        email=email,
        password_hash=password_hash,
        phone=phone,
        email_verified=email_verified,
    )
    user.preference = Preference(
        skills=[],
        preferred_roles=[],
        job_type="any",
        sector="any",
        remote=False,
        alert_frequency="none",
    )
    session.add(user)
    await session.flush()
    session.add(ConsentRecord(user_id=user.id, purpose="profile_storage", channel=channel))
    return user


async def delete_user(session: AsyncSession, user: User) -> None:
    """Erase the account; foreign keys cascade to every user-owned row."""
    await session.execute(delete(OtpCode).where(OtpCode.destination.in_([user.email, user.phone])))
    if user.phone:
        await session.execute(
            delete(OnboardingSession).where(OnboardingSession.phone == user.phone)
        )
    await session.execute(delete(User).where(User.id == user.id))
    await session.commit()


async def register(session: AsyncSession, name: str, email: str, password: str) -> bool:
    """Create or restart an unverified account. False if a verified one already exists."""
    password_hash = await hash_password(password)
    user = await get_by_email(session, email)
    if user and user.email_verified:
        return False
    if user:
        user.name, user.password_hash = name, password_hash
    else:
        await create_user(
            session, name=name, email=email, channel="web", password_hash=password_hash
        )
    try:
        await session.commit()
    except IntegrityError:  # a concurrent request registered the same address
        await session.rollback()
    return True


# --- One-time passwords ---


async def issue_otp(session: AsyncSession, destination: str, purpose: str) -> str:
    """Create a code, replacing any earlier one. Only its keyed hash is stored."""
    await rate_limit.enforce("3/15minutes", "otp", purpose, destination)
    code = f"{secrets.randbelow(1_000_000):06d}"
    code_hash = _keyed_hash(f"{destination}:{purpose}:{code}")
    expires_at = utcnow() + timedelta(minutes=get_settings().otp_ttl_minutes)
    await session.execute(
        delete(OtpCode).where(OtpCode.destination == destination, OtpCode.purpose == purpose)
    )
    session.add(
        OtpCode(
            destination=destination, purpose=purpose, code_hash=code_hash, expires_at=expires_at
        )
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise AppError("A code was just requested. Please wait a moment.", 409) from exc
    return code


async def verify_otp(session: AsyncSession, destination: str, purpose: str, code: str) -> bool:
    """Count the attempt and commit it before comparing, then consume the code on success."""
    otp = await session.scalar(
        update(OtpCode)
        .where(
            OtpCode.destination == destination,
            OtpCode.purpose == purpose,
            OtpCode.expires_at > utcnow(),
            OtpCode.attempts < get_settings().otp_max_attempts,
        )
        .values(attempts=OtpCode.attempts + 1)
        .returning(OtpCode)
    )
    await session.commit()
    if otp is None:
        return False
    if not hmac.compare_digest(otp.code_hash, _keyed_hash(f"{destination}:{purpose}:{code}")):
        return False
    consumed = await session.scalar(
        delete(OtpCode)
        .where(OtpCode.id == otp.id)
        .returning(OtpCode.id)
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    return consumed is not None


# --- Tokens ---


def create_access_token(user_id: uuid.UUID) -> str:
    settings = get_settings()
    now = utcnow()
    claims = {
        "sub": str(user_id),
        "type": "access",
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_minutes),
    }
    return jwt.encode(claims, settings.jwt_secret.get_secret_value(), algorithm="HS256")


def read_access_token(token: str) -> uuid.UUID:
    try:
        claims = jwt.decode(
            token,
            get_settings().jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            options={"require": ["exp", "sub", "type"]},
        )
        if claims["type"] != "access":
            raise ValueError("wrong token type")
        return uuid.UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError) as exc:
        raise AppError("Please sign in again.", 401) from exc


async def issue_refresh_token(session: AsyncSession, user_id: uuid.UUID) -> str:
    token = secrets.token_urlsafe(48)
    session.add(
        RefreshToken(
            user_id=user_id,
            token_hash=_keyed_hash(token),
            expires_at=utcnow() + timedelta(days=get_settings().refresh_token_days),
        )
    )
    await session.commit()
    return token


async def rotate_refresh_token(session: AsyncSession, token: str) -> tuple[uuid.UUID, str]:
    """Exchange a refresh token once; replaying a spent one signs out every session."""
    token_hash = _keyed_hash(token)
    user_id = await session.scalar(
        update(RefreshToken)
        .where(
            RefreshToken.token_hash == token_hash,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > utcnow(),
        )
        .values(revoked_at=utcnow())
        .returning(RefreshToken.user_id)
    )
    if user_id is None:
        spent = await session.scalar(
            select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        )
        if spent and spent.revoked_at and utcnow() - spent.revoked_at > REUSE_GRACE:
            await revoke_all_refresh_tokens(session, spent.user_id)
        raise AppError("Please sign in again.", 401)
    return user_id, await issue_refresh_token(session, user_id)


async def revoke_refresh_token(session: AsyncSession, token: str) -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == _keyed_hash(token), RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )
    await session.commit()


async def revoke_all_refresh_tokens(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )
    await session.commit()

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Cookie, Depends, Request, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import rate_limit
from app.api.deps import CurrentUser, client_ip
from app.config import get_settings
from app.database import SessionDep
from app.errors import AppError
from app.models import ConsentRecord, User
from app.schemas.auth import (
    DeleteAccountRequest,
    EmailRequest,
    LoginRequest,
    MessageResponse,
    OtpRequiredResponse,
    PasswordResetRequest,
    PhoneRequest,
    PhoneVerifyRequest,
    RegisterRequest,
    TokenResponse,
    UserOut,
)
from app.schemas.preference import PreferenceOut, PreferenceUpdate
from app.services import auth_service, preference_service
from app.services.notification_service import send_email
from app.whatsapp import sender

COOKIE = "param_refresh"
COOKIE_PATH = "/api/auth"


async def limit_by_ip(request: Request) -> None:
    await rate_limit.enforce("30/minute", "auth-ip", client_ip(request))


router = APIRouter(prefix="/api/auth", tags=["auth"], dependencies=[Depends(limit_by_ip)])
me_router = APIRouter(prefix="/api/me", tags=["profile"])


def _otp_email(code: str, action: str) -> str:
    minutes = get_settings().otp_ttl_minutes
    return (
        f"Your Param code to {action} is {code}. It expires in {minutes} minutes.\n"
        "Never share this code. If you did not request it, ignore this email."
    )


async def _email_otp(
    session: AsyncSession, tasks: BackgroundTasks, email: str, purpose: str, action: str
) -> None:
    code = await auth_service.issue_otp(session, email, purpose)
    tasks.add_task(send_email, email, "Your Param verification code", _otp_email(code, action))


def _set_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        COOKIE,
        token,
        max_age=settings.refresh_token_days * 86400,
        path=COOKIE_PATH,
        httponly=True,
        secure=settings.is_production,
        samesite="strict",
    )


async def _start_session(session: AsyncSession, response: Response, user: User) -> TokenResponse:
    _set_cookie(response, await auth_service.issue_refresh_token(session, user.id))
    return _access_token(user)


def _access_token(user: User) -> TokenResponse:
    return TokenResponse(
        access_token=auth_service.create_access_token(user.id),
        expires_in=get_settings().access_token_minutes * 60,
    )


async def _check_credentials(session: AsyncSession, email: str, password: str) -> User:
    await rate_limit.enforce("10/15minutes", "login", email)
    user = await auth_service.get_by_email(session, email)
    valid = await auth_service.verify_password(user.password_hash if user else None, password)
    if user is None or not valid:
        raise AppError("Incorrect email or password.", 401)
    return user


@router.post("/register", status_code=202)
async def register(
    body: RegisterRequest, session: SessionDep, tasks: BackgroundTasks
) -> MessageResponse:
    """Same response whether or not the email is registered, to prevent enumeration."""
    if await auth_service.register(session, body.name, body.email, body.password):
        await _email_otp(session, tasks, body.email, "verify_email", "verify your email")
    else:
        await rate_limit.enforce("3/15minutes", "otp", "verify_email", body.email)
        tasks.add_task(
            send_email,
            body.email,
            "You already have a Param account",
            "Someone tried to sign up with this email. Sign in or reset your password instead.",
        )
    return MessageResponse(message="Check your email for a verification code.")


@router.post("/verify-email")
async def verify_email(
    body: LoginRequest, session: SessionDep, response: Response
) -> TokenResponse:
    """Needs the password too, so verifying can't activate an account someone else started."""
    user = await _check_credentials(session, body.email, body.password)
    if not body.otp or not await auth_service.verify_otp(
        session, user.email, "verify_email", body.otp
    ):
        raise AppError(auth_service.INVALID_OTP)
    # A concurrent re-registration may have replaced the password since it was checked.
    await session.refresh(user)
    if not await auth_service.verify_password(user.password_hash, body.password):
        raise AppError("Incorrect email or password.", 401)
    user.email_verified = True
    await session.commit()
    return await _start_session(session, response, user)


@router.post("/login", responses={202: {"model": OtpRequiredResponse}})
async def login(
    body: LoginRequest, session: SessionDep, tasks: BackgroundTasks, response: Response
) -> TokenResponse | OtpRequiredResponse:
    user = await _check_credentials(session, body.email, body.password)
    if not user.email_verified:
        raise AppError("Verify your email first. Sign up again to get a new code.", 403)
    if get_settings().web_login_otp_required:
        if not body.otp:
            await _email_otp(session, tasks, user.email, "login", "sign in")
            response.status_code = 202
            return OtpRequiredResponse()
        if not await auth_service.verify_otp(session, user.email, "login", body.otp):
            raise AppError(auth_service.INVALID_OTP)
    return await _start_session(session, response, user)


@router.post("/refresh")
async def refresh(
    session: SessionDep,
    response: Response,
    token: Annotated[str | None, Cookie(alias=COOKIE)] = None,
) -> TokenResponse:
    if not token:
        raise AppError("Please sign in.", 401)
    user_id, new_token = await auth_service.rotate_refresh_token(session, token)
    _set_cookie(response, new_token)
    return _access_token(await preference_service.get_user(session, user_id))


@router.post("/logout")
async def logout(
    session: SessionDep,
    response: Response,
    token: Annotated[str | None, Cookie(alias=COOKIE)] = None,
) -> MessageResponse:
    if token:
        await auth_service.revoke_refresh_token(session, token)
    response.delete_cookie(COOKIE, path=COOKIE_PATH)
    return MessageResponse(message="Signed out.")


@router.post("/password/forgot", status_code=202)
async def forgot_password(
    body: EmailRequest, session: SessionDep, tasks: BackgroundTasks
) -> MessageResponse:
    user = await auth_service.get_by_email(session, body.email)
    if user and user.email_verified:
        await _email_otp(session, tasks, body.email, "reset_password", "reset your password")
    else:
        await rate_limit.enforce("3/15minutes", "otp", "reset_password", body.email)
    return MessageResponse(message="If that account exists, a code has been sent.")


@router.post("/password/reset")
async def reset_password(body: PasswordResetRequest, session: SessionDep) -> MessageResponse:
    await rate_limit.enforce("10/15minutes", "reset", body.email)
    user = await auth_service.get_by_email(session, body.email)
    if user is None or not await auth_service.verify_otp(
        session, body.email, "reset_password", body.otp
    ):
        raise AppError(auth_service.INVALID_OTP)
    user.password_hash = await auth_service.hash_password(body.new_password)
    await session.commit()
    await auth_service.revoke_all_refresh_tokens(session, user.id)
    return MessageResponse(message="Password changed. Please sign in.")


@router.post("/phone/start", status_code=202)
async def start_phone_link(
    body: PhoneRequest, user: CurrentUser, session: SessionDep
) -> MessageResponse:
    await rate_limit.enforce("5/day", "phone-link", str(user.id))
    phone = auth_service.normalize_phone(body.phone)
    if not get_settings().whatsapp_enabled:
        raise AppError("WhatsApp is not configured.", 503)
    code = await auth_service.issue_otp(session, phone, f"link:{user.id}")
    template = get_settings().whatsapp_otp_template
    await sender.send_template(phone, template, [code], otp=code)
    return MessageResponse(message="We sent a code on WhatsApp.")


@router.post("/phone/verify")
async def verify_phone_link(
    body: PhoneVerifyRequest, user: CurrentUser, session: SessionDep
) -> MessageResponse:
    phone = auth_service.normalize_phone(body.phone)
    if not await auth_service.verify_otp(session, phone, f"link:{user.id}", body.otp):
        raise AppError(auth_service.INVALID_OTP)
    user.phone = phone
    session.add(ConsentRecord(user_id=user.id, purpose="whatsapp_messages", channel="web"))
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise AppError("This number is linked to another account.", 409) from exc
    return MessageResponse(message="WhatsApp number linked.")


@me_router.get("")
async def read_me(user: CurrentUser) -> UserOut:
    return preference_service.to_user_out(user)


@me_router.patch("/preferences")
async def update_my_preferences(
    body: PreferenceUpdate, user: CurrentUser, session: SessionDep
) -> PreferenceOut:
    preference = await preference_service.update_preferences(session, user.id, body)
    return PreferenceOut.model_validate(preference)


@me_router.delete("")
async def delete_me(
    body: DeleteAccountRequest, user: CurrentUser, session: SessionDep, response: Response
) -> MessageResponse:
    await rate_limit.enforce("5/15minutes", "delete", str(user.id))
    if not await auth_service.verify_password(user.password_hash, body.password):
        raise AppError("Incorrect password.", 403)
    await auth_service.delete_user(session, user)
    response.delete_cookie(COOKIE, path=COOKIE_PATH)
    return MessageResponse(message="Your account and data have been deleted.")

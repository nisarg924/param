import re
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from app.config import Settings
from app.database import Base, utcnow
from app.models import OtpCode, RefreshToken, User
from app.services import auth_service

EMAIL = "new@example.com"
PASSWORD = "a-good-password"


def code_from(outbox):
    return re.search(r"\b\d{6}\b", outbox[-1][1]).group()


async def register(client, password=PASSWORD, **overrides):
    body = {"name": "New", "email": EMAIL, "password": password, "consent": True}
    return await client.post("/api/auth/register", json=body | overrides)


async def test_signup_verify_login_refresh_logout(client, outbox, session):
    assert (await register(client)).status_code == 202
    code = code_from(outbox)
    stored = await session.scalar(select(User.password_hash))
    assert stored.startswith("$argon2id$")
    assert code not in await session.scalar(select(OtpCode.code_hash))

    login = {"email": EMAIL, "password": PASSWORD}
    assert (await client.post("/api/auth/login", json=login)).status_code == 403
    verified = await client.post("/api/auth/verify-email", json=login | {"otp": code})
    assert verified.status_code == 200
    cookie = verified.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie

    token = (await client.post("/api/auth/refresh")).json()["access_token"]
    me = await client.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    assert me.json()["email"] == EMAIL
    await client.post("/api/auth/logout")
    assert (await client.post("/api/auth/refresh")).status_code == 401


async def test_consent_is_required(client, outbox):
    assert (await register(client, consent=False)).status_code == 422


async def test_registration_does_not_reveal_existing_accounts(client, outbox, user):
    fresh = await register(client)
    existing = await register(client, email=user.email)
    assert (fresh.status_code, fresh.json()) == (existing.status_code, existing.json())
    assert not re.search(r"\b\d{6}\b", outbox[-1][1])


async def test_pre_registered_password_cannot_take_over_account(client, outbox):
    """The victim's code must not activate an account holding the attacker's password."""
    await register(client, password="victim-password")
    await register(client, password="attacker-password")
    body = {"email": EMAIL, "password": "victim-password", "otp": code_from(outbox)}
    assert (await client.post("/api/auth/verify-email", json=body)).status_code == 401


async def test_otp_attempts_are_limited(session):
    code = await auth_service.issue_otp(session, EMAIL, "x")
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert not await auth_service.verify_otp(session, EMAIL, "x", wrong)
    assert not await auth_service.verify_otp(session, EMAIL, "x", code)


async def test_otp_is_single_use_and_expires(session):
    code = await auth_service.issue_otp(session, EMAIL, "x")
    assert not await auth_service.verify_otp(session, EMAIL, "other-purpose", code)
    assert await auth_service.verify_otp(session, EMAIL, "x", code)
    assert not await auth_service.verify_otp(session, EMAIL, "x", code)
    code = await auth_service.issue_otp(session, EMAIL, "x")
    await session.execute(update(OtpCode).values(expires_at=utcnow() - timedelta(seconds=1)))
    await session.commit()
    assert not await auth_service.verify_otp(session, EMAIL, "x", code)


async def test_replayed_refresh_token_revokes_every_session(client, session, user):
    old = await auth_service.issue_refresh_token(session, user.id)
    _, new = await auth_service.rotate_refresh_token(session, old)
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.revoked_at.is_not(None))
        .values(revoked_at=utcnow() - timedelta(minutes=1))
    )
    await session.commit()
    for token in (old, new):
        with pytest.raises(auth_service.AppError):
            await auth_service.rotate_refresh_token(session, token)


async def test_password_reset_signs_out_other_sessions(client, outbox, session, user):
    email, old = user.email, await auth_service.issue_refresh_token(session, user.id)
    await client.post("/api/auth/password/forgot", json={"email": email})
    body = {"email": email, "otp": code_from(outbox), "new_password": "brand-new-password"}
    assert (await client.post("/api/auth/password/reset", json=body)).status_code == 200
    with pytest.raises(auth_service.AppError):
        await auth_service.rotate_refresh_token(session, old)
    await session.rollback()
    login = {"email": email, "password": "brand-new-password"}
    assert (await client.post("/api/auth/login", json=login)).status_code == 200


async def test_login_is_rate_limited(client, user):
    body = {"email": user.email, "password": "wrong"}
    codes = [(await client.post("/api/auth/login", json=body)).status_code for _ in range(11)]
    assert codes[0] == 401 and codes[-1] == 429


async def test_delete_account_erases_all_user_rows(client, session, user, headers, job):
    await client.put(f"/api/jobs/{job.id}/saved", headers=headers)
    await client.post(f"/api/jobs/{job.id}/application", headers=headers)
    await auth_service.issue_refresh_token(session, user.id)
    wrong = await client.request("DELETE", "/api/me", json={"password": "no"}, headers=headers)
    assert wrong.status_code == 403
    body = {"password": "correct-horse-1"}
    ok = await client.request("DELETE", "/api/me", json=body, headers=headers)
    assert ok.status_code == 200
    for table in Base.metadata.sorted_tables:
        if table.name == "users" or "user_id" in table.columns:
            assert await session.scalar(select(func.count()).select_from(table)) == 0, table.name


@pytest.mark.parametrize("path", ["/api/me", "/api/jobs", "/api/chat/history", "/api/applications"])
async def test_routes_require_authentication(client, path):
    assert (await client.get(path)).status_code == 401


async def test_linking_phone_needs_the_code(client, session, user, headers, monkeypatch):
    codes = []

    async def fake_template(phone, name, body, otp=None):
        codes.append(otp)

    monkeypatch.setattr("app.whatsapp.sender.send_template", fake_template)
    phone = {"phone": "+919876543210"}
    started = await client.post("/api/auth/phone/start", json=phone, headers=headers)
    assert started.status_code == 202
    wrong = "000000" if codes[0] != "000000" else "111111"
    url = "/api/auth/phone/verify"
    assert (await client.post(url, json=phone | {"otp": wrong}, headers=headers)).status_code == 400
    ok = await client.post(url, json=phone | {"otp": codes[0]}, headers=headers)
    assert ok.status_code == 200
    assert await session.scalar(select(User.phone)) == "+919876543210"


def test_production_refuses_insecure_configuration(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "short")
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(app_env="production")

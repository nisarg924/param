from datetime import timedelta

from sqlalchemy import select, update

from app.config import get_settings
from app.database import utcnow
from app.logging_config import configure_sentry, redact
from app.models import OtpCode, User
from app.services import alert_service, auth_service
from app.whatsapp import sender


async def subscribe(session, user):
    user.preference.alert_frequency = "daily"
    await session.commit()


async def test_alerts_send_each_job_once(session, user, job, outbox):
    assert await alert_service.send_alerts("daily") == 0
    await subscribe(session, user)
    assert await alert_service.send_alerts("weekly") == 0
    assert await alert_service.send_alerts("daily") == 1
    assert job.apply_url in outbox[0][1] and "Source: Test" in outbox[0][1]
    assert await alert_service.send_alerts("daily") == 0


async def test_whatsapp_uses_template_outside_24h_window(
    session, user, job, outbox, whatsapp_outbox, monkeypatch
):
    templates = []

    async def fake_template(phone, name, body, otp=None):
        templates.append((name, body))

    monkeypatch.setattr(sender, "send_template", fake_template)
    user.phone, user.last_whatsapp_at = "+919876543210", utcnow() - timedelta(hours=25)
    await subscribe(session, user)
    await alert_service.send_alerts("daily")
    assert templates == [("param_job_alert", ["Asha", "1"])]
    assert not outbox and not whatsapp_outbox


async def test_whatsapp_text_inside_window(session, user, job, outbox, whatsapp_outbox):
    user.phone, user.last_whatsapp_at = "+919876543210", utcnow()
    await subscribe(session, user)
    await alert_service.send_alerts("daily")
    assert len(whatsapp_outbox) == 1 and not outbox


async def test_purge(session, user):
    await auth_service.issue_otp(session, "x@example.com", "x")
    await session.execute(update(OtpCode).values(expires_at=utcnow() - timedelta(days=1)))
    await auth_service.register(session, "Old", "old@example.com", "long-password")
    await session.execute(
        update(User)
        .where(User.email == "old@example.com")
        .values(created_at=utcnow() - timedelta(days=8))
    )
    await session.commit()
    await alert_service.purge_expired()
    assert await session.scalar(select(OtpCode.id)) is None
    assert list(await session.scalars(select(User.email))) == [user.email]


def test_logs_are_redacted():
    line = redact("user a@b.com +919876543210 password=hunter2 otp: 123456")
    for secret in ("a@b.com", "9876543210", "hunter2", "123456"):
        assert secret not in line


def test_sentry_collects_no_personal_data():
    import sentry_sdk

    dsn = "https://public@example.com/1"
    configure_sentry(get_settings().model_copy(update={"sentry_dsn": _secret(dsn)}))
    try:
        collected = sentry_sdk.get_client().options["data_collection"]
        assert not collected["user_info"] and not collected["stack_frame_variables"]
        assert not any(collected["gen_ai"].values())
    finally:
        sentry_sdk.get_client().close(timeout=0)
        sentry_sdk.init()


def _secret(value):
    from pydantic import SecretStr

    return SecretStr(value)

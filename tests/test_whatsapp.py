import hashlib
import hmac
import json
import re

import httpx
import pytest
import respx
from langchain_core.messages import AIMessage
from sqlalchemy import select

from app.errors import AppError
from app.models import User
from app.services import auth_service
from app.whatsapp import sender
from app.whatsapp.payload import InboundMessage
from app.whatsapp.processor import process_message
from tests.conftest import tool_call

PHONE = "+919876543210"
counter = iter(range(10_000))


async def say(text, phone=PHONE):
    await process_message(InboundMessage(id=f"wamid.{next(counter)}", phone=phone, text=text))


def payload(text="hi", phone_number_id="1000", message_id="wamid.x"):
    message = {"id": message_id, "from": PHONE[1:], "type": "text", "text": {"body": text}}
    value = {"metadata": {"phone_number_id": phone_number_id}, "messages": [message]}
    return json.dumps({"entry": [{"changes": [{"field": "messages", "value": value}]}]}).encode()


def signed(body, secret="app-secret"):
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return {"X-Hub-Signature-256": f"sha256={digest}", "Content-Type": "application/json"}


async def post(client, body, **kwargs):
    return await client.post("/whatsapp/webhook", content=body, headers=signed(body, **kwargs))


async def test_subscription_verification(client):
    params = {"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"}
    ok = await client.get("/whatsapp/webhook", params=params)
    assert (ok.status_code, ok.text) == (200, "42")
    bad = await client.get("/whatsapp/webhook", params=params | {"hub.verify_token": "x"})
    assert bad.status_code == 403


async def test_bad_signature_is_rejected(client, whatsapp_outbox):
    assert (await post(client, payload(), secret="wrong")).status_code == 403
    assert (await client.post("/whatsapp/webhook", content=payload())).status_code == 403
    assert whatsapp_outbox == []


async def test_duplicate_deliveries_are_processed_once(client, whatsapp_outbox):
    for _ in range(2):
        assert (await post(client, payload())).status_code == 200
    assert len(whatsapp_outbox) == 1


async def test_other_numbers_and_junk_are_ignored(client, whatsapp_outbox):
    await post(client, payload(phone_number_id="9999"))
    for junk in (b"[]", b"not json", b'{"entry": [{"changes": [{"value": null}]}]}'):
        assert (await post(client, junk)).status_code == 200
    assert whatsapp_outbox == []


async def onboard_to_code(outbox, email):
    for text in ("hi", "agree", "Asha", email):
        await say(text)
    return re.search(r"\b\d{6}\b", outbox[-1][1]).group()


async def test_full_onboarding(session, outbox, whatsapp_outbox):
    await say("hi")
    assert "AGREE" in whatsapp_outbox[-1][1]
    assert await session.scalar(select(User)) is None
    for text in ("agree", "Asha", "ASHA@Example.com"):
        await say(text)
    await say("not-the-code")
    assert await session.scalar(select(User)) is None
    await say(re.search(r"\b\d{6}\b", outbox[-1][1]).group())
    answers = ["Pune", "skip", "SQL, Python", "two", "2", "Data Analyst", "6,00,000", "full time"]
    for text in [*answers, "private"]:
        await say(text)
    assert "all set" in whatsapp_outbox[-1][1]
    user = await session.scalar(select(User))
    assert (user.phone, user.email, user.email_verified) == (PHONE, "asha@example.com", True)
    preference = user.preference
    assert preference.skills == ["SQL", "Python"] and preference.min_salary == 600_000
    assert preference.experience_years == 2 and preference.education is None


async def test_onboarding_links_existing_account(session, user, outbox, whatsapp_outbox, script):
    await say(await onboard_to_code(outbox, user.email))
    assert "linked" in whatsapp_outbox[-1][1]
    assert len(list(await session.scalars(select(User)))) == 1
    script(AIMessage("Hello again"))
    await say("hi")
    assert whatsapp_outbox[-1] == (PHONE, "Hello again")


async def test_linking_discards_unverified_password(session, outbox, whatsapp_outbox):
    await auth_service.register(session, "Mallory", "asha@example.com", "attacker-password")
    await say(await onboard_to_code(outbox, "asha@example.com"))
    session.expire_all()
    assert await session.scalar(select(User.password_hash)) is None


@pytest.fixture
async def linked_user(session, user):
    user.phone = PHONE
    await session.commit()
    return user


async def test_confirmation_uses_buttons(linked_user, whatsapp_outbox, script, session):
    script(tool_call("update_user_preferences", changes={"sector": "government"}), AIMessage("Ok"))
    await say("only government jobs")
    assert whatsapp_outbox[-1][1] == "BUTTONS:Yes,No"
    await say("Yes")
    await session.refresh(linked_user.preference)
    assert linked_user.preference.sector == "government"


async def test_delete_account_needs_confirmation(linked_user, whatsapp_outbox, session):
    await say("delete account")
    assert await session.scalar(select(User.id)) is not None
    await say("no")
    await say("delete account")
    await say("yes")
    assert await session.scalar(select(User.id)) is None
    assert "deleted" in whatsapp_outbox[-1][1]


async def test_media_gets_a_helpful_reply(whatsapp_outbox):
    await say(None)
    assert "only read text" in whatsapp_outbox[-1][1]


@respx.mock
async def test_sender_calls_cloud_api():
    route = respx.post(re.compile(r"https://graph\.facebook\.com/v[\d.]+/1000/messages"))
    route.mock(return_value=httpx.Response(200, json={}))
    await sender.send_text(PHONE, "x" * 4500)
    assert route.call_count == 2
    request = route.calls[0].request
    assert request.headers["Authorization"] == "Bearer test-token"
    assert json.loads(request.content)["to"] == PHONE[1:]
    route.mock(return_value=httpx.Response(401))
    with pytest.raises(AppError):
        await sender.send_text(PHONE, "x")

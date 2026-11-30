"""Handles one inbound WhatsApp message end to end."""

import logging

from sqlalchemy.exc import IntegrityError

from app import rate_limit
from app.database import session_factory, utcnow
from app.errors import AppError
from app.models import OnboardingSession, ProcessedWebhook
from app.schemas.chat import ChatReply
from app.schemas.preference import PreferenceUpdate
from app.services import action_service, auth_service, chat_service, preference_service
from app.whatsapp import onboarding, sender
from app.whatsapp.payload import InboundMessage

logger = logging.getLogger(__name__)
CHANNEL = "whatsapp"
MAX_INPUT = 2000
TEXT_ONLY = "I can only read text messages for now. Please type your question."
OOPS = "Sorry, something went wrong on my side. Please try again in a minute."


async def _claim(message_id: str) -> bool:
    """False if this delivery was already handled (Meta retries)."""
    async with session_factory() as session:
        session.add(ProcessedWebhook(message_id=message_id))
        try:
            await session.commit()
        except IntegrityError:
            return False
    return True


async def _reply_to(phone: str, text: str) -> ChatReply:
    async with session_factory() as session:
        user = await auth_service.get_by_phone(session, phone)
        if user:
            user.last_whatsapp_at = utcnow()
            await session.commit()
            command = text.upper()
            if command == "STOP":
                await preference_service.update_preferences(
                    session, user.id, PreferenceUpdate(alert_frequency="none")
                )
                return ChatReply(reply="Job alerts are off. You can still message me anytime.")
            if command == "DELETE ACCOUNT":
                await action_service.take(session, user.id, CHANNEL)
                summary = "This permanently deletes your account and all data."
                await action_service.propose(
                    session, user.id, CHANNEL, "delete_account", {}, summary
                )
                return ChatReply(
                    reply=f"{summary} Reply YES to confirm or NO to cancel.",
                    needs_confirmation=True,
                )
        pending = await action_service.peek(session, user.id, CHANNEL) if user else None
        onboarding_active = await session.get(OnboardingSession, phone) is not None
        if user is None or (onboarding_active and pending is None):
            return ChatReply(reply=await onboarding.handle(session, phone, text, user))
        user_id = user.id
    return await chat_service.get_reply(user_id, CHANNEL, text)


async def process_message(message: InboundMessage) -> None:
    if not await _claim(message.id):
        return
    if not await rate_limit.try_acquire("20/minute", "whatsapp", message.phone):
        return  # drop silently: replying would amplify a flood
    try:
        text = (message.text or "").strip()[:MAX_INPUT]
        try:
            reply = await _reply_to(message.phone, text) if text else ChatReply(reply=TEXT_ONLY)
        except AppError as exc:
            reply = ChatReply(reply=exc.message)
        except Exception:
            logger.exception("WhatsApp processing failed")
            reply = ChatReply(reply=OOPS)
        await sender.send_text(message.phone, reply.reply)
        if reply.needs_confirmation:
            await sender.send_buttons(message.phone, "Shall I go ahead?", ["Yes", "No"])
    except AppError as exc:
        logger.error("WhatsApp reply not delivered: %s", exc.message)

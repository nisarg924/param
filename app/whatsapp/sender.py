"""Minimal client for Meta's WhatsApp Cloud API."""

import logging
from typing import Any

import httpx

from app.config import get_settings
from app.errors import AppError

logger = logging.getLogger(__name__)
MAX_TEXT = 4000


async def _post(phone: str, payload: dict[str, Any]) -> None:
    settings = get_settings()
    if not (settings.whatsapp_access_token and settings.whatsapp_phone_number_id):
        raise AppError("WhatsApp is not configured.", 503)
    url = (
        f"https://graph.facebook.com/{settings.whatsapp_graph_version}"
        f"/{settings.whatsapp_phone_number_id}/messages"
    )
    token = settings.whatsapp_access_token.get_secret_value()
    body = {"messaging_product": "whatsapp", "to": phone.lstrip("+"), **payload}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                url, json=body, headers={"Authorization": f"Bearer {token}"}
            )
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        logger.error("WhatsApp send failed: HTTP %s", exc.response.status_code)
        raise AppError("WhatsApp message could not be delivered.", 503) from exc
    except httpx.HTTPError as exc:
        logger.error("WhatsApp send failed: %s", type(exc).__name__)
        raise AppError("WhatsApp message could not be delivered.", 503) from exc


async def send_text(phone: str, text: str) -> None:
    for start in range(0, len(text), MAX_TEXT):
        await _post(phone, {"type": "text", "text": {"body": text[start : start + MAX_TEXT]}})


async def send_buttons(phone: str, text: str, buttons: list[str]) -> None:
    """Up to three quick-reply buttons; the button title comes back as the user's message."""
    await _post(
        phone,
        {
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": text[:1024]},
                "action": {
                    "buttons": [
                        {"type": "reply", "reply": {"id": title.lower(), "title": title}}
                        for title in buttons
                    ]
                },
            },
        },
    )


def _text_parameters(values: list[str]) -> list[dict[str, str]]:
    return [{"type": "text", "text": value} for value in values]


async def send_template(phone: str, name: str, body: list[str], otp: str | None = None) -> None:
    components: list[dict[str, Any]] = [{"type": "body", "parameters": _text_parameters(body)}]
    if otp:  # Meta authentication templates repeat the code in their copy-code button
        components.append(
            {
                "type": "button",
                "sub_type": "url",
                "index": "0",
                "parameters": _text_parameters([otp]),
            }
        )
    language = {"code": get_settings().whatsapp_template_language}
    await _post(
        phone,
        {
            "type": "template",
            "template": {"name": name, "language": language, "components": components},
        },
    )

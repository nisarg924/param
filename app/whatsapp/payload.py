"""Turns Meta's nested webhook payload into flat messages."""

from typing import Any

from pydantic import BaseModel


class InboundMessage(BaseModel):
    id: str
    phone: str  # E.164
    text: str | None  # None: unsupported type (image, audio, ...)


def _text(message: dict[str, Any]) -> str | None:
    match message.get("type"):
        case "text":
            return message["text"]["body"]
        case "interactive":
            interactive = message["interactive"]
            reply = interactive.get("button_reply") or interactive.get("list_reply") or {}
            return reply.get("title")
        case "button":
            return message["button"]["text"]
    return None


def parse_messages(payload: dict[str, Any], phone_number_id: str | None) -> list[InboundMessage]:
    """Status updates and messages for other business numbers are ignored."""
    messages = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            if value.get("metadata", {}).get("phone_number_id") != phone_number_id:
                continue
            for raw in value.get("messages", []):
                messages.append(
                    InboundMessage(id=raw["id"], phone=f"+{raw['from']}", text=_text(raw))
                )
    return messages

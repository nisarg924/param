import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class AgentContext:
    """Trusted per-request data. Injected into tools and never visible to the LLM."""

    user_id: uuid.UUID
    name: str
    channel: str

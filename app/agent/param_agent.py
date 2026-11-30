"""Builds the single Param agent used by every channel."""

from functools import lru_cache
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, ModelFallbackMiddleware
from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel

from app.agent.context import AgentContext
from app.agent.middleware import guard_tool_call, param_prompt
from app.config import get_settings
from app.tools import ALL_TOOLS


def build_agent(model: BaseChatModel, fallbacks: list[BaseChatModel] | None = None) -> Any:
    middleware: list[Any] = [
        param_prompt,
        guard_tool_call,
        ModelCallLimitMiddleware(run_limit=get_settings().agent_max_model_calls),
    ]
    if fallbacks:
        middleware.append(ModelFallbackMiddleware(*fallbacks))
    return create_agent(
        model=model,
        tools=ALL_TOOLS,
        context_schema=AgentContext,
        middleware=middleware,
        name="param",
    )


@lru_cache
def get_agent() -> Any:
    settings = get_settings()

    fallbacks = [n.strip() for n in settings.llm_fallback_models.split(",") if n.strip()]
    names = [settings.llm_model, *fallbacks]
    # Fail over at once instead of retrying a busy model; only the last model retries.
    models = [
        init_chat_model(
            name,
            max_tokens=settings.llm_max_tokens,
            timeout=settings.llm_timeout_seconds,
            max_retries=2 if i == len(names) - 1 else 0,
        )
        for i, name in enumerate(names)
    ]
    return build_agent(models[0], models[1:])

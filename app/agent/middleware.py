import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import (
    ModelRequest,
    ToolCallRequest,
    dynamic_prompt,
    wrap_tool_call,
)
from langchain_core.messages import ToolMessage
from langgraph.errors import GraphBubbleUp

from app.agent.context import AgentContext
from app.agent.prompts import SYSTEM_PROMPT
from app.errors import AppError
from app.services.job_service import today

logger = logging.getLogger(__name__)


@dynamic_prompt
def param_prompt(request: ModelRequest[AgentContext]) -> str:
    context = request.runtime.context
    return SYSTEM_PROMPT.format(
        today=today().isoformat(), name=context.name, channel=context.channel
    )


@wrap_tool_call
async def guard_tool_call(
    request: ToolCallRequest, handler: Callable[[ToolCallRequest], Awaitable[Any]]
) -> Any:
    """Log tool use by argument name only (no values), and keep failures inside the conversation."""
    name, started = request.tool_call["name"], time.perf_counter()
    status = "ok"
    try:
        return await handler(request)
    except GraphBubbleUp:
        raise
    except AppError as exc:
        status, error = "rejected", exc.message
    except Exception as exc:
        status, error = "failed", "This tool is temporarily unavailable."
        logger.error("Tool %s raised %s", name, type(exc).__name__, exc_info=True)
    finally:
        elapsed = (time.perf_counter() - started) * 1000
        logger.info("tool=%s args=%s ms=%.0f", name, sorted(request.tool_call["args"]), elapsed)
    logger.info("tool=%s status=%s", name, status)
    return ToolMessage(
        content=json.dumps({"error": error}),
        tool_call_id=request.tool_call["id"] or "",
        name=name,
        status="error",
    )

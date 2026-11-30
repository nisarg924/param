"""Celery entry points. Business logic stays in services."""

import asyncio
from collections.abc import Coroutine
from functools import lru_cache
from typing import Any

from app.services import alert_service
from app.whatsapp.payload import InboundMessage
from app.whatsapp.processor import process_message
from app.worker.celery_app import celery_app


@lru_cache
def _runner() -> asyncio.Runner:
    """One event loop per worker process: pooled DB and LLM connections are bound to it."""
    return asyncio.Runner()


def _run(coroutine: Coroutine[Any, Any, Any]) -> None:
    _runner().run(coroutine)


@celery_app.task(name="param.process_whatsapp_message")
def process_whatsapp_message(message: dict[str, Any]) -> None:
    _run(process_message(InboundMessage.model_validate(message)))


@celery_app.task(name="param.send_alerts", time_limit=3600)
def send_alerts(frequency: str) -> None:
    _run(alert_service.send_alerts(frequency))


@celery_app.task(name="param.purge_expired")
def purge_expired() -> None:
    _run(alert_service.purge_expired())

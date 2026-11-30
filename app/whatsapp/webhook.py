import logging
from json import JSONDecodeError

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse

from app.config import get_settings
from app.whatsapp.payload import InboundMessage, parse_messages
from app.whatsapp.processor import process_message
from app.whatsapp.security import verify_meta_signature, verify_subscription_token

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])


async def enqueue(message: InboundMessage, tasks: BackgroundTasks) -> None:
    if get_settings().redis_url:
        from app.worker.tasks import process_whatsapp_message

        await run_in_threadpool(process_whatsapp_message.delay, message.model_dump())
    else:
        tasks.add_task(process_message, message)


@router.get("/webhook")
async def verify(request: Request) -> PlainTextResponse:
    params = request.query_params
    if params.get("hub.mode") == "subscribe" and verify_subscription_token(
        params.get("hub.verify_token", "")
    ):
        return PlainTextResponse(params.get("hub.challenge", ""))
    raise HTTPException(status_code=403)


@router.post("/webhook")
async def receive(request: Request, tasks: BackgroundTasks) -> dict[str, str]:
    body = await request.body()
    if not verify_meta_signature(body, request.headers.get("X-Hub-Signature-256", "")):
        raise HTTPException(status_code=403)
    try:
        messages = parse_messages(await request.json(), get_settings().whatsapp_phone_number_id)
    except (JSONDecodeError, KeyError, TypeError, AttributeError, ValueError):
        # Acknowledge, or Meta keeps retrying a payload that can never succeed.
        logger.warning("Ignored a malformed WhatsApp payload")
        return {"status": "ignored"}
    for message in messages:
        await enqueue(message, tasks)
    return {"status": "received"}

from celery import Celery
from celery.schedules import crontab
from celery.signals import setup_logging

from app.config import get_settings
from app.logging_config import configure_logging, configure_sentry

settings = get_settings()
configure_sentry(settings)

celery_app = Celery("param", broker=settings.redis_url, include=["app.worker.tasks"])
celery_app.conf.update(
    task_ignore_result=True,
    task_serializer="json",
    accept_content=["json"],
    task_time_limit=300,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    timezone="Asia/Kolkata",
    beat_schedule={
        "daily-alerts": {
            "task": "param.send_alerts",
            "schedule": crontab(hour=8, minute=0),
            "args": ["daily"],
        },
        "weekly-alerts": {
            "task": "param.send_alerts",
            "schedule": crontab(hour=8, minute=30, day_of_week="mon"),
            "args": ["weekly"],
        },
        "purge-expired": {"task": "param.purge_expired", "schedule": crontab(hour=3, minute=0)},
    },
)


@setup_logging.connect
def _setup_logging(**_kwargs: object) -> None:
    configure_logging(settings.log_level)

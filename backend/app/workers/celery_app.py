
from urllib.parse import urlsplit, urlunsplit

from celery import Celery

from app.core.config import settings


def redis_database_url(database_number: int) -> str:
    """Build a Redis URL using a dedicated logical database."""

    parsed_url = urlsplit(settings.redis_url)

    return urlunsplit(
        parsed_url._replace(path=f"/{database_number}")
    )


celery_app = Celery(
    "repomind",
    broker=redis_database_url(2),
    backend=redis_database_url(3),
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
)

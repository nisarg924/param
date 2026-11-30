from app.config import get_settings
from app.connectors.adzuna import AdzunaConnector
from app.connectors.base import JobConnector


def get_connectors() -> list[JobConnector]:
    settings = get_settings()
    connectors: list[JobConnector] = []
    if settings.adzuna_app_id and settings.adzuna_app_key:
        connectors.append(
            AdzunaConnector(settings.adzuna_app_id, settings.adzuna_app_key.get_secret_value())
        )
    return connectors

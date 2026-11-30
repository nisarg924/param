from typing import Protocol

from app.schemas.job import JobIn, JobQuery


class JobConnector(Protocol):
    """An official job API. Implement this and add it to `app.connectors.registry`."""

    source: str
    sector: str

    async def fetch(self, query: JobQuery) -> list[JobIn]: ...

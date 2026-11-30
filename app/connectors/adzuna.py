"""Adzuna's official job-search API (https://developer.adzuna.com), India index."""

import logging
from typing import Any

import httpx
from pydantic import ValidationError

from app.schemas.job import JobIn, JobQuery

logger = logging.getLogger(__name__)
URL = "https://api.adzuna.com/v1/api/jobs/in/search/1"
CONTRACT_TIMES = {"full_time": "full_time", "part_time": "part_time"}


class AdzunaConnector:
    source = "adzuna"
    sector = "private"

    def __init__(self, app_id: str, app_key: str) -> None:
        self._credentials = {"app_id": app_id, "app_key": app_key}

    async def fetch(self, query: JobQuery) -> list[JobIn]:
        params: dict[str, Any] = {**self._credentials, "results_per_page": 25}
        if query.query:
            params["what"] = query.query
        if query.location:
            params["where"] = query.location
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(URL, params=params)
            response.raise_for_status()
        return [job for raw in response.json().get("results", []) if (job := self._parse(raw))]

    @staticmethod
    def _parse(raw: dict[str, Any]) -> JobIn | None:
        # Predicted salaries are Adzuna's estimate, not the employer's offer.
        predicted = str(raw.get("salary_is_predicted", "0")) == "1"
        try:
            return JobIn(
                external_id=str(raw["id"]),
                title=raw["title"],
                organization=raw.get("company", {}).get("display_name") or "Not disclosed",
                sector="private",
                location=raw.get("location", {}).get("display_name") or "India",
                remote="remote" in raw["title"].lower(),
                job_type=CONTRACT_TIMES.get(raw.get("contract_time", ""), "any"),
                description=raw.get("description", ""),
                salary_min=None if predicted else _as_int(raw.get("salary_min")),
                salary_max=None if predicted else _as_int(raw.get("salary_max")),
                apply_url=raw["redirect_url"],
                attribution="Jobs by Adzuna (third-party aggregator)",
            )
        except (KeyError, ValidationError):
            logger.warning("Skipped a malformed Adzuna result")
            return None


def _as_int(value: float | None) -> int | None:
    return int(value) if value is not None else None

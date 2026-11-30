from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Sector = Literal["government", "private", "any"]
JobType = Literal["full_time", "part_time", "contract", "internship", "any"]
AlertFrequency = Literal["none", "daily", "weekly"]


class PreferenceUpdate(BaseModel):
    """Partial update; only supplied fields change."""

    model_config = ConfigDict(extra="forbid")

    location: str | None = Field(default=None, max_length=120)
    education: str | None = Field(default=None, max_length=200, description="e.g. B.Tech CSE")
    skills: list[ShortText] | None = Field(default=None, max_length=30)
    experience_years: int | None = Field(default=None, ge=0, le=60)
    preferred_roles: list[ShortText] | None = Field(default=None, max_length=10)
    min_salary: int | None = Field(
        default=None, ge=0, le=1_000_000_000, description="Minimum salary in INR per year"
    )
    job_type: JobType | None = None
    sector: Sector | None = None
    remote: bool | None = None
    alert_frequency: AlertFrequency | None = None


class PreferenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    location: str | None
    education: str | None
    skills: list[str]
    experience_years: int | None
    preferred_roles: list[str]
    min_salary: int | None
    job_type: JobType
    sector: Sector
    remote: bool
    alert_frequency: AlertFrequency

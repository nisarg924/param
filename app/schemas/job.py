import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, AnyHttpUrl, BaseModel, ConfigDict, Field

from app.schemas.preference import JobType, Sector

HttpUrl = Annotated[str, AfterValidator(lambda v: str(AnyHttpUrl(v)))]


class JobIn(BaseModel):
    """Normalized job produced by every connector and by curated imports."""

    external_id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=300)
    organization: str = Field(max_length=200)
    sector: Literal["government", "private"]
    location: str = Field(max_length=200)
    remote: bool = False
    job_type: JobType = "any"
    description: str = Field(default="", max_length=20_000)
    education: str | None = Field(default=None, max_length=200)
    skills: list[str] = []
    min_experience_years: int | None = Field(default=None, ge=0)
    salary_min: int | None = None
    salary_max: int | None = None
    deadline: date | None = None
    apply_url: HttpUrl = Field(max_length=2000)
    attribution: str = Field(max_length=200)
    is_sample: bool = False


class JobQuery(BaseModel):
    query: str = Field(default="", max_length=200)
    location: str | None = Field(default=None, max_length=120)
    experience_years: int | None = Field(default=None, ge=0, le=60)
    sector: Sector = "any"
    job_type: JobType = "any"
    remote: bool = False
    min_salary: int | None = Field(default=None, ge=0)
    limit: int = Field(default=10, ge=1, le=50)


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    organization: str
    sector: str
    location: str
    remote: bool
    job_type: str
    education: str | None
    skills: list[str]
    min_experience_years: int | None
    salary_min: int | None
    salary_max: int | None
    deadline: date | None
    apply_url: str
    attribution: str
    is_sample: bool


class JobDetail(JobOut):
    description: str


class Eligibility(BaseModel):
    verdict: Literal["likely_eligible", "check_requirements", "likely_not_eligible"]
    met: list[str]
    unmet: list[str]
    unknown: list[str]
    note: str = "Indicative only. The official notification decides eligibility."


class ApplicationOut(BaseModel):
    id: uuid.UUID
    status: str
    created_at: datetime
    job: JobOut


class ApplicationUpdate(BaseModel):
    status: Literal["draft", "applied", "interview", "offer", "rejected", "withdrawn"]

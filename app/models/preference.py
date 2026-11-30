import uuid

from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Preference(Base):
    __tablename__ = "preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    location: Mapped[str | None] = mapped_column(String(120))
    education: Mapped[str | None] = mapped_column(String(200))
    skills: Mapped[list[str]] = mapped_column(JSON, default=list)
    experience_years: Mapped[int | None]
    preferred_roles: Mapped[list[str]] = mapped_column(JSON, default=list)
    min_salary: Mapped[int | None]  # INR per year
    job_type: Mapped[str] = mapped_column(String(20), default="any")
    sector: Mapped[str] = mapped_column(String(20), default="any")
    remote: Mapped[bool] = mapped_column(default=False)
    alert_frequency: Mapped[str] = mapped_column(String(10), default="none")

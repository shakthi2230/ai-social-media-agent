from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    website_url: Mapped[str] = mapped_column(String(2048), unique=True, index=True, nullable=False)
    company_name: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    industry: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    overview: Mapped[str] = mapped_column(Text, default="", nullable=False)
    services: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    products: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    problems_solved: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    process: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    technologies: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    target_audience: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    brand_tone: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    strengths: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    content_topics: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    logo_path: Mapped[str | None] = mapped_column(String(2048))
    logo_status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    logo_error: Mapped[str | None] = mapped_column(Text)
    logo_source_url: Mapped[str | None] = mapped_column(String(2048))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    @property
    def logo_url(self) -> str | None:
        if not self.logo_path:
            return None
        return f"/static/logos/{Path(self.logo_path).name}"


class Post(Base):
    __tablename__ = "posts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True, nullable=False)
    concept: Mapped[str] = mapped_column(Text, nullable=False)
    caption: Mapped[str] = mapped_column(Text, nullable=False)
    hashtags: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    image_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    image_path: Mapped[str | None] = mapped_column(String(2048))
    image_url: Mapped[str | None] = mapped_column(String(2048))
    logo_applied: Mapped[bool] = mapped_column(default=False, nullable=False)
    logo_waived: Mapped[bool] = mapped_column(default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="draft", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

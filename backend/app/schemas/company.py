from datetime import datetime

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field


class AnalyzeRequest(BaseModel):
    website_url: AnyHttpUrl = Field(description="Public company website URL")


class CompanyProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_name: str | None = None
    industry: str | None = None
    overview: str | None = None
    services: list[str] = Field(default_factory=list)
    products: list[str] = Field(default_factory=list)
    problems_solved: list[str] = Field(default_factory=list)
    process: list[str] = Field(default_factory=list)
    technologies: list[str] = Field(default_factory=list)
    target_audience: list[str] = Field(default_factory=list)
    brand_tone: str | None = None
    strengths: list[str] = Field(default_factory=list)
    content_topics: list[str] = Field(default_factory=list)


class AnalyzeResponse(BaseModel):
    success: bool = True
    company_profile: CompanyProfile


class CompanyRecord(CompanyProfile):
    id: int
    website_url: str
    logo_url: str | None = None
    logo_status: str = "pending"
    logo_error: str | None = None
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True, extra="forbid")


class CompanyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company_name: str | None = None
    industry: str | None = None
    overview: str | None = None
    services: list[str] | None = None
    products: list[str] | None = None
    problems_solved: list[str] | None = None
    process: list[str] | None = None
    technologies: list[str] | None = None
    target_audience: list[str] | None = None
    brand_tone: str | None = None
    strengths: list[str] | None = None
    content_topics: list[str] | None = None


class CompanyListResponse(BaseModel):
    companies: list[CompanyRecord]


class ResearchResult(BaseModel):
    title: str
    url: str
    snippet: str
    score: float | None = None
    source_domain: str
    published_date: str | None = None


class ResearchResponse(BaseModel):
    company_name: str
    queries: list[str]
    research_results: list[ResearchResult]
    status: str

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.database.models import Company
from app.schemas.company import AnalyzeRequest, AnalyzeResponse, CompanyListResponse, CompanyRecord, CompanyUpdate, ResearchResponse
from app.agents.research_agent import CompanyNotFoundError, research_company
from app.services.analyzer import analyze_company
from app.services.crawler import crawl_website
from app.api.company_logo import extract_logo_for_company

router = APIRouter()


@router.post("/research/{company_id}", response_model=ResearchResponse)
async def research_saved_company(company_id: int, db: Session = Depends(get_db)) -> ResearchResponse:
    try:
        return ResearchResponse.model_validate(await research_company(company_id, db))
    except CompanyNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Company not found.") from exc
    except Exception as exc:
        from app.services.tavily_service import TavilySearchError
        if isinstance(exc, TavilySearchError):
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        raise


@router.post("/company/analyze", response_model=AnalyzeResponse)
async def analyze_website(request: AnalyzeRequest, db: Session = Depends(get_db)) -> AnalyzeResponse:
    content = await crawl_website(str(request.website_url))
    profile = await analyze_company(content)
    # Only persist a validated AI profile. The unique website constraint plus
    # this lookup prevents duplicates for repeated analyses.
    url = str(request.website_url).rstrip("/")
    record = db.scalar(select(Company).where(Company.website_url == url))
    values = profile.model_dump()
    for field in ("company_name", "industry", "overview", "brand_tone"):
        values[field] = values[field] or ""
    if record is None:
        record = Company(website_url=url, **values)
        db.add(record)
    else:
        for field, value in values.items():
            setattr(record, field, value)
    try:
        db.commit()
        db.refresh(record)
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=500, detail="Company profile could not be saved.")
    # Logo extraction is best-effort so a logo-host failure never discards the
    # successfully analyzed company profile. The status is persisted for UI fallback.
    await extract_logo_for_company(record, db)
    return AnalyzeResponse(company_profile=profile)


@router.get("/company", response_model=CompanyListResponse)
def list_companies(db: Session = Depends(get_db)) -> CompanyListResponse:
    records = db.scalars(select(Company).order_by(Company.id)).all()
    return CompanyListResponse(companies=[CompanyRecord.model_validate(r) for r in records])


@router.get("/company/{company_id}", response_model=CompanyRecord)
def get_company(company_id: int, db: Session = Depends(get_db)) -> CompanyRecord:
    record = db.get(Company, company_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Company not found.")
    return CompanyRecord.model_validate(record)


@router.put("/company/{company_id}", response_model=CompanyRecord)
def update_company(company_id: int, changes: CompanyUpdate, db: Session = Depends(get_db)) -> CompanyRecord:
    record = db.get(Company, company_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Company not found.")
    for field, value in changes.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(record, field, value)
    try:
        db.commit()
        db.refresh(record)
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=500, detail="Company profile could not be updated.")
    return CompanyRecord.model_validate(record)

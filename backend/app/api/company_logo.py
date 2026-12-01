"""Automatic and manual company-logo management endpoints."""

import logging
import json
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.database.models import Company
from app.schemas.company import CompanyRecord
from app.services.logo_service import LOGO_DIR, LogoError, fetch_logo_from_website, fetch_logo_with_official_search, store_logo

logger = logging.getLogger(__name__)
router = APIRouter()
MAX_UPLOAD_BYTES = 5 * 1024 * 1024


def get_company_or_404(company_id: int, db: Session) -> Company:
    company = db.get(Company, company_id)
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found.")
    return company


@router.get("/company/{company_id}/logo")
def get_company_logo(company_id: int, db: Session = Depends(get_db)) -> dict:
    company = get_company_or_404(company_id, db)
    path = Path(company.logo_path) if company.logo_path else None
    meta_path = LOGO_DIR / f"company_{company_id}.json"
    metadata = {}
    if meta_path.is_file():
        try:
            metadata = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            metadata = {}
    return {"has_logo": bool(path and path.is_file()), "url": company.logo_url if path and path.is_file() else None,
            "method": metadata.get("method", company.logo_status), "source_url": company.logo_source_url or metadata.get("source_url")}


@router.post("/company/{company_id}/logo/refetch", response_model=CompanyRecord)
async def refetch_company_logo(company_id: int, db: Session = Depends(get_db)) -> CompanyRecord:
    return CompanyRecord.model_validate(await extract_logo_for_company(get_company_or_404(company_id, db), db, force=True))


@router.delete("/company/{company_id}/logo")
def delete_company_logo(company_id: int, db: Session = Depends(get_db)) -> dict:
    company = get_company_or_404(company_id, db)
    old = Path(company.logo_path) if company.logo_path else None
    company.logo_path = None
    company.logo_source_url = None
    company.logo_status = "pending"
    company.logo_error = None
    db.commit()
    if old:
        old.unlink(missing_ok=True)
    (LOGO_DIR / f"company_{company_id}.json").unlink(missing_ok=True)
    return {"deleted": True}


async def extract_logo_for_company(company: Company, db: Session, *, force: bool = False) -> Company:
    cached = Path(company.logo_path) if company.logo_path else None
    if not force and cached and cached.is_file():
        return company
    if not force and company.logo_status == "failed":
        return company
    try:
        try:
            asset = await fetch_logo_from_website(company.website_url, company.company_name)
        except Exception as website_error:
            logger.info("Website logo extraction failed for company_id=%s; trying verified official search", company.id)
            try:
                asset = await fetch_logo_with_official_search(company.website_url, company.company_name)
            except Exception:
                raise website_error
        path = store_logo(company.id, asset.data, source_url=asset.source_url, method=asset.method)
        company.logo_path = str(path)
        company.logo_source_url = asset.source_url
        company.logo_status = "extracted"
        company.logo_error = None
        db.commit()
        db.refresh(company)
        if cached and cached != path:
            cached.unlink(missing_ok=True)
    except Exception as exc:
        db.rollback()
        if "path" in locals() and path != cached:
            path.unlink(missing_ok=True)
        # A failed re-extraction must never erase an already working manual logo.
        if not (cached and cached.is_file()):
            company.logo_status = "failed"
            company.logo_error = str(exc)[:500] if isinstance(exc, LogoError) else "Automatic logo extraction failed. Upload the original logo manually."
            company.logo_path = None
            company.logo_source_url = None
            try:
                db.add(company)
                db.commit()
                db.refresh(company)
            except SQLAlchemyError:
                db.rollback()
        logger.info("Logo extraction failed for company_id=%s: %s", company.id, type(exc).__name__)
    return company


async def require_company_logo(company: Company, db: Session) -> Path:
    """Resolve a real logo before a branded image is generated."""
    await extract_logo_for_company(company, db, force=company.logo_status == "failed")
    path = Path(company.logo_path) if company.logo_path else None
    if company.logo_status in {"extracted", "manual"} and path and path.is_file():
        return path
    raise LogoError("No official company logo was found. Upload it in Company profile, or choose Generate without logo.")


@router.post("/company/{company_id}/logo/extract", response_model=CompanyRecord)
async def extract_company_logo(company_id: int, db: Session = Depends(get_db)) -> CompanyRecord:
    company = get_company_or_404(company_id, db)
    return CompanyRecord.model_validate(await extract_logo_for_company(company, db, force=True))


@router.post("/company/{company_id}/logo", response_model=CompanyRecord)
async def upload_company_logo(
    company_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> CompanyRecord:
    company = get_company_or_404(company_id, db)
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Logo file must be 5 MB or smaller.")
    try:
        path = store_logo(company.id, data)
    except LogoError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    old_path = Path(company.logo_path) if company.logo_path else None
    company.logo_path = str(path)
    company.logo_source_url = None
    company.logo_status = "manual"
    company.logo_error = None
    try:
        db.commit()
        db.refresh(company)
    except SQLAlchemyError as exc:
        db.rollback()
        path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Company logo could not be saved.") from exc
    if old_path and old_path != path:
        old_path.unlink(missing_ok=True)
    return CompanyRecord.model_validate(company)


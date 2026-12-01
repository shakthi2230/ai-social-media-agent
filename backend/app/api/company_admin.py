"""Company management endpoints: delete a company and its posts."""

import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.database.models import Company, Post

logger = logging.getLogger(__name__)
router = APIRouter()


@router.delete("/company/{company_id}")
def delete_company(company_id: int, db: Session = Depends(get_db)) -> dict:
    company = db.get(Company, company_id)
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found.")
    try:
        db.execute(delete(Post).where(Post.company_id == company_id))
        db.delete(company)
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Could not delete company_id=%s", company_id)
        raise HTTPException(status_code=500, detail="Company could not be deleted.")
    return {"status": "deleted", "company_id": company_id}
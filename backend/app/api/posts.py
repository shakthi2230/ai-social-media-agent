"""Instagram post draft endpoints: generate the 5 daily posts (with auto images), list, create image, approve."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.research_agent import CompanyNotFoundError
from app.api.company_logo import require_company_logo
from app.database.db import get_db
from app.database.models import Company, Post
from app.services import generation_service as generation
from app.services.generation_service import brand_name, image_history, post_to_dict, render_post_image
from app.services.tavily_service import TavilySearchError

router = APIRouter()

def get_post_or_404(post_id: int, db: Session) -> Post:
    post = db.get(Post, post_id)
    if post is None:
        raise HTTPException(status_code=404, detail="Post not found.")
    return post


@router.post("/posts/generate/{company_id}")
async def generate_posts(company_id: int, without_logo: bool = False) -> dict:
    try:
        if company_id in generation.pending_jobs:
            raise generation.AlreadyRunning()
        if without_logo:
            return await generation.run_generation(company_id, without_logo=True)
        return await generation.run_generation(company_id)
    except generation.AlreadyRunning as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CompanyNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TavilySearchError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/posts/{company_id}")
def list_posts(company_id: int, db: Session = Depends(get_db)) -> dict:
    posts = db.scalars(
        select(Post).where(Post.company_id == company_id).order_by(Post.id.desc())
    ).all()
    return {"posts": [post_to_dict(p) for p in posts]}


@router.post("/posts/{post_id}/image")
async def create_post_image(post_id: int, without_logo: bool = False, db: Session = Depends(get_db)) -> dict:
    post = get_post_or_404(post_id, db)
    company = db.get(Company, post.company_id)
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found.")
    logo_path = None if without_logo else await require_company_logo(company, db)
    async with image_history(db) as used:
        await render_post_image(post, brand_name(company), logo_path, used)
        try:
            db.commit()
            db.refresh(post)
        except SQLAlchemyError:
            db.rollback()
            raise HTTPException(status_code=500, detail="Image could not be saved.")
    return post_to_dict(post)


@router.post("/posts/{post_id}/approve")
def approve_post(post_id: int, db: Session = Depends(get_db)) -> dict:
    post = get_post_or_404(post_id, db)
    if post.status == "archived":
        raise HTTPException(status_code=409, detail="This post was archived when a new daily batch was prepared and cannot be approved.")
    if post.status != "image_ready":
        raise HTTPException(status_code=409, detail="Generate the image before approving this post.")
    if not post.logo_applied and not post.logo_waived:
        raise HTTPException(status_code=409, detail="This image has no company logo. Add a logo and regenerate, or choose Generate without logo.")
    post.status = "approved"
    try:
        db.commit()
        db.refresh(post)
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=500, detail="Post could not be approved.")
    return post_to_dict(post)

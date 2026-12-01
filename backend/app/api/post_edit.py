"""Edit unpublished posts and copy an older post as a new editable draft."""

import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.posts import get_post_or_404, post_to_dict
from app.database.db import get_db
from app.database.models import Post

logger = logging.getLogger(__name__)
router = APIRouter()


class PostUpdate(BaseModel):
    caption: str | None = Field(default=None, max_length=2200)
    hashtags: list[str] | None = None
    headline: str | None = Field(default=None, max_length=120)
    subtext: str | None = Field(default=None, max_length=160)


@router.put("/posts/{post_id}")
def update_post(post_id: int, changes: PostUpdate, db: Session = Depends(get_db)) -> dict:
    post = get_post_or_404(post_id, db)
    if post.status == "published":
        raise HTTPException(
            status_code=409,
            detail="A published post cannot be edited here. Use 'Reuse as new draft' instead.",
        )

    data = changes.model_dump(exclude_unset=True)

    if data.get("caption") is not None:
        caption = data["caption"].strip()
        if not caption:
            raise HTTPException(status_code=422, detail="Caption cannot be empty.")
        post.caption = caption

    if data.get("hashtags") is not None:
        tags = [t.strip().lstrip("#") for t in data["hashtags"] if t and t.strip()]
        post.hashtags = tags[:30]

    if data.get("headline") is not None or data.get("subtext") is not None:
        try:
            spec = json.loads(post.image_prompt)
        except (ValueError, TypeError):
            spec = {"visual_prompt": post.image_prompt or ""}
        if not isinstance(spec, dict):
            spec = {"visual_prompt": post.image_prompt or ""}
        if data.get("headline") is not None:
            spec["headline"] = data["headline"].strip()
        if data.get("subtext") is not None:
            spec["subtext"] = data["subtext"].strip()
        post.image_prompt = json.dumps(spec, ensure_ascii=False)

    try:
        db.commit()
        db.refresh(post)
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Could not update post_id=%s", post_id)
        raise HTTPException(status_code=500, detail="Post could not be updated.")
    return post_to_dict(post)


@router.post("/posts/{post_id}/duplicate")
def duplicate_post(post_id: int, db: Session = Depends(get_db)) -> dict:
    src = get_post_or_404(post_id, db)
    copy = Post(
        company_id=src.company_id,
        concept=src.concept,
        caption=src.caption,
        hashtags=list(src.hashtags or []),
        image_prompt=src.image_prompt,
        image_path=src.image_path,
        image_url=src.image_url,
        logo_applied=src.logo_applied,
        logo_waived=src.logo_waived,
        status="image_ready" if src.image_path else "draft",
    )
    try:
        db.add(copy)
        db.commit()
        db.refresh(copy)
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Could not duplicate post_id=%s", post_id)
        raise HTTPException(status_code=500, detail="Post could not be copied.")
    return post_to_dict(copy)

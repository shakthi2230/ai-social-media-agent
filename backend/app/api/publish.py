"""POST /posts/{post_id}/publish: upload approved image and publish to Instagram."""

import logging
import os
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.database.models import Post
from app.services.cloudinary_service import CloudinaryError, upload_image
from app.services.instagram_service import InstagramAuthError, InstagramError, build_caption, publish_image, validate_publishing_account

logger = logging.getLogger(__name__)
router = APIRouter()


def _dry_run() -> bool:
    return (os.getenv("PUBLISH_DRY_RUN", "true").strip().lower() not in ("false", "0", "no"))


@router.post("/posts/{post_id}/publish")
async def publish_post(post_id: int, db: Session = Depends(get_db)) -> dict:
    post = db.get(Post, post_id)
    if post is None:
        raise HTTPException(status_code=404, detail="Post not found.")
    if post.status == "archived":
        raise HTTPException(status_code=409, detail="This post was archived when a new daily batch was prepared and cannot be published.")
    # Keep failed attempts retryable after credentials, permissions, or image delivery
    # are corrected. Successful posts move to `published` and cannot be sent twice.
    if post.status not in ("approved", "failed"):
        raise HTTPException(status_code=409, detail="Only approved posts or failed publish attempts can be retried.")
    if not post.image_path:
        raise HTTPException(status_code=409, detail="This post has no image.")
    if not post.logo_applied and not post.logo_waived:
        raise HTTPException(status_code=409, detail="This post has no company logo. Add a logo and regenerate the image before publishing.")

    dry_run = _dry_run()
    if not dry_run:
        try:
            await validate_publishing_account()
        except InstagramAuthError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except InstagramError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    try:
        public_url = await upload_image(Path(post.image_path))
    except CloudinaryError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    caption = build_caption(post.caption, post.hashtags or [])

    if dry_run:
        return {
            "status": "dry_run",
            "message": "Nothing was posted to Instagram. Set PUBLISH_DRY_RUN=false in .env to publish for real.",
            "public_image_url": public_url,
            "caption_preview": caption,
        }

    try:
        media_id = await publish_image(public_url, caption)
    except InstagramAuthError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except InstagramError as exc:
        post.status = "failed"
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    post.status = "published"
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Post %s was published (media id %s) but status could not be saved", post_id, media_id)
        raise HTTPException(status_code=500, detail=f"Published to Instagram (media id {media_id}) but the status could not be saved.")
    return {"status": "published", "instagram_media_id": media_id, "public_image_url": public_url}

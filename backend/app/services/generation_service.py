"""Prepare and record an Instagram batch using an independent database session."""

import asyncio
import json
import os
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from threading import Lock
from uuid import uuid4

from PIL import Image
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.agents.research_agent import CompanyNotFoundError, research_company
from app.api.company_logo import require_company_logo
from app.core.clock import now_local
from app.database.db import SessionLocal
from app.database.models import Company, Post
from app.services.content_novelty import content_record, prompt_fields
from app.services.gemini_service import generate_post_concepts
from app.services.image_service import ImageServiceError, generate_image
from app.services.logo_service import apply_logo_overlay
from app.services.occasion_service import mark_used, pick_occasion

DATA_FILE = Path(__file__).resolve().parents[2] / "data" / "daily_batches.json"
_COMPANY_LOCKS: dict[int, asyncio.Lock] = {}
_MARKER_LOCK = Lock()
_IMAGE_LOCK = asyncio.Lock()
pending_jobs: set[int] = set()


class AlreadyRunning(RuntimeError):
    def __init__(self):
        super().__init__("Posts for this company are already being prepared. Please wait.")


def generation_running(company_id: int) -> bool:
    lock = _COMPANY_LOCKS.get(company_id)
    return lock is not None and lock.locked()


def read_markers() -> dict:
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_marker(company_id: int, post_ids: list[int]) -> None:
    generated_at = now_local()
    with _MARKER_LOCK:
        store = read_markers()
        store[str(company_id)] = {
            "date": generated_at.date().isoformat(),
            "generated_at": generated_at.isoformat(),
            "post_ids": post_ids,
        }
        DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        temp_path = DATA_FILE.with_name(f".{DATA_FILE.name}.{uuid4().hex}.tmp")
        try:
            with temp_path.open("x", encoding="utf-8") as temp:
                json.dump(store, temp, ensure_ascii=False, indent=1)
            os.replace(temp_path, DATA_FILE)
        finally:
            temp_path.unlink(missing_ok=True)


PLACEHOLDER_NAMES = {"", "string", "none", "null", "n/a", "unknown"}


def post_to_dict(post: Post) -> dict:
    return {
        "id": post.id,
        "company_id": post.company_id,
        "concept": post.concept,
        "caption": post.caption,
        "hashtags": post.hashtags,
        "image_prompt": post.image_prompt,
        "image_url": post.image_url,
        "logo_applied": post.logo_applied,
        "logo_waived": post.logo_waived,
        "status": post.status,
        "created_at": post.created_at.isoformat() if post.created_at else None,
        "published_at": post.updated_at.isoformat() if post.status == "published" and post.updated_at else None,
    }


def company_to_dict(company: Company) -> dict:
    return {
        "company_name": company.company_name,
        "industry": company.industry,
        "overview": company.overview,
        "services": company.services,
        "products": company.products,
        "problems_solved": company.problems_solved,
        "process": company.process,
        "technologies": company.technologies,
        "target_audience": company.target_audience,
        "brand_tone": company.brand_tone,
        "strengths": company.strengths,
        "content_topics": company.content_topics,
    }


def brand_name(company: Company | None) -> str:
    name = (company.company_name or "").strip() if company else ""
    return "" if name.lower() in PLACEHOLDER_NAMES else name


def _auto_images_enabled() -> bool:
    return os.getenv("AUTO_IMAGES", "true").strip().lower() not in ("false", "0", "no")


@asynccontextmanager
async def image_history(db: Session):
    # Hold the lock through commit so a concurrent company sees the selected visuals.
    async with _IMAGE_LOCK:
        rows = db.execute(select(Post.image_prompt, Post.image_path).where(Post.image_path.is_not(None))).all()
        used = {key for prompt, _ in rows for key in prompt_fields(prompt).get("_visual_history", [])}
        legacy_paths = [path for prompt, path in rows if not prompt_fields(prompt).get("_visual_history")]
        used.update(await asyncio.to_thread(lambda: {key for path in legacy_paths if (key := _file_visual_key(path))}))
        yield used


def _visual_key(image: Image.Image) -> str:
    thumbnail = image.convert("RGB").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = thumbnail.convert("L").load()
    edges = sum((pixels[x, y] > pixels[x + 1, y]) << (y * 8 + x) for y in range(8) for x in range(8))
    colour = thumbnail.resize((1, 1)).getpixel((0, 0))
    return f"{edges:016x}:{bytes(colour).hex()}"


def _already_used_image(key: str, used: set[str]) -> bool:
    edges, colour = key.split(":")
    for previous in used:
        old_edges, _, old_colour = previous.partition(":")
        if not old_colour:
            continue
        distance = (int(edges, 16) ^ int(old_edges, 16)).bit_count()
        if distance <= 4 and all(abs(a - b) <= 11 for a, b in zip(bytes.fromhex(colour), bytes.fromhex(old_colour))):
            return True
    return False


@lru_cache(maxsize=2048)
def _file_visual_key(path: str) -> str | None:
    try:
        with Image.open(path) as image:
            return _visual_key(image)
    except (OSError, ValueError):
        return None


async def render_post_image(post: Post, brand: str, logo_path: Path | None, used: set[str]) -> None:
    reserved = []

    def accept_visual(image: Image.Image) -> bool:
        key = _visual_key(image)
        if _already_used_image(key, used):
            return False
        used.add(key)
        reserved.append(key)
        return True

    path = await generate_image(post.image_prompt, headline=post.concept, brand=brand, accept_visual=accept_visual)
    finished = await asyncio.to_thread(_file_visual_key, str(path))
    if finished and _already_used_image(finished, used.difference(reserved)):
        raise ImageServiceError("This visual was already used. Try again for a different image.")
    if finished and finished not in reserved:
        used.add(finished)
        reserved.append(finished)
    if reserved:
        spec = prompt_fields(post.image_prompt)
        if not spec:
            spec = {"visual_prompt": post.image_prompt}
        spec["_visual_history"] = [*spec.get("_visual_history", []), *reserved]
        post.image_prompt = json.dumps(spec, ensure_ascii=False)
    if logo_path is not None:
        path = await asyncio.to_thread(apply_logo_overlay, path, logo_path)
    post.image_path = str(path)
    post.image_url = f"/static/generated/{path.name}"
    post.logo_applied = logo_path is not None
    post.logo_waived = logo_path is None
    post.status = "image_ready"


async def run_generation(company_id: int, *, without_logo: bool = False) -> dict:
    lock = _COMPANY_LOCKS.setdefault(company_id, asyncio.Lock())
    if lock.locked():
        raise AlreadyRunning()

    async with lock:
        with SessionLocal() as db:
            company = db.get(Company, company_id)
            if company is None:
                raise CompanyNotFoundError(f"Company {company_id} was not found.")

            research = await research_company(company_id, db)
            auto_images = _auto_images_enabled()
            logo_path = await require_company_logo(company, db) if auto_images and not without_logo else None
            profile = company_to_dict(company)
            occasion = await pick_occasion(company_id, profile)
            previous = db.scalars(select(Post).where(Post.company_id == company_id).order_by(Post.id.desc()))
            history = [content_record(post.concept, post.caption, post.image_prompt) for post in previous]
            concepts = await generate_post_concepts(profile, research["research_results"], occasion, history=history)

            brand = brand_name(company)

            posts = [
                Post(company_id=company_id, status="draft", logo_waived=without_logo, **concept)
                for concept in concepts["posts"]
            ]
            async with image_history(db) as used:
                if auto_images:
                    semaphore = asyncio.Semaphore(3)

                    async def render(post: Post) -> None:
                        async with semaphore:
                            await render_post_image(post, brand, logo_path, used)

                    # Resolve an occasion's required visual before spending on the other images.
                    remaining = posts
                    if occasion:
                        await render(posts[0])
                        remaining = posts[1:]
                    results = await asyncio.gather(*(render(post) for post in remaining), return_exceptions=True)
                    for failure in results:
                        if isinstance(failure, BaseException):
                            raise failure

                # Save the replacement as a unit so a failed commit preserves the prior batch.
                db.execute(
                    update(Post)
                    .where(Post.company_id == company_id, Post.status.not_in(("published", "archived")))
                    .values(status="archived")
                )
                db.add_all(posts)
                db.flush()
                for post in posts:
                    db.refresh(post)
                result = [post_to_dict(post) for post in posts]
                db.commit()

        if occasion:
            mark_used(company_id, occasion["name"])
        write_marker(company_id, [post["id"] for post in result])
        return {"status": "completed", "posts": result}

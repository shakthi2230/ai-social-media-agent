"""Post image generation. IMAGE_MODE in .env:
  auto        Gemini AI image -> Cloudflare FLUX (free) -> stock photo -> gradient background
  cloudflare  Cloudflare FLUX (free) -> stock photo -> gradient background   (use this without Gemini billing)
  photo       stock photo (Pexels / Pixabay) -> gradient background
  gemini      Gemini AI image only
  template    gradient background only

The text on the poster (title, short lines, quote) is always drawn with Pillow, so spelling is always correct.

Optional .env:
  IMAGE_TEXT_OVERLAY=true   (draw the text on the image, default true)
  PHOTO_FALLBACK_QUERIES=smartphone texting,laptop computer,software developer
"""

import asyncio
import io
import json
import logging
import os
import random
import re
import time
import uuid
from pathlib import Path
from collections.abc import Callable

import httpx
from google import genai
from google.genai import errors, types
from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.core.config import get_settings
from app.services.tavily_service import search
from app.services.cloudflare_image_service import (
    CloudflareImageError,
    cloudflare_configured,
    generate_flux_image,
)
from app.services.gemini_service import generate_json
from app.services.logo_service import LogoError, download_search_image
from app.services.url_safety import UnsafeURLError

logger = logging.getLogger(__name__)

OUTPUT_DIR = Path(__file__).resolve().parents[2] / "static" / "generated"
SIZE = 1080
LAYOUTS = ["bottom_bar", "top_left", "center_dim", "card"]
ACCENTS = [(250, 204, 21), (45, 212, 191), (251, 146, 60), (125, 211, 252), (253, 224, 71)]
POSTER_ACCENTS = [(34, 211, 238), (52, 211, 153), (251, 146, 60), (167, 139, 250), (244, 114, 182), (250, 204, 21)]

LAYOUT_SPACE = {
    "bottom_bar": "the bottom third of the frame",
    "card": "the bottom third of the frame",
    "top_left": "the top-left area of the frame",
    "center_dim": "the center of the frame",
}

# Photos tagged with these are rejected unless the post itself is about that subject.
BLOCKED_TAGS = {
    "bird", "birds", "stork", "animal", "animals", "wildlife", "flower", "flowers", "forest", "tree", "trees",
    "cat", "dog", "horse", "insect", "butterfly", "fish", "beach", "sunset", "mountain", "mountains",
    "wedding", "baby", "food", "pet", "garden", "nest", "landscape", "guitar", "music", "musical",
}

FALLBACK_IMAGE_MODELS = [
    "gemini-3.1-flash-image",
    "gemini-3.1-flash-lite-image",
    "gemini-2.5-flash-image",
]
GEMINI_PAUSE_SECONDS = 600
CLOUDFLARE_PAUSE_SECONDS = 1800
_gemini_blocked_until = 0.0
_cloudflare_blocked_until = 0.0

FONT_CANDIDATES = [
    "C:/Windows/Fonts/segoeuib.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]
REGULAR_FONT_CANDIDATES = [
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]
PALETTES = [
    ((15, 32, 80), (37, 99, 235), (250, 204, 21)),
    ((17, 24, 39), (79, 70, 229), (45, 212, 191)),
    ((6, 78, 59), (16, 185, 129), (253, 224, 71)),
    ((76, 5, 25), (225, 29, 72), (254, 240, 138)),
    ((30, 27, 75), (124, 58, 237), (125, 211, 252)),
]


class ImageServiceError(RuntimeError):
    pass


# ---------- helpers ----------

def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z]{3,}", (text or "").lower()))


def _clip(text, limit: int) -> str:
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:- ") + "…"


def _parse_spec(image_prompt: str, headline: str | None) -> dict:
    spec: dict = {}
    try:
        data = json.loads(image_prompt)
        if isinstance(data, dict):
            spec = data
    except (ValueError, TypeError):
        pass
    plain = "" if spec else (image_prompt or "")
    head = (spec.get("headline") or headline or plain or "").strip()

    queries = spec.get("photo_queries")
    if not isinstance(queries, list):
        queries = []
    queries = [q for q in queries if isinstance(q, str) and q.strip()]
    if not queries and isinstance(spec.get("photo_query"), str):
        queries = [spec["photo_query"]]
    industry_terms = spec.get("industry_terms") if isinstance(spec.get("industry_terms"), list) else []

    card = spec.get("card") if isinstance(spec.get("card"), dict) else None
    if card and not card.get("lines"):
        card = None
    occasion_kind = spec.get("occasion_kind") or ""
    if not occasion_kind and card and card.get("kicker") == "BIRTHDAY TRIBUTE":
        occasion_kind = "birthday"

    return {
        "headline": head,
        "subtext": (spec.get("subtext") or "").strip(),
        "card": card,
        "allow_any": bool(spec.get("allow_any_photo")),
        "occasion": str(spec.get("occasion") or "").strip(),
        "occasion_kind": occasion_kind,
        "occasion_image_url": spec.get("occasion_image_url") or "",
        "photo_queries": queries,
        "industry_terms": [t for t in industry_terms if isinstance(t, str)],
        "layout": spec.get("layout") if spec.get("layout") in LAYOUTS else random.choice(LAYOUTS),
        "visual_prompt": (spec.get("visual_prompt") or plain or head).strip(),
    }


def _font(size: int):
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _font_regular(size: int):
    for path in REGULAR_FONT_CANDIDATES:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return _font(size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split():
        trial = f"{current} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width:
            current = trial
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _fit_headline(draw, text: str, max_width: int, max_height: int):
    font, lines, line_h = _font(44), [text], 54
    for size in range(92, 44, -4):
        font = _font(size)
        lines = _wrap(draw, text, font, max_width)
        line_h = int(size * 1.2)
        if len(lines) * line_h <= max_height:
            break
    return font, lines, line_h


def _gradient(od: ImageDraw.ImageDraw, y0: int, y1: int, a0: int, a1: int) -> None:
    span = max(1, y1 - y0 - 1)
    for y in range(y0, y1):
        alpha = int(a0 + (a1 - a0) * (y - y0) / span)
        od.line([(0, y), (SIZE, y)], fill=(0, 0, 0, alpha))


def _save(img: Image.Image) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUTPUT_DIR / f"{uuid.uuid4().hex}.png"
    img.convert("RGB").save(path, "PNG")
    return path


# ---------- AI prompt writer + Gemini image (needs billing) ----------

async def _art_direct(spec: dict, brand: str) -> str:
    """Ask Gemini text to write one detailed, interesting image prompt. Falls back to the basic prompt."""
    base = spec["visual_prompt"] or spec["headline"]
    card = spec.get("card")
    if card:
        layout_rule = (
            "- The finished image is a poster with text over its LOWER HALF. Put ONE strong subject in the UPPER half "
            "and keep the lower half dark, calm and uncluttered (soft shadow, blurred background or gradient). "
            "Reserve clean space in the UPPER-LEFT for the company logo and UPPER-RIGHT for a category label.\n"
            "- Style: cinematic, premium, rich colors, one glowing accent light, sharp details.\n"
        )
        key_points = [str(line) for line in card.get("lines", [])]
    else:
        space = LAYOUT_SPACE.get(spec["layout"], "the bottom third of the frame")
        layout_rule = (
            "- Pick ONE style that fits the topic: cinematic photorealistic, clean modern 3D render, or bold flat vector "
            "illustration. Use rich, intentional colors and dramatic, polished lighting.\n"
            f"- Keep {space} visually calm and uncluttered, because a headline will be placed there. "
            "Reserve a clean, low-detail patch in the UPPER-LEFT corner for the original company logo overlay; "
            "keep all headlines and important objects outside that patch.\n"
        )
        key_points = []

    ask = (
        "You are an art director for a company's Instagram account. Write ONE image-generation prompt "
        "(60 to 90 words) for a square 1:1 post image.\n"
        "Rules:\n"
        "- The image must visualize the post topic with ONE strong focal subject (a concrete object or scene, not an "
        "abstract concept) and must clearly belong to the company's industry or to the special day.\n"
        + layout_rule
        + "- NO text, letters, numbers, logos or watermarks anywhere in the image. No recognizable real people.\n"
        'Return JSON only: {"prompt": "..."}\n'
        + json.dumps(
            {
                "company": brand,
                "industry_terms": spec["industry_terms"],
                "post_title": spec["headline"],
                "key_points": key_points,
                "scene_idea": spec["visual_prompt"],
            },
            ensure_ascii=False,
        )
    )
    try:
        result = await generate_json(ask)
        text = result.get("prompt") if isinstance(result, dict) else None
        if isinstance(text, str) and len(text.strip()) > 40:
            return text.strip()
    except Exception:
        logger.warning("Art director step failed; using the basic visual prompt.")
    return base


def _extract_image(response) -> bytes | None:
    for candidate in response.candidates or []:
        content = getattr(candidate, "content", None)
        for part in (getattr(content, "parts", None) or []):
            inline = getattr(part, "inline_data", None)
            if inline and inline.data:
                return inline.data
    return None


async def _gemini_image(prompt_text: str) -> bytes:
    settings = get_settings()
    if not settings.gemini_api_key:
        raise ImageServiceError("GEMINI_API_KEY is not configured.")
    models: list[str] = []
    for name in [getattr(settings, "gemini_image_model", None), *FALLBACK_IMAGE_MODELS]:
        if name and name not in models:
            models.append(name)

    prompt = (
        "Square 1:1 Instagram post image, ultra high quality, striking and scroll-stopping. "
        "Absolutely no text, letters, numbers, logos or watermarks in the image.\n" + prompt_text
    )
    config = types.GenerateContentConfig(response_modalities=["TEXT", "IMAGE"])
    client = genai.Client(api_key=settings.gemini_api_key)
    failures: list[str] = []
    try:
        for model in models:
            try:
                response = await client.aio.models.generate_content(model=model, contents=prompt, config=config)
                data = _extract_image(response)
                if data:
                    logger.info("Image generated with Gemini model %s", model)
                    return data
                failures.append(f"{model}: no image")
            except errors.APIError as exc:
                code = getattr(exc, "code", None)
                msg = str(getattr(exc, "message", "") or exc)[:200]
                logger.warning("Image model %s failed (HTTP %s): %s", model, code, msg)
                failures.append(f"{model}: HTTP {code}")
        raise ImageServiceError("Gemini image generation failed. Tried: " + "; ".join(failures))
    finally:
        await client.aio.aclose()


# ---------- Stock photos (Pexels / Pixabay) with relevance check ----------

def _relevant(tag_text: str, query: str, industry: set[str], allow_any: bool = False) -> int:
    """Score a photo by its tags/alt text. 0 means reject."""
    tags = _tokens(tag_text)
    wanted = _tokens(query) | industry
    if not allow_any:
        blocked = (tags & BLOCKED_TAGS) - wanted
        if blocked:
            return 0
    return len(tags & wanted)


async def _download(client: httpx.AsyncClient, url: str) -> Image.Image | None:
    resp = await client.get(url)
    if resp.status_code != 200:
        return None
    return Image.open(io.BytesIO(resp.content)).convert("RGB")


async def _pexels_photo(client: httpx.AsyncClient, query: str, industry: set[str], allow_any: bool, accept_visual: Callable[[Image.Image], bool]) -> Image.Image | None:
    key = os.getenv("PEXELS_API_KEY")
    if not key:
        return None
    try:
        resp = await client.get(
            "https://api.pexels.com/v1/search",
            headers={"Authorization": key},
            params={"query": query, "per_page": 30, "orientation": "square"},
        )
        if resp.status_code != 200:
            logger.warning("Pexels search failed (HTTP %s)", resp.status_code)
            return None
        scored = []
        for photo in resp.json().get("photos") or []:
            score = _relevant(photo.get("alt") or "", query, industry, allow_any)
            if score > 0:
                scored.append((score, photo))
        if not scored:
            return None
        scored.sort(key=lambda s: s[0], reverse=True)
        for _, photo in scored[:8]:
            src = photo["src"]
            picture = await _download(client, src.get("large2x") or src.get("large") or src["original"])
            if picture is not None and accept_visual(picture):
                return picture
        return None
    except (httpx.HTTPError, OSError, KeyError, ValueError) as exc:
        logger.warning("Pexels request failed: %s", type(exc).__name__)
        return None


async def _pixabay_photo(client: httpx.AsyncClient, query: str, industry: set[str], allow_any: bool, accept_visual: Callable[[Image.Image], bool]) -> Image.Image | None:
    key = os.getenv("PIXABAY_API_KEY")
    if not key:
        return None
    try:
        resp = await client.get(
            "https://pixabay.com/api/",
            params={
                "key": key,
                "q": query[:100],
                "image_type": "photo",
                "orientation": "horizontal",
                "safesearch": "true",
                "min_width": 1000,
                "per_page": 40,
            },
        )
        if resp.status_code != 200:
            logger.warning("Pixabay search failed (HTTP %s)", resp.status_code)
            return None
        scored = []
        for hit in resp.json().get("hits") or []:
            score = _relevant(hit.get("tags") or "", query, industry, allow_any)
            if score > 0:
                scored.append((score, hit))
        if not scored:
            return None
        scored.sort(key=lambda s: s[0], reverse=True)
        for _, hit in scored[:8]:
            picture = await _download(client, hit.get("largeImageURL") or hit["webformatURL"])
            if picture is not None and accept_visual(picture):
                return picture
        return None
    except (httpx.HTTPError, OSError, KeyError, ValueError) as exc:
        logger.warning("Pixabay request failed: %s", type(exc).__name__)
        return None


async def _stock_photo(queries: list[str], industry_terms: list[str], allow_any: bool, accept_visual: Callable[[Image.Image], bool]) -> Image.Image | None:
    if not (os.getenv("PEXELS_API_KEY") or os.getenv("PIXABAY_API_KEY")):
        logger.warning("No PEXELS_API_KEY or PIXABAY_API_KEY set.")
        return None
    industry = {t.lower() for t in industry_terms}
    # generic fallback scenes only for normal posts, never for festival / birthday posts
    fallback = [] if allow_any else [q.strip() for q in (os.getenv("PHOTO_FALLBACK_QUERIES") or "").split(",") if q.strip()]
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        for q in [*queries, *fallback]:
            for source in (_pexels_photo, _pixabay_photo):
                photo = await source(client, q, industry, allow_any, accept_visual)
                if photo is not None:
                    logger.info("Using stock photo for query '%s'", q)
                    return photo
            logger.info("No relevant photo for query '%s'", q)
    return None


# ---------- simple poster: title + 2-3 short lines (+ quote) ----------

def _read_search_photo(data: bytes) -> tuple[Image.Image, bytes]:
    with Image.open(io.BytesIO(data)) as source:
        if source.width * source.height > Image.MAX_IMAGE_PIXELS or min(source.size) < 150:
            raise ValueError("Search photo dimensions are unsuitable.")
        image = ImageOps.exif_transpose(source).convert("RGB")
    preview = ImageOps.contain(image, (768, 768))
    jpeg = io.BytesIO()
    preview.save(jpeg, format="JPEG", quality=85)
    return image, jpeg.getvalue()


async def _occasion_photo(spec: dict, accept_visual: Callable[[Image.Image], bool]) -> Image.Image:
    name = spec["occasion"]
    birthday = spec["occasion_kind"] == "birthday"
    if birthday:
        queries = [f"{name} official portrait photograph", f"{name} Wikimedia Commons portrait photo"]
        subject = f"a clear, authentic photograph prominently showing {name} in person"
        reject = "Reject portraits of another person, illustrations, AI recreations, statues and symbolic objects."
    elif "women" in name.lower():
        queries = [f"{name} women leaders group photo", f"{name} women celebrating photograph"]
        subject = f"a photograph prominently showing women, suitable for {name}"
        reject = "Reject photos where women are absent or incidental, text graphics and generic abstract scenes."
    else:
        queries = [f"{name} official event photograph", f"{name} {spec['photo_queries'][0]}" if spec["photo_queries"] else f"{name} celebration photo"]
        subject = f"a photograph distinctly depicting {name} or a recognizable tradition or subject specific to it"
        reject = "Reject generic portraits, office scenes, text graphics and unrelated events."

    seen: set[str] = set()
    async with httpx.AsyncClient(timeout=httpx.Timeout(12, connect=6), follow_redirects=False) as client:
        official_photo = spec.get("occasion_image_url")
        if official_photo:
            try:
                data, _, _ = await download_search_image(client, official_photo)
                image, _ = await asyncio.to_thread(_read_search_photo, data)
                if accept_visual(image):
                    return image
            except (LogoError, UnsafeURLError, httpx.HTTPError, ValueError, OSError, Image.DecompressionBombError):
                logger.warning("The official occasion photo could not be loaded; searching for another copy.")
        for query in queries:
            hits = await search(query, max_results=5, include_images=True)
            for url in (url for hit in hits for url in hit.get("images", [])):
                if url in seen:
                    continue
                seen.add(url)
                try:
                    data, _, _ = await download_search_image(client, url)
                    image, jpeg = await asyncio.to_thread(_read_search_photo, data)
                except (LogoError, UnsafeURLError, httpx.HTTPError, ValueError, OSError, Image.DecompressionBombError):
                    continue
                verdict = await generate_json([
                    f"Does this image actually show {subject}? {reject} Reject heavy watermarks and uncertainty. "
                    'Return JSON only: {"matches": true} or {"matches": false}.',
                    types.Part.from_bytes(data=jpeg, mime_type="image/jpeg"),
                ])
                if isinstance(verdict, dict) and verdict.get("matches") is True and accept_visual(image):
                    return image
    raise ImageServiceError(f"No matching, unused photo could be verified for {name}. Try generating the batch again.")


def _compose_card(bg: Image.Image, spec: dict, brand: str) -> Path:
    card = spec["card"]
    title = _clip(spec.get("headline"), 64) or "Today's insight"
    kicker = _clip(card.get("kicker"), 28).upper()
    lines = [_clip(line, 84) for line in (card.get("lines") or []) if str(line).strip()][:3]
    quote = card.get("quote") if isinstance(card.get("quote"), dict) else None
    quote_text = _clip(quote.get("text"), 170) if quote else ""
    quote_author = _clip(quote.get("author"), 44) if quote else ""

    accent = POSTER_ACCENTS[sum(ord(c) for c in title) % len(POSTER_ACCENTS)]
    white, soft = (255, 255, 255), (226, 232, 240)
    margin = 72
    col_w = SIZE - 2 * margin
    occasion = bool(spec.get("occasion"))
    top_limit, bottom_y = (580 if occasion else 190), SIZE - 72
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))

    def build(scale: float) -> dict:
        def s(v: float) -> int:
            return max(12, int(v * scale))

        L: dict = {
            "ft": _font(s(78)), "fl": _font_regular(s(40)), "fq": _font(s(46)), "fa": _font(s(32)),
            "lt": int(s(78) * 1.1), "ll": int(s(40) * 1.35), "lq": int(s(46) * 1.28), "la": int(s(32) * 1.3),
            "gap": s(26), "bar": s(8), "pg": s(10), "qa": s(8),
        }
        L["t"] = _wrap(probe, title, L["ft"], col_w)
        L["l"] = [_wrap(probe, line, L["fl"], col_w) for line in lines]
        L["q"] = _wrap(probe, f"\u201c{quote_text}\u201d", L["fq"], col_w - 34) if quote_text else []
        L["author_h"] = (L["la"] + L["qa"]) if (L["q"] and quote_author) else 0

        h = len(L["t"]) * L["lt"] + L["gap"] + L["bar"] + L["gap"]
        for wrapped in L["l"]:
            h += len(wrapped) * L["ll"] + L["pg"]
        if L["q"]:
            h += L["gap"] + len(L["q"]) * L["lq"] + L["author_h"]
        L["h"] = h
        return L

    for scale in (1.0, 0.92, 0.84, 0.76, 0.68, 0.6, 0.52, 0.46, 0.4, 0.35, 0.3):
        layout = build(scale)
        if layout["h"] <= bottom_y - top_limit:
            break

    img = ImageOps.fit(bg, (SIZE, SIZE), method=Image.LANCZOS).convert("RGBA")
    shade = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shade)
    if occasion:
        sd.rectangle((0, 0, SIZE, SIZE), fill=(0, 0, 0, 226))
    else:
        grad_start = max(0, min(int(SIZE * 0.28), bottom_y - layout["h"] - 120))
        _gradient(sd, grad_start, SIZE, 0, 240)
        _gradient(sd, 0, 220, 150, 0)
    img = Image.alpha_composite(img, shade)
    if occasion:
        photo = ImageOps.contain(bg, (col_w, 428), method=Image.Resampling.LANCZOS).convert("RGBA")
        img.alpha_composite(photo, ((SIZE - photo.width) // 2, 120 + (428 - photo.height) // 2))
    draw = ImageDraw.Draw(img)

    # The original company mark is composited as a bitmap/vector logo after
    # image generation. Never imitate a logo with rendered company-name text.
    if kicker:
        fk = _font(24)
        tw = int(draw.textlength(kicker, font=fk))
        x1 = SIZE - margin
        x0 = x1 - tw - 36
        draw.rounded_rectangle((x0, 50, x1, 96), radius=22, fill=accent)
        draw.text((x0 + 18, 58), kicker, font=fk, fill=(10, 14, 28))

    # text block, anchored to the bottom
    y = bottom_y - layout["h"]
    for line in layout["t"]:
        draw.text((margin, y), line, font=layout["ft"], fill=white)
        y += layout["lt"]
    y += layout["gap"]
    draw.rectangle((margin, y, margin + 120, y + layout["bar"]), fill=accent)
    y += layout["bar"] + layout["gap"]
    for wrapped in layout["l"]:
        for ln in wrapped:
            draw.text((margin, y), ln, font=layout["fl"], fill=soft)
            y += layout["ll"]
        y += layout["pg"]

    if layout["q"]:
        y += layout["gap"]
        q_height = len(layout["q"]) * layout["lq"] + layout["author_h"]
        draw.rectangle((margin, y, margin + 6, y + q_height - 6), fill=accent)
        for ln in layout["q"]:
            draw.text((margin + 26, y), ln, font=layout["fq"], fill=white)
            y += layout["lq"]
        if quote_author:
            draw.text((margin + 26, y + layout["qa"]), f"— {quote_author}", font=layout["fa"], fill=accent)

    return _save(img)


# ---------- simple headline overlay (older posts without card content) ----------

def _compose_photo(photo: Image.Image, spec: dict, brand: str) -> Path:
    img = ImageOps.fit(photo, (SIZE, SIZE), method=Image.LANCZOS).convert("RGBA")
    layout = spec["layout"]
    headline = spec["headline"][:90] or "Fresh insights"
    subtext = spec["subtext"][:80]
    accent = random.choice(ACCENTS)
    margin = 80

    probe = ImageDraw.Draw(img)
    font, lines, line_h = _fit_headline(probe, headline, SIZE - 2 * margin, 520)
    sub_font = _font(38)
    sub_h = 64 if subtext else 0
    block_h = len(lines) * line_h + sub_h

    overlay = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    if layout == "top_left":
        _gradient(od, 0, int(SIZE * 0.75), 225, 0)
        y = 110
    elif layout == "center_dim":
        od.rectangle((0, 0, SIZE, SIZE), fill=(0, 0, 0, 135))
        y = (SIZE - block_h) // 2
    elif layout == "card":
        pad = 50
        y1 = SIZE - 120
        y0 = y1 - block_h - 2 * pad
        od.rounded_rectangle((margin - 30, y0, SIZE - margin + 30, y1), radius=36, fill=(10, 15, 30, 205))
        y = y0 + pad
    else:  # bottom_bar
        _gradient(od, int(SIZE * 0.3), SIZE, 0, 240)
        y = SIZE - block_h - 140

    img = Image.alpha_composite(img, overlay)
    draw = ImageDraw.Draw(img)

    draw.rectangle((margin, y - 30, margin + 110, y - 20), fill=accent)
    for line in lines:
        draw.text((margin, y), line, font=font, fill=(255, 255, 255))
        y += line_h
    if subtext:
        draw.text((margin, y + 8), subtext, font=sub_font, fill=(235, 235, 235))
    return _save(img)


def _compose(picture: Image.Image, spec: dict, brand: str) -> Path:
    if spec.get("card"):
        return _compose_card(picture, spec, brand)
    return _compose_photo(picture, spec, brand)


# ---------- gradient background (last fallback) ----------

def _gradient_bg(seed_text: str) -> Image.Image:
    top, bottom, _ = PALETTES[sum(ord(c) for c in (seed_text or "x")) % len(PALETTES)]
    img = Image.new("RGB", (SIZE, SIZE), top)
    draw = ImageDraw.Draw(img)
    for y in range(SIZE):
        t = y / (SIZE - 1)
        draw.line([(0, y), (SIZE, y)], fill=tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
    return img


def _template_image(spec: dict, brand: str) -> Path:
    headline = (spec.get("headline") or spec.get("visual_prompt") or "").strip()[:90] or "Insights for your business"
    bg = _gradient_bg(headline)
    if spec.get("card"):
        return _compose_card(bg, spec, brand)

    draw = ImageDraw.Draw(bg)
    accent = PALETTES[sum(ord(c) for c in headline) % len(PALETTES)][2]
    margin = 90
    font, lines, line_h = _fit_headline(draw, headline, SIZE - 2 * margin, 620)
    y = (SIZE - len(lines) * line_h) // 2
    draw.rectangle((margin, y - 50, margin + 130, y - 38), fill=accent)
    for line in lines:
        draw.text((margin, y), line, font=font, fill=(255, 255, 255))
        y += line_h
    return _save(bg)


# ---------- public API ----------

async def generate_image(
    image_prompt: str, headline: str | None = None, brand: str = "",
    *, accept_visual: Callable[[Image.Image], bool] | None = None,
) -> Path:
    accept_visual = accept_visual or (lambda image: True)
    global _gemini_blocked_until, _cloudflare_blocked_until
    mode = (os.getenv("IMAGE_MODE") or "photo").lower()
    spec = _parse_spec(image_prompt, headline)
    if spec["occasion"]:
        # An occasion must have a researched visual, even in template mode.
        photo = await _occasion_photo(spec, accept_visual)
        return await asyncio.to_thread(_compose, photo, spec, brand)
    overlay_text = (os.getenv("IMAGE_TEXT_OVERLAY", "true").strip().lower() not in ("false", "0", "no"))
    art_prompt: str | None = None

    async def finish(picture: Image.Image) -> Path:
        if not accept_visual(picture):
            raise ImageServiceError("The generated visual was already used. Please retry for a different image.")
        if overlay_text:
            return await asyncio.to_thread(_compose, picture, spec, brand)
        return await asyncio.to_thread(_save, picture)

    # 1) Gemini AI image (needs billing)
    if mode in ("auto", "gemini") and (mode == "gemini" or time.time() >= _gemini_blocked_until):
        try:
            art_prompt = await _art_direct(spec, brand)
            data = await _gemini_image(art_prompt)
            return await finish(Image.open(io.BytesIO(data)).convert("RGB"))
        except ImageServiceError as exc:
            if "HTTP 429" in str(exc):
                _gemini_blocked_until = time.time() + GEMINI_PAUSE_SECONDS
                logger.warning("Gemini image quota hit. Skipping Gemini images for %s minutes.", GEMINI_PAUSE_SECONDS // 60)
            if mode == "gemini":
                raise
            logger.warning("%s Trying the next option.", exc)
        except Exception as exc:
            logger.exception("Gemini image step failed")
            if mode == "gemini":
                raise ImageServiceError("Gemini image step failed.") from exc

    # 2) Cloudflare FLUX (free daily allowance)
    if mode in ("auto", "cloudflare") and cloudflare_configured() and time.time() >= _cloudflare_blocked_until:
        try:
            if art_prompt is None:
                art_prompt = await _art_direct(spec, brand)
            data = await generate_flux_image(art_prompt)
            logger.info("Image generated with Cloudflare FLUX")
            return await finish(Image.open(io.BytesIO(data)).convert("RGB"))
        except CloudflareImageError as exc:
            if exc.quota:
                _cloudflare_blocked_until = time.time() + CLOUDFLARE_PAUSE_SECONDS
                logger.warning("Cloudflare free allowance used up. Skipping it for %s minutes.", CLOUDFLARE_PAUSE_SECONDS // 60)
            logger.warning("%s Trying stock photo instead.", exc)
        except Exception:
            logger.exception("Cloudflare image step failed. Trying stock photo instead.")

    # 3) stock photo
    if mode in ("auto", "cloudflare", "photo"):
        try:
            photo = await _stock_photo(spec["photo_queries"], spec["industry_terms"], spec["allow_any"], accept_visual)
            if photo is not None:
                return await asyncio.to_thread(_compose, photo, spec, brand)
            logger.warning("No relevant stock photo for %s. Using a gradient background.", spec["photo_queries"])
        except Exception:
            logger.exception("Photo composition failed. Using a gradient background.")

    # 4) gradient background
    try:
        return await asyncio.to_thread(_template_image, spec, brand)
    except Exception as exc:
        logger.exception("Template image failed")
        raise ImageServiceError("Template image generation failed.") from exc

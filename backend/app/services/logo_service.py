"""Safe company-logo discovery, caching, validation, and image compositing."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup, Tag
from PIL import Image, ImageChops, ImageDraw, ImageOps

from app.services.url_safety import UnsafeURLError, validate_public_host

logger = logging.getLogger(__name__)
MAX_LOGO_BYTES = 5 * 1024 * 1024
MAX_HTML_BYTES = 2 * 1024 * 1024
REDIRECT_LIMIT = 5
LOGO_DIR = Path(__file__).resolve().parents[2] / "static" / "logos"
Image.MAX_IMAGE_PIXELS = 40_000_000
LOGO_HINT = re.compile(r"logo|wordmark|brand", re.I)
BAD_SVG_ELEMENTS = {"script", "foreignObject", "iframe", "object", "embed"}
GENERIC_LOGO_WORDS = {"logo", "brand", "wordmark", "image", "main", "site", "header", "primary", "company", "website", "icon"}


class LogoError(ValueError):
    """A logo could not be safely discovered, validated, or composed."""


@dataclass(frozen=True)
class LogoAsset:
    data: bytes
    extension: str
    source_url: str
    method: str = "website"


@dataclass(frozen=True)
class LogoCandidate:
    url: str | None = None
    data: bytes | None = None
    extension: str = ""


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().rstrip(".")


def _same_site(first: str, second: str) -> bool:
    a, b = _host(first), _host(second)
    return bool(a and b and (a == b or a.endswith(f".{b}") or b.endswith(f".{a}")))


def _clean_source_url(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def _brand_terms(company_name: str, website_url: str) -> set[str]:
    host = _host(website_url).removeprefix("www.")
    terms = {term.lower() for term in re.findall(r"[a-z0-9]{3,}", company_name or "")}
    terms.update(term.lower() for term in re.findall(r"[a-z0-9]{4,}", host.split(".")[0]))
    return terms


def _ancestors_have_hint(node: Tag, names: set[str]) -> bool:
    parent = node.parent
    for _ in range(5):
        if not isinstance(parent, Tag):
            break
        attrs = " ".join(str(parent.get(key, "")) for key in ("id", "class", "aria-label", "role"))
        if LOGO_HINT.search(attrs):
            return True
        if parent.name in {"header", "nav"} and any(LOGO_HINT.search(str(parent.get(key, ""))) for key in ("id", "class", "aria-label")):
            return True
        parent = parent.parent
    return False


def _logo_score(node: Tag, src: str, website_url: str, company_name: str) -> int:
    attrs = " ".join(
        [str(node.get(k, "")) for k in ("alt", "title", "aria-label", "id", "class", "src", "href")]
    ).lower()
    score = 0
    if LOGO_HINT.search(attrs):
        score += 6
    terms = _brand_terms(company_name, website_url)
    if any(term in attrs for term in terms):
        score += 4
    parent = node.parent
    for _ in range(4):
        if not isinstance(parent, Tag):
            break
        if parent.name in {"header", "nav"} or parent.get("role") == "banner":
            score += 2
            break
        parent = parent.parent
    if parent is not None and isinstance(parent, Tag) and parent.name == "a":
        if urlsplit(urljoin(website_url, str(parent.get("href", "")))).path in {"", "/"}:
            score += 2
    if _same_site(website_url, src):
        score += 1
    label = " ".join(str(node.get(k, "")) for k in ("alt", "title", "aria-label")).lower()
    label_tokens = {token for token in re.findall(r"[a-z0-9]{3,}", label) if token not in GENERIC_LOGO_WORDS}
    if label_tokens and not any(term in label for term in terms):
        # A labelled logo for an unrelated provider/partner should not win just
        # because it happens to be placed in the site's header.
        return -100
    return score


def _sanitize_svg(data: bytes) -> bytes:
    if len(data) > MAX_LOGO_BYTES or b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise LogoError("SVG logo is too large or contains unsafe XML declarations.")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise LogoError("The SVG logo is invalid.") from exc
    if root.tag.rsplit("}", 1)[-1].lower() != "svg":
        raise LogoError("The uploaded vector file is not an SVG logo.")

    def clean(parent: ET.Element) -> None:
        for child in list(parent):
            if child.tag.rsplit("}", 1)[-1] in BAD_SVG_ELEMENTS:
                parent.remove(child)
                continue
            clean(child)
        for key in list(parent.attrib):
            local = key.rsplit("}", 1)[-1].lower()
            value = parent.attrib[key].strip()
            if local.startswith("on") or local in {"src"}:
                del parent.attrib[key]
            elif local in {"href"} and value and not value.startswith(("#", "data:image/")):
                del parent.attrib[key]
            elif "url(" in value.lower() and not re.search(r"url\(\s*#[\w.-]+\s*\)", value, re.I):
                del parent.attrib[key]

    clean(root)
    safe = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    try:
        from resvg_py import svg_to_bytes

        svg_to_bytes(svg_string=safe.decode("utf-8"), width=512)
    except Exception as exc:
        raise LogoError("This SVG could not be rendered safely. Upload a PNG or WebP copy instead.") from exc
    return safe


def validate_logo(data: bytes) -> str:
    if not data or len(data) > MAX_LOGO_BYTES:
        raise LogoError("Logo must be a non-empty file no larger than 5 MB.")
    if data.lstrip().startswith(b"<") or b"<svg" in data[:512].lower():
        _sanitize_svg(data)
        return "svg"
    try:
        with Image.open(io.BytesIO(data)) as image:
            fmt = (image.format or "").upper()
            if image.width > 10000 or image.height > 10000 or image.width * image.height > 40_000_000:
                raise LogoError("Logo dimensions are too large to process safely.")
            image.verify()
    except Exception as exc:
        raise LogoError("Logo must be a valid PNG, SVG, JPG, or WebP image.") from exc
    extensions = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
    if fmt not in extensions:
        raise LogoError("Logo must be PNG, SVG, JPG, or WebP.")
    return extensions[fmt]


def store_logo(company_id: int, data: bytes, *, source_url: str | None = None, method: str | None = None) -> Path:
    extension = validate_logo(data)
    LOGO_DIR.mkdir(parents=True, exist_ok=True)
    path = LOGO_DIR / f"company_{company_id}.{extension}"
    temp = path.with_name(f"{path.stem}.tmp{path.suffix}")
    temp.write_bytes(_sanitize_svg(data) if extension == "svg" else data)
    temp.replace(path)
    metadata = {"source_url": _clean_source_url(source_url) if source_url else None,
                "method": method or ("website" if source_url else "manual"), "verified": bool(source_url),
                "fetched_at": datetime.now(timezone.utc).isoformat()}
    sidecar = LOGO_DIR / f"company_{company_id}.json"
    sidecar.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    return path


def _jsonld_logo(soup: BeautifulSoup, website_url: str, company_name: str) -> str | None:
    host = _host(website_url)
    expected_names = {" ".join(company_name.lower().split())} if company_name.strip() else set()

    def find(value):
        if isinstance(value, list):
            for entry in value:
                result = find(entry)
                if result:
                    return result
        elif isinstance(value, dict):
            types = value.get("@type", [])
            if isinstance(types, str):
                types = [types]
            if any(str(kind).lower() in {"organization", "corporation", "localbusiness", "professionalservice"} for kind in types):
                name = " ".join(str(value.get("name", "")).lower().split())
                entity_url = value.get("url")
                domain_matches = isinstance(entity_url, str) and _same_site(website_url, urljoin(website_url, entity_url))
                name_matches = name and name in expected_names
                if domain_matches or name_matches:
                    logo = value.get("logo")
                    if isinstance(logo, dict):
                        logo = logo.get("url") or logo.get("contentUrl")
                    if isinstance(logo, str):
                        return logo
            for child in value.values():
                result = find(child)
                if result:
                    return result
        return None

    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        try:
            result = find(json.loads(script.string or script.get_text()))
        except (json.JSONDecodeError, TypeError):
            continue
        if result:
            return result
    return None


def choose_logo_candidate(html: str, website_url: str, company_name: str = "") -> LogoCandidate:
    soup = BeautifulSoup(html, "html.parser")
    candidates: list[tuple[int, LogoCandidate]] = []
    header_regions = soup.select("header, nav, [role='banner']")

    for image in soup.find_all("img"):
        raw = image.get("src") or image.get("data-src") or ""
        if not raw and image.get("srcset"):
            raw = str(image["srcset"]).split(",")[0].strip().split()[0]
        if not raw or raw.startswith("data:"):
            continue
        src = urljoin(website_url, raw)
        if not _same_site(website_url, src):
            continue
        in_header = any(region is image or region in image.parents for region in header_regions)
        if not in_header and not _ancestors_have_hint(image, set()):
            continue
        score = _logo_score(image, src, website_url, company_name)
        if score >= 5:
            candidates.append((score, LogoCandidate(url=src)))

    for svg in soup.find_all("svg"):
        if not any(region is svg or region in svg.parents for region in header_regions) and not _ancestors_have_hint(svg, set()):
            continue
        label = " ".join([*(str(svg.get(key, "")) for key in ("aria-label", "class", "id", "role")), svg.get_text(" ", strip=True)])
        label_tokens = {token for token in re.findall(r"[a-z0-9]{3,}", label.lower()) if token not in GENERIC_LOGO_WORDS}
        if label_tokens and not any(term in label.lower() for term in _brand_terms(company_name, website_url)):
            continue
        parent = svg.parent
        home_link = isinstance(parent, Tag) and parent.name == "a" and urlsplit(urljoin(website_url, str(parent.get("href", "")))).path in {"", "/"}
        if LOGO_HINT.search(label) or any(t in label.lower() for t in _brand_terms(company_name, website_url)) or home_link:
            try:
                raw = ET.tostring(ET.fromstring(str(svg)), encoding="utf-8")
                candidates.append((10 if LOGO_HINT.search(label) else 7, LogoCandidate(data=_sanitize_svg(raw), extension="svg")))
            except (ET.ParseError, LogoError):
                continue

    if candidates:
        return max(candidates, key=lambda entry: entry[0])[1]

    for meta in soup.find_all("meta"):
        key = " ".join(str(meta.get(attr, "")) for attr in ("property", "name", "itemprop")).lower()
        if key in {"og:logo", "logo", "organization logo"}:
            value = meta.get("content")
            if value:
                source = urljoin(website_url, value)
                if _same_site(website_url, source):
                    return LogoCandidate(url=source)
    structured = _jsonld_logo(soup, website_url, company_name)
    if structured:
        source = urljoin(website_url, structured)
        if _same_site(website_url, source):
            return LogoCandidate(url=source)

    for link in soup.find_all("link", href=True):
        rel = " ".join(link.get("rel", [])).lower() if isinstance(link.get("rel"), list) else str(link.get("rel", "")).lower()
        if any(token in rel for token in ("icon", "shortcut icon", "apple-touch-icon")):
            src = urljoin(website_url, link["href"])
            if _same_site(website_url, src):
                return LogoCandidate(url=src)
    raise LogoError("No company logo was found on the website. Upload the original logo manually.")


async def _fetch_limited(client: httpx.AsyncClient, url: str, base_url: str, limit: int) -> tuple[bytes, str, str]:
    current = url
    for _ in range(REDIRECT_LIMIT + 1):
        current = await validate_public_host(current)
        if not _same_site(base_url, current):
            raise LogoError("Logo source redirects outside the connected company website.")
        async with client.stream("GET", current) as response:
            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    raise LogoError("Website returned a redirect without a destination.")
                current = urljoin(current, location)
                continue
            if response.status_code != 200:
                raise LogoError(f"Website logo resource returned HTTP {response.status_code}.")
            content_length = response.headers.get("content-length")
            try:
                if content_length and int(content_length) > limit:
                    raise LogoError("Website page or logo is larger than its safe download limit.")
            except ValueError:
                pass
            chunks, total = [], 0
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > limit:
                    raise LogoError("Website page or logo is too large to download safely.")
                chunks.append(chunk)
            return b"".join(chunks), response.headers.get("content-type", ""), current
    raise LogoError("Website redirected too many times while fetching its logo.")


async def fetch_logo_from_website(website_url: str, company_name: str = "") -> LogoAsset:
    website_url = await validate_public_host(website_url)
    timeout = httpx.Timeout(20, connect=8)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, headers={"User-Agent": "SocialOSLogoBot/1.0"}) as client:
        html_bytes, content_type, page_url = await _fetch_limited(client, website_url, website_url, MAX_HTML_BYTES)
        if "html" not in content_type.lower() and b"<html" not in html_bytes[:1024].lower():
            raise LogoError("Connected website did not return an HTML page.")
        html = html_bytes.decode("utf-8", errors="replace")
        candidate = choose_logo_candidate(html, page_url, company_name)
        if candidate.data is not None:
            data = candidate.data
            extension = candidate.extension or "svg"
            source = page_url
        elif candidate.url:
            if not _same_site(page_url, candidate.url):
                raise LogoError("Logo candidate belongs to another website; it was rejected for safety.")
            data, mime, source = await _fetch_limited(client, candidate.url, page_url, MAX_LOGO_BYTES)
            extension = validate_logo(data)
            if mime and not mime.lower().startswith("image/") and extension != "svg":
                raise LogoError("Website logo URL did not return an image.")
        else:
            raise LogoError("No usable company logo was found.")
    extension = validate_logo(data)
    return LogoAsset(data=data, extension=extension, source_url=_clean_source_url(source))


async def fetch_logo_with_official_search(website_url: str, company_name: str = "") -> LogoAsset:
    """Search image candidates and accept only logos confirmed by Gemini vision."""
    from app.services.tavily_service import search

    domain = (urlsplit(website_url).hostname or "").lower().removeprefix("www.")
    if not domain or not company_name.strip():
        raise LogoError("Company identity is insufficient for official logo search.")
    timeout = httpx.Timeout(15, connect=8)
    queries = [f'"{company_name}" "{domain}" official company logo', f'"{company_name}" official logo']
    checked_images: set[str] = set()
    official_pages: set[str] = set()
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, headers={"User-Agent": "SocialOSLogoBot/1.0"}) as client:
        for query in queries:
            results = await search(query, max_results=6, include_images=True)
            candidates = [url for result in results for url in result.get("images", [])][:6]
            for candidate in candidates:
                if candidate in checked_images:
                    continue
                checked_images.add(candidate)
                try:
                    data, mime, final_url = await download_search_image(client, candidate)
                    extension = validate_logo(data)
                    if extension != "svg" and await asyncio.to_thread(
                        _verify_search_logo, data, company_name, website_url, mime.split(";")[0]
                    ):
                        return LogoAsset(data, extension, _clean_source_url(final_url), "search")
                except (LogoError, httpx.HTTPError, UnsafeURLError, ValueError):
                    continue
            for result in results:
                url = result.get("url", "")
                host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
                if host != domain or url in official_pages:
                    continue
                official_pages.add(url)
                try:
                    return await fetch_logo_from_website(url, company_name)
                except (LogoError, UnsafeURLError, httpx.HTTPError):
                    continue
    raise LogoError("No verifiable official company logo was found. Manual review is required.")


async def download_search_image(client: httpx.AsyncClient, url: str) -> tuple[bytes, str, str]:
    current = url
    for _ in range(REDIRECT_LIMIT + 1):
        current = await validate_public_host(current)
        async with client.stream("GET", current) as response:
            if response.is_redirect:
                current = urljoin(current, response.headers.get("location", ""))
                continue
            if response.status_code != 200 or not response.headers.get("content-type", "").lower().startswith("image/"):
                raise LogoError("Search candidate is not a public image.")
            chunks, total = [], 0
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > MAX_LOGO_BYTES:
                    raise LogoError("Search image exceeds the 5 MB limit.")
                chunks.append(chunk)
            return b"".join(chunks), response.headers.get("content-type", ""), current
    raise LogoError("Search image redirected too many times.")


def _verify_search_logo(data: bytes, company_name: str, website_url: str, mime: str) -> bool:
    from app.core.config import get_settings
    from google import genai
    from google.genai import types

    settings = get_settings()
    if not settings.gemini_api_key or not settings.gemini_model:
        return False
    client = genai.Client(api_key=settings.gemini_api_key)
    prompt = (f"Is this image the official logo for exactly {company_name}, whose website is {website_url}? "
              'Return JSON only: {"is_logo": boolean, "matches_company": boolean, "confidence": number from 0 to 1}.')
    try:
        response = client.models.generate_content(
            model=settings.gemini_model,
            contents=[prompt, types.Part.from_bytes(data=data, mime_type=mime)],
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
        verdict = json.loads(response.text or "{}")
        return bool(verdict.get("is_logo") and verdict.get("matches_company") and float(verdict.get("confidence", 0)) >= .7)
    except Exception as exc:
        logger.info("Official logo candidate verification failed (%s)", type(exc).__name__)
        return False
    finally:
        client.close()


def rasterize_logo(path: Path) -> Image.Image:
    try:
        source = path
        if path.suffix.lower() == ".svg":
            from resvg_py import svg_to_bytes

            source = io.BytesIO(svg_to_bytes(svg_string=path.read_text(encoding="utf-8"), width=512))
        with Image.open(source) as image:
            rgba = image.convert("RGBA")
        alpha = rgba.getchannel("A")
        if alpha.getextrema() == (255, 255):
            corners = ((0, 0), (rgba.width - 1, 0), (0, rgba.height - 1), (rgba.width - 1, rgba.height - 1))
            if all(min(rgba.getpixel(point)[:3]) >= 240 for point in corners):
                # Only erase near-white pixels connected to the canvas edge.
                red, green, blue, _ = rgba.split()
                light = ImageChops.darker(ImageChops.darker(red, green), blue)
                matte = ImageOps.expand(light.point(lambda value: 255 if value >= 240 else 0), border=1, fill=255)
                ImageDraw.floodfill(matte, (0, 0), 128)
                alpha = matte.crop((1, 1, rgba.width + 1, rgba.height + 1)).point(
                    lambda value: 0 if value == 128 else 255
                )
                rgba.putalpha(alpha)
        bbox = alpha.getbbox()
        return rgba.crop(bbox) if bbox else rgba
    except Exception as exc:
        raise LogoError("Company logo could not be opened or rasterized.") from exc


def apply_logo_overlay(image_path: Path, logo_path: Path) -> Path:
    """Composite the original logo at the top-left header row."""
    if not image_path.is_file():
        raise LogoError("Generated image file is missing.")
    try:
        with Image.open(image_path) as source:
            canvas = source.convert("RGBA")
        width, height = canvas.size
        margin = 72 if width == 1080 else max(12, round(width * 72 / 1080))
        header_center = round(height * 73 / 1080)
        logo = rasterize_logo(logo_path)
        bbox = logo.getchannel("A").getbbox()
        if not bbox:
            raise LogoError("Company logo is fully transparent. Upload a visible logo in Company profile.")
        logo = logo.crop(bbox)
        scale = min(width * 260 / (1080 * logo.width), height * 68 / (1080 * logo.height))
        contained = logo.resize((max(1, round(logo.width * scale)), max(1, round(logo.height * scale))), Image.Resampling.LANCZOS)
        x, y = margin, max(0, header_center - contained.height // 2)
        canvas.alpha_composite(contained, (x, y))
        output = image_path.with_name(f"{image_path.stem}-branded.png")
        temporary = output.with_name(f".{output.name}.{uuid4().hex}.tmp")
        try:
            canvas.convert("RGB").save(temporary, format="PNG", optimize=True)
            temporary.replace(output)
        finally:
            temporary.unlink(missing_ok=True)
        return output
    except LogoError:
        raise
    except Exception as exc:
        raise LogoError("Company logo could not be composited onto the generated image.") from exc

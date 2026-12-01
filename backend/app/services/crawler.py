import asyncio
import logging
import os
import re
import traceback
from urllib.parse import urljoin, urlsplit, urlunsplit
from pathlib import Path

from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig

from app.core.config import get_settings
from app.services.content_preparation import (
    extract_page_content,
    is_skippable_company_url,
    page_priority,
    prepare_company_content,
)
from app.services.url_safety import UnsafeURLError, validate_public_host, validate_result_url

logger = logging.getLogger(__name__)
SKIP = re.compile(r"/(?:login|log-in|signin|sign-in|register|signup|cart|checkout|account|wp-admin)(?:/|$)", re.I)
RELEVANT = re.compile(
    r"about|company|who-we-are|our-story|service|product|solution|how-we-work|our-process|"
    r"how-it-works|work-process|methodology|approach|industr|contact|location",
    re.I,
)


class CrawlError(RuntimeError):
    pass


def clean_text(text: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text or "")
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def _safe_url(url: str) -> str:
    """Keep host/path for diagnostics while dropping credentials, query, and fragment."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or "<invalid-host>"
        if ":" in host:
            host = f"[{host}]"
        port = f":{parts.port}" if parts.port else ""
        return urlunsplit((parts.scheme, host + port, parts.path, "", ""))
    except (TypeError, ValueError):
        return "<invalid-url>"


def _safe_error_message(value: str | None) -> str:
    if not value:
        return ""
    # Avoid query strings in URLs emitted by browser errors/pages.
    return re.sub(r"https?://[^\s\"'<>]+", lambda m: _safe_url(m.group(0)), value)[:500]


def prioritize_company_links(page_url: str, links: list, start_host: str) -> list[str]:
    candidates: dict[str, str] = {}
    for link in links:
        raw = link.get("href", "") if isinstance(link, dict) else ""
        if not raw:
            continue
        candidate = urljoin(page_url, raw)
        parsed = urlsplit(candidate)
        if parsed.hostname != start_host or parsed.scheme not in {"http", "https"}:
            continue
        if SKIP.search(parsed.path) or is_skippable_company_url(candidate):
            continue
        if page_priority(candidate) > 5 or not RELEVANT.search(parsed.path):
            continue
        normalized = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
        candidates[normalized] = parsed.path

    def category(path: str) -> str:
        path = path.lower()
        if re.search(r"about|company|who-we-are|our-story", path):
            return "about"
        if re.search(r"product|platform", path):
            return "products"
        if re.search(r"service|what-we-do", path):
            return "services"
        if re.search(r"how-we-work|how-it-works|our-process|process|approach|methodology", path):
            return "process"
        if re.search(r"industr|sector|solution", path):
            return "industries"
        return "contact"

    ordered = sorted(candidates, key=lambda url: (page_priority(url), len(urlsplit(url).path), url))
    selected: list[str] = []
    categories: set[str] = set()
    for url in ordered:
        kind = category(candidates[url])
        if kind not in categories:
            categories.add(kind)
            selected.append(url)
    return selected


def _extract_essential_info(text: str, max_chars: int) -> str:
    """Extract only essential business information from a page, aggressively
    stripping navigation, repeated phrases, and non-business content."""
    if not text:
        return ""

    # Remove common non-business patterns
    noise_patterns = [
        r"(?i)(?:read more|learn more|click here|view all|see more|load more)\.?",
        r"(?i)(?:share|tweet|pin|email|print)\s*(?:this|on|via)?",
        r"(?i)(?:previous|next)\s+(?:post|article|page)",
        r"(?i)(?:posted|published|updated|modified)\s+(?:on|at|by)\s+\S+",
        r"(?i)copyright\s*©?\s*\d{4}",
        r"(?i)all rights reserved",
        r"(?i)(?:follow|connect with|find)\s+us\s+(?:on|at)",
        r"(?i)(?:facebook|twitter|linkedin|instagram|youtube|pinterest)\s*[|·-]*",
        r"(?i)subscribe\s+(?:to|for)\s+(?:our|the)\s+(?:newsletter|updates)",
        r"(?i)sign\s+up\s+(?:for|to)",
        r"(?i)(?:get|start)\s+(?:a\s+)?(?:free\s+)?(?:quote|consultation|demo|trial)",
        r"☆+|★+|⭐+",
    ]
    for pattern in noise_patterns:
        text = re.sub(pattern, "", text)

    # Collapse whitespace
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]+", " ", text)

    return extract_page_content(text.strip(), max_chars=max_chars)


async def crawl_website(start_url: str) -> str:
    settings = get_settings()
    logger.info("Crawl request received url=%s", _safe_url(start_url))
    start_url = await validate_public_host(start_url)
    start_host = urlsplit(start_url).hostname
    # Crawl4AI writes browser/model/cache files below its home directory. Keep those
    # generated files inside the writable backend workspace.
    crawl_home = Path(__file__).resolve().parents[2] / ".crawl4ai"
    crawl_home.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("CRAWL4_AI_BASE_DIRECTORY", str(crawl_home.parent))
    page_limit = min(5, max(1, settings.crawl_max_business_pages), max(1, settings.max_crawl_pages))
    logger.info("Crawl configuration timeout_seconds=%s business_page_limit=%s wait_until=domcontentloaded headless=true", settings.crawl_timeout_seconds, page_limit)
    config = CrawlerRunConfig(
        page_timeout=settings.crawl_timeout_seconds * 1000,
        wait_until="domcontentloaded",
        scan_full_page=False,
        excluded_selector="nav, footer, script, style, noscript, form, aside, [role='navigation'], [role='banner'], .cookie-banner, .cookie-consent, #cookie-notice",
        exclude_external_links=True,
        exclude_social_media_links=True,
        word_count_threshold=10,
        semaphore_count=2,
    )
    pages: dict[str, str] = {}
    failed_pages: list[str] = []
    stage = "browser initialization"
    try:
        logger.info("Initializing Crawl4AI browser for url=%s", _safe_url(start_url))
        async with AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False)) as crawler:
            logger.info("Crawl4AI browser initialized successfully")
            stage = "page crawl"
            queue = [start_url]
            seen: set[str] = set()
            while queue and len(seen) < page_limit:
                url = queue.pop(0)
                if url in seen:
                    continue
                seen.add(url)
                await validate_public_host(url)
                logger.info("Crawl started url=%s", _safe_url(url))
                try:
                    result = await asyncio.wait_for(crawler.arun(url=url, config=config), timeout=settings.crawl_timeout_seconds + 5)
                except (asyncio.TimeoutError, Exception) as page_exc:
                    logger.warning("Page crawl failed url=%s error=%s", _safe_url(url), type(page_exc).__name__)
                    failed_pages.append(_safe_url(url))
                    continue
                final_url = await validate_result_url(start_url, getattr(result, "url", None) or url)
                status_code = getattr(result, "status_code", None)
                error_message = _safe_error_message(getattr(result, "error_message", None))
                logger.info("Crawl completed url=%s final_url=%s status_code=%s success=%s error_message=%s", _safe_url(url), _safe_url(final_url), status_code, getattr(result, "success", False), error_message or "<none>")
                if not getattr(result, "success", False):
                    failure = (status_code, error_message)
                    failed_pages.append(_safe_url(url))
                    continue
                raw_text = clean_text(getattr(result, "markdown", "") or getattr(result, "extracted_content", "") or "")
                text = _extract_essential_info(raw_text, max_chars=settings.crawl_page_max_chars)
                if text:
                    pages[final_url] = text[:settings.crawl_page_max_chars]
                    logger.info("Page extracted url=%s raw_chars=%s essential_chars=%s", _safe_url(final_url), len(raw_text), len(text))
                link_data = getattr(result, "links", {}) or {}
                links = link_data.get("internal", []) if isinstance(link_data, dict) else []
                for candidate in prioritize_company_links(final_url, links, start_host):
                    if candidate not in seen and candidate not in queue and len(queue) + len(seen) < page_limit:
                        queue.append(candidate)
    except UnsafeURLError:
        raise
    except asyncio.TimeoutError as exc:
        logger.error("Crawl timed out exception_type=%s traceback=%s", type(exc).__name__, "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
        raise CrawlError("Website crawling exceeded the configured timeout. Increase CRAWL_TIMEOUT_SECONDS or retry the site.") from exc
    except Exception as exc:
        trace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        # Tracebacks are useful locally, but exception text may contain a signed URL.
        trace = re.sub(r"https?://[^\s\"'<>]+", lambda m: _safe_url(m.group(0)), trace)
        logger.error("Crawler failed stage=%s exception_type=%s traceback=%s", stage, type(exc).__name__, trace)
        message = str(exc).lower()
        if "cannot launch node.js executable" in message or "winerror 5" in message or "access is denied" in message:
            detail = "Crawl browser could not start: Playwright's Node.js runtime is installed but Windows denied access. Check endpoint security or file permissions for the virtual environment's playwright\\driver\\node.exe."
        elif "playwright" in type(exc).__module__.lower() or "browser" in message and ("launch" in message or "executable" in message):
            detail = "Crawl browser could not start. Verify the Playwright browser installation and runtime permissions."
        else:
            detail = f"Crawl failed during {type(exc).__name__}. Check the server log for the sanitized traceback."
        raise CrawlError(detail) from exc
    else:
        if not pages and 'failure' in locals():
            status_code, error_message = failure
            if status_code in {403, 429} or re.search(r"captcha|robot|automated|bot detection|access denied|challenge", error_message, re.I):
                raise CrawlError(f"The website appears to block automated crawlers (HTTP {status_code or 'unknown'}). Try an allowed public page or configure an authorized crawl method.")
            if status_code:
                raise CrawlError(f"The website returned HTTP {status_code} to the crawler.")
            if error_message:
                raise CrawlError(f"Crawl4AI reported an unsuccessful crawl: {error_message}")
    if not pages:
        raise CrawlError("Crawl completed but returned no readable page content. The site may require JavaScript, block automated access, or expose little text.")

    if failed_pages:
        logger.warning("Some pages failed during crawl failed_pages=%s successful_pages=%s", failed_pages, len(pages))

    ordered_pages = sorted(pages.items(), key=lambda item: page_priority(item[0]))
    full_content = "\n\n".join(f"SOURCE: {url}\n{text}" for url, text in ordered_pages)
    logger.info(
        "Company site extraction complete successful_pages=%s failed_pages=%s page_limit=%s extracted_chars=%s",
        len(ordered_pages), len(failed_pages), page_limit, len(full_content),
    )
    if len(full_content) > settings.max_content_chars:
        logger.warning(
            "Crawled site content exceeded MAX_CONTENT_CHARS; selecting fact-dense excerpts across priority pages chars=%s limit=%s pages=%s",
            len(full_content), settings.max_content_chars, len(ordered_pages),
        )
        return prepare_company_content(
            full_content,
            max_chars=settings.max_content_chars,
            per_page_chars=settings.crawl_page_max_chars,
        )
    return full_content

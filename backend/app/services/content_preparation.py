"""Prepare crawled company pages for a bounded, useful LLM prompt."""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

SOURCE_RE = re.compile(r"(?:^|\n{2,})SOURCE:\s*(https?://[^\s]+)\s*\n", re.I)
BOILERPLATE = re.compile(
    r"cookie|privacy preferences|accept all|manage cookies|skip to content|all rights reserved|"
    r"terms of use|privacy policy|javascript is disabled|enable javascript|subscribe to our newsletter|"
    r"back to top|follow us on|loading|please wait|page not found|error 404|"
    r"we use cookies|cookie settings|cookie policy|gdpr|data protection|"
    r"unsubscribe|opt.out|do not sell|ccpa|consent",
    re.I,
)
NAV_ONLY = re.compile(
    r"^(home|menu|navigation|about(?: us)?|our company|services|products|solutions|contact(?: us)?|"
    r"login|sign in|search|careers|blog|news|privacy|terms|faq|sitemap)\s*[›»|·-]*$",
    re.I,
)
FACT_TERMS = re.compile(
    r"company|business|industry|service|solution|product|technology|software|platform|client|customer|"
    r"audience|mission|vision|founded|team|expert|speciali[sz]|manufactur|deliver|provide|offer|"
    r"headquarter|location|contact|sector|market|experience|certif|partner|brand|quality|support|"
    r"process|workflow|approach|challenge|problem|recruit|staff|talent|hire|customer|candidate",
    re.I,
)
# Patterns indicating non-essential content that should be deprioritized
LOW_VALUE = re.compile(
    r"(?:read more|click here|view all|see more|load more|share this|tweet this|"
    r"previous post|next post|related articles|you may also like|popular posts|"
    r"leave a comment|comments? \(\d+\)|reply|no comments|tags?:|categories?:|"
    r"posted on|published on|by admin|by author|admin|sidebar|widget|"
    r"advertisement|sponsored|ad\b|promo)",
    re.I,
)


def _canonical_url(url: str) -> str:
    parts = urlsplit(url.strip())
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, "", ""))


def page_priority(url: str) -> int:
    path = urlsplit(url).path.strip("/").lower()
    if not path:
        return 0
    if re.search(r"about|company|who-we-are|our-story", path):
        return 1
    if re.search(r"service|what-we-do|product|platform", path):
        return 2
    if re.search(r"how-we-work|our-process|process|approach|methodology", path):
        return 3
    if re.search(r"industr|sector|solution", path):
        return 4
    if re.search(r"contact|location", path):
        return 5
    return 6


def is_skippable_company_url(url: str) -> bool:
    path = urlsplit(url).path.lower()
    return bool(re.search(
        r"(?:^|/)(?:blogs?|news|press|articles?|categories?|tags?|authors?|archives?|"
        r"privacy(?:-[^/]+)?|terms?(?:-[^/]+)?|conditions?|cookie(?:-[^/]+)?|careers?|jobs?|events?)(?:/|$)|/\d{4}/\d{1,2}(?:/|$)",
        path,
    ))


def extract_page_content(text: str, *, max_chars: int) -> str:
    """Keep company facts from one crawled page, not its full page chrome."""
    segments = _segments(text)
    if not segments:
        return ""
    if sum(map(len, segments)) <= max_chars:
        return "\n".join(segments)

    def score(item: tuple[int, str]) -> tuple[int, int, int]:
        index, segment = item
        fact_score = len(FACT_TERMS.findall(segment))
        low_value_penalty = -len(LOW_VALUE.findall(segment))
        return (fact_score, low_value_penalty, -index)

    ranked = sorted(enumerate(segments), key=score, reverse=True)
    selected: list[tuple[int, str]] = []
    used = 0
    # Always keep the opening description: it is commonly the clearest statement
    # of what the business does, even when it has few industry keywords.
    for index, segment in ranked:
        if index == 0 and len(segment) <= max_chars:
            selected.append((index, segment))
            used = len(segment)
            break
    for index, segment in ranked:
        if any(existing_index == index for existing_index, _ in selected):
            continue
        # Skip low-value segments when we have enough high-value content
        if LOW_VALUE.search(segment) and used > max_chars // 3:
            continue
        extra = len(segment) + (1 if selected else 0)
        if used + extra <= max_chars:
            selected.append((index, segment))
        elif not selected and max_chars > 0:
            selected.append((index, segment[:max_chars].rsplit(" ", 1)[0]))
        used = sum(len(value) + 1 for _, value in selected)
    return "\n".join(value for _, value in sorted(selected))[:max_chars]


def parse_source_pages(content: str) -> list[tuple[str, str]]:
    """Read the crawler's SOURCE-delimited format; accept plain text as one page."""
    matches = list(SOURCE_RE.finditer(content or ""))
    if not matches:
        return [("Website content", content or "")]
    pages: list[tuple[str, str]] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(content)
        pages.append((match.group(1).strip(), content[match.end():end].strip()))
    return pages


def _segments(text: str) -> list[str]:
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text or "")
    text = re.sub(r"[ \t]+", " ", text)
    raw = re.split(r"\n+|(?<=[.!?])\s+(?=[A-Z0-9#])", text)
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw:
        item = re.sub(r"^\s{0,3}(?:#{1,6}|[-*•>|]+)\s*", "", item).strip()
        item = re.sub(r"\s+", " ", item)
        key = item.casefold().strip(" .|-")
        if len(item) < 12 or BOILERPLATE.search(item) or NAV_ONLY.fullmatch(item):
            continue
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(item)
    return cleaned


def normalize_source_pages(content: str) -> list[tuple[str, list[str]]]:
    """Remove duplicate pages and repeated boilerplate while preserving useful facts."""
    pages = parse_source_pages(content)
    pages.sort(key=lambda page: page_priority(page[0]))
    unique_pages: list[tuple[str, list[str]]] = []
    seen_urls: set[str] = set()
    page_fingerprints: set[str] = set()
    for url, text in pages:
        canonical = _canonical_url(url) if url.startswith(("http://", "https://")) else url.casefold()
        if canonical in seen_urls:
            continue
        seen_urls.add(canonical)
        segments = _segments(text)
        fingerprint = " ".join(segments).casefold()
        if not segments or fingerprint in page_fingerprints:
            continue
        page_fingerprints.add(fingerprint)
        unique_pages.append((url, segments))

    # Keep the first, highest-priority copy of repeated shared text, then remove
    # the redundant copies from following pages.
    seen_short_segments: set[str] = set()
    result = []
    for url, segments in unique_pages:
        filtered = []
        for segment in segments:
            key = segment.casefold()
            if len(segment) >= 180 or key not in seen_short_segments:
                filtered.append(segment)
            if len(segment) < 180:
                seen_short_segments.add(key)
        if filtered:
            result.append((url, filtered))
    return result


def _score(segment: str, order: int) -> tuple[int, int]:
    return (len(FACT_TERMS.findall(segment)), -order)


def prepare_company_content(content: str, *, max_chars: int, per_page_chars: int) -> str:
    """Select high-information page passages under both page and total budgets.

    Source order is retained in the output. Homepage and corporate sections get
    first access to the global budget, while a small excerpt from every useful
    page is preserved whenever the budget permits.
    """
    pages = normalize_source_pages(content)
    if not pages:
        return ""
    # Priority pages receive a larger share; later pages still get a useful floor.
    weights = [6, 5, 4, 3, 2, *([1] * max(0, len(pages) - 5))][:len(pages)]
    total_weight = sum(weights) or 1
    source_overhead = sum(len(f"SOURCE: {url}\n") for url, _ in pages) + max(0, len(pages) - 1) * 2
    content_budget = max(0, max_chars - source_overhead)
    remaining = max_chars
    output: list[str] = []
    for idx, (url, segments) in enumerate(pages):
        heading = f"SOURCE: {url}\n"
        header_cost = min(len(heading), remaining)
        local_budget = min(per_page_chars, int(content_budget * weights[idx] / total_weight))
        local_budget = min(local_budget, max(0, remaining - header_cost))
        ranked = sorted(enumerate(segments), key=lambda pair: _score(pair[1], pair[0]), reverse=True)
        selected: list[tuple[int, str]] = []
        used = 0
        for order, segment in ranked:
            # Skip low-value content in budget-constrained scenarios
            if LOW_VALUE.search(segment) and used > local_budget // 3:
                continue
            extra = len(segment) + (1 if selected else 0)
            if used + extra <= local_budget:
                selected.append((order, segment))
                used += extra
            elif not selected and local_budget > 0:
                clipped = segment[:local_budget].rsplit(" ", 1)[0]
                if clipped:
                    selected.append((order, clipped))
                    used = len(clipped)
        if not selected:
            continue
        body = "\n".join(value for _, value in sorted(selected))
        block = heading + body
        output.append(block)
        remaining -= len(block) + 2
        if remaining <= 0:
            break
    return "\n\n".join(output)[:max_chars]

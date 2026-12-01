"""Company-aware daily research: today's worldwide news in the company's field + the company's own offerings."""

import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.clock import today_local
from app.database.models import Company
from app.services import tavily_service
from app.services.analyzer import analyze_company
from app.services.crawler import crawl_website
from app.services.gemini_service import generate_json
from app.services.tavily_service import TavilySearchError

logger = logging.getLogger(__name__)

PLACEHOLDERS = {"", "string", "str", "n/a", "na", "none", "null", "unknown", "company", "your company",
                "example", "test", "-"}
MAX_RESULTS = 8
MAX_TREND = 5
MAX_COMPANY = 4
MAX_TREND_AGE_DAYS = 14


class CompanyNotFoundError(LookupError):
    pass


# ---------- small helpers ----------

def _real(value) -> str:
    """Return the text, or '' when it is empty or a placeholder like 'string'."""
    text = str(value or "").strip()
    return "" if text.lower() in PLACEHOLDERS else text


def _real_list(values) -> list[str]:
    if not isinstance(values, list):
        return []
    out: list[str] = []
    for value in values:
        text = _real(value)
        if text and text not in out:
            out.append(text)
    return out


def _canon(url: str) -> str:
    return url.rstrip("/").lower()


def _terms(company: Company) -> set[str]:
    values = [_real(company.industry), *_real_list(company.services), *_real_list(company.products),
              *_real_list(company.problems_solved), *_real_list(company.process), *_real_list(company.content_topics)]
    return {w.lower() for value in values for w in re.findall(r"[\w+#.-]{3,}", value.lower())}


def _clean_mojibake(text: str) -> str:
    markers = ("Ã", "Â", "â€", "ðŸ")
    if not any(marker in text for marker in markers):
        return text
    try:
        repaired = text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text
    old_bad = sum(text.count(m) for m in markers)
    new_bad = sum(repaired.count(m) for m in markers)
    return repaired if new_bad < old_bad else text


def _age_days(value) -> int | None:
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(str(value))
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - dt).days


# ---------- step 1: repair a bad company profile ----------

def _needs_repair(company: Company) -> bool:
    if not _real(company.company_name) or not _real(company.industry):
        return True
    return not (_real_list(company.services) or _real_list(company.products) or _real_list(company.content_topics))


async def _repair_profile(company: Company, db: Session) -> None:
    logger.info("Company profile looks incomplete or wrong; re-reading %s", company.website_url)
    try:
        content = await crawl_website(company.website_url)
    except Exception:
        logger.warning("Could not re-read the website for the profile repair.", exc_info=True)
        return
    text = content if isinstance(content, str) else json.dumps(content, default=str, ensure_ascii=False)
    try:
        # Reuse the bounded analyzer so profile repair follows the same compact
        # extraction and LLM input budget as initial website analysis.
        data = (await analyze_company(text)).model_dump()
    except Exception:
        logger.warning("Profile repair with Gemini failed.", exc_info=True)
        return
    if not isinstance(data, dict):
        return

    if not _real(company.company_name) and _real(data.get("company_name")):
        company.company_name = _real(data["company_name"])[:500]
    if not _real(company.industry) and _real(data.get("industry")):
        company.industry = _real(data["industry"])[:500]
    if not _real(company.overview) and _real(data.get("overview")):
        company.overview = _real(data["overview"])
    if not _real(company.brand_tone) and _real(data.get("brand_tone")):
        company.brand_tone = _real(data["brand_tone"])[:500]
    for field in ("services", "products", "problems_solved", "process", "technologies", "target_audience", "strengths", "content_topics"):
        cleaned = _real_list(data.get(field))
        if cleaned and not _real_list(getattr(company, field)):
            setattr(company, field, cleaned[:15])
    try:
        db.commit()
        db.refresh(company)
        logger.info("Company profile repaired: name=%s, industry=%s", company.company_name, company.industry)
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Could not save the repaired profile.")


# ---------- step 2: plan today's research ----------

def _profile_dict(company: Company) -> dict:
    return {
        "company_name": _real(company.company_name),
        "website": company.website_url,
        "industry": _real(company.industry),
        "overview": _real(company.overview)[:600],
        "services": _real_list(company.services)[:10],
        "products": _real_list(company.products)[:10],
        "problems_solved": _real_list(company.problems_solved)[:10],
        "process": _real_list(company.process)[:10],
        "technologies": _real_list(company.technologies)[:10],
        "target_audience": _real_list(company.target_audience)[:6],
        "content_topics": _real_list(company.content_topics)[:10],
    }


def _fallback_plan(company: Company) -> dict:
    today = today_local().strftime("%B %d, %Y")
    industry = _real(company.industry) or "technology"
    offers = ", ".join(_real_list(company.services)[:3] + _real_list(company.products)[:3])
    return {
        "business_type": "mixed",
        "domain": industry,
        "trend_queries": [
            f"{industry} news today {today}",
            f"biggest {industry} trends this week",
            f"top {industry} announcements {today}",
        ],
        "company_queries": [f"{offers} trends and insights {today_local().year}"] if offers else [],
        "match_terms": sorted(_terms(company))[:14],
        "avoid_terms": [],
    }


def _str_list(value, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []
    return [v.strip() for v in value if isinstance(v, str) and v.strip()][:limit]


async def _plan(company: Company) -> dict:
    today = today_local().strftime("%B %d, %Y")
    ask = (
        f"Today is {today}. You plan the daily Instagram research for the company below.\n"
        "1. business_type: 'service' (sells services), 'product' (sells products), 'consulting' (advisory / consulting) or 'mixed'.\n"
        "2. domain: the company's field in 2 to 5 plain words (for example 'IT services and software development').\n"
        "3. trend_queries: exactly 3 web-search queries that find TODAY's or this week's biggest WORLDWIDE news and trends "
        "in that domain (global, not local). Use the words 'today' or 'this week'. Use ordinary words of the field and "
        "never the company's own name.\n"
        "4. company_queries: exactly 2 web-search queries about the company's own offerings (its services if business_type "
        "is service, its products if product, its consulting topics if consulting): current trends, customer problems or "
        "opportunities. Do not use the company's name when it is an ordinary English word.\n"
        "5. match_terms: 8 to 14 lowercase words or phrases that a relevant article in this field would contain.\n"
        "6. avoid_terms: lowercase words that signal an unrelated meaning of a word in the company's name or field "
        "(for example 'guitar', 'music', 'recipe'). Use an empty list if none.\n"
        'Return JSON only: {"business_type": "", "domain": "", "trend_queries": [], "company_queries": [], '
        '"match_terms": [], "avoid_terms": []}\n'
        + json.dumps(_profile_dict(company), ensure_ascii=False)
    )
    fallback = _fallback_plan(company)
    try:
        data = await generate_json(ask)
    except Exception:
        logger.warning("Research planner failed; using the simple plan.", exc_info=True)
        return fallback
    if not isinstance(data, dict):
        return fallback

    plan = {
        "business_type": data.get("business_type") if isinstance(data.get("business_type"), str) else "mixed",
        "domain": (data.get("domain") or "").strip() if isinstance(data.get("domain"), str) else "",
        "trend_queries": _str_list(data.get("trend_queries"), 3),
        "company_queries": _str_list(data.get("company_queries"), 2),
        "match_terms": [t.lower() for t in _str_list(data.get("match_terms"), 14)],
        "avoid_terms": [t.lower() for t in _str_list(data.get("avoid_terms"), 10)],
    }
    if not plan["domain"]:
        plan["domain"] = fallback["domain"]
    if not plan["trend_queries"]:
        plan["trend_queries"] = fallback["trend_queries"]
    if not plan["company_queries"]:
        plan["company_queries"] = fallback["company_queries"]
    if not plan["match_terms"]:
        plan["match_terms"] = fallback["match_terms"]
    logger.info("Research plan: type=%s domain=%s trend=%s company=%s",
                plan["business_type"], plan["domain"], plan["trend_queries"], plan["company_queries"])
    return plan


# ---------- step 3: search (worldwide trends + company keywords) ----------

async def _search_all(plan: dict) -> tuple[list[dict], dict[str, str]]:
    jobs = [(q, "news", "trend") for q in plan["trend_queries"]] + \
           [(q, "general", "company") for q in plan["company_queries"]]
    outcomes = await asyncio.gather(
        *[tavily_service.search(q, topic=topic, search_depth="basic", max_results=6) for q, topic, _ in jobs],
        return_exceptions=True,
    )
    found: dict[str, dict] = {}
    track: dict[str, str] = {}
    last_error: Exception | None = None
    for (query, _topic, kind), hits in zip(jobs, outcomes):
        if isinstance(hits, TavilySearchError):
            logger.warning("Tavily search failed for '%s': %s", query, hits)
            last_error = hits
            continue
        if isinstance(hits, BaseException):
            logger.warning("Search error for '%s': %s", query, type(hits).__name__)
            continue
        for hit in hits:
            url = hit.get("url")
            if not url:
                continue
            key = _canon(url)
            if key in found:
                continue
            found[key] = {
                "title": hit.get("title") or "",
                "url": url,
                "snippet": _clean_mojibake(hit.get("content") or ""),
                "score": hit.get("score"),
                "source_domain": (urlsplit(url).hostname or "").removeprefix("www."),
                "published_date": hit.get("published_date"),
            }
            track[key] = kind
    if not found and last_error:
        raise last_error

    # drop stale worldwide news (undated items are kept)
    fresh: list[dict] = []
    for key, item in found.items():
        age = _age_days(item.get("published_date"))
        if track.get(key) == "trend" and age is not None and age > MAX_TREND_AGE_DAYS:
            continue
        fresh.append(item)
    return fresh, track


# ---------- step 4: strict relevance filter ----------

def _rank_local(items: list[dict], plan: dict, company: Company) -> list[dict]:
    terms = set(plan["match_terms"]) | _terms(company)
    avoid = set(plan["avoid_terms"])
    scored = []
    for item in items:
        text = f"{item['title']} {item['snippet']}".lower()
        if any(a in text for a in avoid):
            continue
        overlap = sum(1 for t in terms if t in text)
        if overlap or not terms:
            scored.append((overlap, item.get("score") or 0, item))
    scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
    return [s[2] for s in scored]


def rank_relevant(company: Company, items: list[dict]) -> list[dict]:
    """Compatibility helper for ranking against the saved company profile alone."""
    return _rank_local(items, {"match_terms": [], "avoid_terms": []}, company)


async def _filter(company: Company, plan: dict, items: list[dict], track: dict[str, str]) -> list[dict]:
    if not items:
        return []
    ask = (
        "You are a strict relevance editor for a company's Instagram account.\n"
        f"Company field: {plan['domain']} (business type: {plan['business_type']}).\n"
        "Keep a result ONLY if it is (a) real news or insight about this field, or (b) directly useful for this "
        "company's services / products / expertise. Reject: items using a different meaning of a word "
        "(music, sports, entertainment, celebrities, politics, crime), ads, login pages, company directories, "
        "job posts, and generic stories unrelated to the field. Prefer fresh news.\n"
        'Return JSON only: {"relevant_indexes": [integers, best first]}. Never add results.\n'
        + json.dumps(
            {
                "company": _profile_dict(company),
                "results": [
                    {"index": i, "kind": track.get(_canon(r["url"]), "company"), "title": r["title"],
                     "snippet": r["snippet"][:300], "published": r.get("published_date")}
                    for i, r in enumerate(items)
                ],
            },
            ensure_ascii=False,
        )
    )
    try:
        reviewed = await generate_json(ask)
        indexes = reviewed.get("relevant_indexes", []) if isinstance(reviewed, dict) else []
        chosen = [items[i] for i in indexes if isinstance(i, int) and 0 <= i < len(items)]
    except Exception:
        logger.warning("Gemini relevance review failed; using local ranking.", exc_info=True)
        chosen = _rank_local(items, plan, company)
    return chosen


def _balance(items: list[dict], track: dict[str, str]) -> list[dict]:
    out: list[dict] = []
    n_trend = n_company = 0
    for item in items:
        if track.get(_canon(item["url"]), "company") == "trend":
            if n_trend >= MAX_TREND:
                continue
            n_trend += 1
        else:
            if n_company >= MAX_COMPANY:
                continue
            n_company += 1
        out.append(item)
        if len(out) >= MAX_RESULTS:
            break
    return out


# ---------- public entry point ----------

async def research_company(company_id: int, db: Session) -> dict:
    company = db.get(Company, company_id)
    if company is None:
        raise CompanyNotFoundError(f"Company {company_id} was not found.")

    if _needs_repair(company):
        await _repair_profile(company, db)

    plan = await _plan(company)
    queries = [*plan["trend_queries"], *plan["company_queries"]]

    try:
        items, track = await _search_all(plan)
    except TavilySearchError:
        logger.exception("Research failed for company_id=%s", company_id)
        raise

    chosen = await _filter(company, plan, items, track)
    results = _balance(chosen, track)
    return {
        "company_name": _real(company.company_name),
        "queries": queries,
        "research_results": results,
        "status": "completed" if results else "no_results",
    }

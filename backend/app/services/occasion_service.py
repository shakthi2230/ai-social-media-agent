"""Pick today's special day for post 1 (festival, national day, famous birthday) and remember what was used."""

import asyncio
import json
import logging
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from app.services import tavily_service
from app.core.clock import today_local
from app.services.gemini_service import generate_json

logger = logging.getLogger(__name__)

DATA_FILE = Path(__file__).resolve().parents[2] / "data" / "occasions.json"
KEEP_DAYS = 3
KINDS = {"festival", "national_day", "world_day", "birthday", "milestone"}
FIXED_OCCASIONS = {
    (3, 8): {
        "kind": "world_day",
        "name": "International Women's Day",
        "description": "Recognize women's achievements and advance equal rights and opportunities.",
        "source_url": "https://www.un.org/en/observances/international-womens-day",
    },
    (10, 15): {
        "kind": "birthday",
        "name": "A. P. J. Abdul Kalam",
        "role": "Aerospace scientist, educator and former President of India",
        "source_url": "https://www.presidentofindia.gov.in/dr-apj-abdul-kalam-profile",
        "image_url": "https://www.presidentofindia.gov.in/sites/default/files/2023-05/a._p._j._abdul_kalam.jpg",
    },
}


# ---------- memory (which special days were already used today) ----------

def _load() -> dict:
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(store: dict) -> None:
    try:
        DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        DATA_FILE.write_text(json.dumps(store, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        logger.warning("Could not save the special-day memory.", exc_info=True)


def mark_used(company_id: int, name: str) -> None:
    today = today_local().isoformat()
    store = _load()
    entry = store.setdefault(today, {}).setdefault(str(company_id), {"candidates": None, "used": []})
    if name not in entry["used"]:
        entry["used"].append(name)
    _save(store)


# ---------- quote verification ----------

def _words(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower()).split()


def _quote_in(quote: str, corpus: str) -> bool:
    """True when (almost) every 4-word window of the quote really appears in the search results."""
    q = _words(quote)
    if len(q) < 4:
        return False
    hay = " ".join(_words(corpus))
    windows = [" ".join(q[i:i + 4]) for i in range(len(q) - 3)]
    hits = sum(1 for w in windows if w in hay)
    return hits / len(windows) >= 0.8


async def _attach_quote(cand: dict) -> None:
    """Find ONE real quote by this person. If it cannot be verified, the quote stays empty."""
    cand["quote"] = ""
    cand["quote_author"] = cand["name"]
    try:
        hits = await tavily_service.search(
            f"{cand['name']} famous quotes", topic="general", search_depth="basic", max_results=6
        )
    except Exception:
        logger.warning("Quote search failed for %s", cand["name"], exc_info=True)
        return
    items = [{"title": h.get("title") or "", "text": (h.get("content") or "")[:700]} for h in hits]
    corpus = "\n".join(f"{i['title']} {i['text']}" for i in items)
    ask = (
        f"Choose ONE short, inspiring quote (maximum 18 words) by {cand['name']} that appears WORD FOR WORD in the "
        "search results below and is clearly attributed to this person. Do not use any quote from memory. "
        'If there is none, return an empty string.\nReturn JSON only: {"quote": ""}\n'
        + json.dumps({"results": items}, ensure_ascii=False)
    )
    try:
        data = await generate_json(ask)
    except Exception:
        logger.warning("Quote selection failed for %s", cand["name"], exc_info=True)
        return
    quote = " ".join(str(data.get("quote") or "").split()).strip("\"'\u201c\u201d") if isinstance(data, dict) else ""
    if quote and len(_words(quote)) <= 24 and _quote_in(quote, corpus):
        cand["quote"] = quote
        logger.info("Verified quote found for %s", cand["name"])
    else:
        logger.info("No verified quote for %s; the post will have no quote.", cand["name"])


# ---------- finding today's candidates ----------

async def _find_candidates(today: date, company: dict[str, Any]) -> list[dict]:
    month_day = f"{today.strftime('%B')} {today.day}"
    industry = str(company.get("industry") or "").strip() or "technology"
    queries = [
        f"important days and festivals observed in India on {month_day} {today.year}",
        f"famous Indian achievers scientists leaders born on {month_day}",
        f"famous {industry} pioneers inventors born on {month_day}",
        f"{month_day} this day in history India science technology milestone",
    ]
    outcomes = await asyncio.gather(
        *[tavily_service.search(q, topic="general", search_depth="basic", max_results=6) for q in queries],
        return_exceptions=True,
    )

    results: list[dict] = []
    seen: set[str] = set()
    failures = 0
    for hits in outcomes:
        if isinstance(hits, BaseException):
            failures += 1
            logger.warning("Special-day search failed: %s", type(hits).__name__)
            continue
        for hit in hits:
            url = hit.get("url")
            if not url or url in seen:
                continue
            seen.add(url)
            results.append({"title": hit.get("title") or "", "url": url, "snippet": (hit.get("content") or "")[:450]})
    if failures == len(queries):
        raise RuntimeError("All special-day searches failed.")

    ask = (
        f"Today is {today.strftime('%A, %B %d, %Y')}. The audience is a company in Chennai, Tamil Nadu, India. "
        f"The company's field: {industry}.\n"
        "List the special days of TODAY that are worth one Instagram post, best first. Allowed kinds:\n"
        "- festival (national, Tamil, South Indian or widely celebrated Indian festivals falling today)\n"
        "- national_day (national days of India, for example Republic Day, Engineers' Day, Teachers' Day, "
        "National Science Day)\n"
        "- world_day (widely observed international days)\n"
        "- birthday (birthdays of widely respected achievers: scientists, engineers, inventors, technology and "
        "business leaders, educators, sportspeople, artists; Indian achievers first, then global pioneers, then "
        "pioneers of the company's field)\n"
        "- milestone (anniversary of a well-documented historic achievement in science, space or technology)\n"
        "RULES:\n"
        "- The search results are the source of truth. A movable festival counts only when the results confirm it is today.\n"
        "- You may add a fixed-date item from your own knowledge only when you are completely certain of the date; "
        "set confident=false whenever there is any doubt.\n"
        "- Rank by importance for an Indian audience: 1) a major festival or national day happening today, "
        "2) iconic Indian achievers (for example Dr. A. P. J. Abdul Kalam), 3) pioneers of the company's field, "
        "4) others. When many birthdays share the date, keep only the most significant and respected ones.\n"
        "- Skip divisive political figures, anyone with a major public controversy, religious content beyond a "
        "neutral festival greeting, and death anniversaries.\n"
        'Return JSON only: {"candidates": [{"kind": "", "name": "", "role": "", "description": "", '
        '"importance": 1, "confident": true, "source_url": ""}]} with at most 6 items. For a birthday, name is the '
        "person's full name and role is what they achieved in at most 12 words. For other kinds, name is the "
        "occasion's name and role is empty. description is at most 20 words on why it matters. importance is 1 to 10.\n"
        + json.dumps({"search_results": results[:24]}, ensure_ascii=False)
    )
    data = await generate_json(ask)
    raw = data.get("candidates") if isinstance(data, dict) else None

    out: list[dict] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").strip().lower()
        name = " ".join(str(item.get("name") or "").split())
        if kind not in KINDS or not name:
            continue
        try:
            importance = int(item.get("importance") or 5)
        except (TypeError, ValueError):
            importance = 5
        out.append(
            {
                "kind": kind,
                "name": name[:90],
                "role": " ".join(str(item.get("role") or "").split())[:140],
                "description": " ".join(str(item.get("description") or "").split())[:200],
                "importance": max(1, min(10, importance)),
                "confident": bool(item.get("confident")),
                "source_url": str(item.get("source_url") or "")[:500],
            }
        )
    out.sort(key=lambda c: (not c["confident"], -c["importance"]))
    return out


# ---------- public entry point ----------

async def pick_occasion(company_id: int, company: dict[str, Any]) -> dict | None:
    """Choose today's strongest verified occasion, including on batch retries."""
    today = today_local()
    store = _load()
    cutoff = (today - timedelta(days=KEEP_DAYS)).isoformat()
    store = {d: v for d, v in store.items() if isinstance(d, str) and d >= cutoff}
    entry = store.setdefault(today.isoformat(), {}).setdefault(str(company_id), {"candidates": None, "used": []})

    fixed = FIXED_OCCASIONS.get((today.month, today.day))
    cached = (entry.get("candidates") or [{}])[0]
    if fixed and any(cached.get(key) != value for key, value in fixed.items()):
        entry["candidates"] = [dict(fixed, confident=True)]
        _save(store)
    elif entry.get("candidates") is None:
        try:
            entry["candidates"] = await _find_candidates(today, company)
        except Exception:
            logger.warning("Could not find today's special days.", exc_info=True)
            return None  # not cached, so the next try searches again
        _save(store)

    for cand in entry["candidates"]:
        if not cand.get("confident"):
            continue
        if cand["kind"] == "birthday" and "quote" not in cand:
            await _attach_quote(cand)
            _save(store)
        logger.info("Today's special day: %s (%s)", cand["name"], cand["kind"])
        return dict(cand)

    logger.info("No verified special day for today; post 1 will be a thought of the day.")
    return None

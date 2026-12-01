"""Compare new concepts with the company's past posts."""

import json
import re
from difflib import SequenceMatcher


def prompt_fields(raw: str) -> dict:
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def normalized(value: str) -> str:
    return " ".join(re.findall(r"\w+", value.casefold()))


def content_record(concept: str, caption: str, prompt: str) -> dict:
    spec = prompt_fields(prompt)
    card = spec.get("card") or {}
    return {
        "concept": concept, "headline": spec.get("headline") or concept, "caption": caption,
        "lines": card.get("lines") or [],
        "quote": (card.get("quote") or {}).get("text") or "",
        "source_url": spec.get("source_url") or "",
        "topic": spec.get("post_type") or "",
        "occasion": spec.get("occasion") or "",
        "visual": spec.get("visual_prompt") or "",
    }


def _similar(first: str, second: str, threshold: float) -> bool:
    first, second = normalized(first), normalized(second)
    if not first or not second:
        return False
    if first == second:
        return True
    if min(len(first), len(second)) < 12:
        return False
    return SequenceMatcher(None, first, second, autojunk=False).ratio() >= threshold


def repeat_reason(candidate: dict, history: list[dict]) -> str | None:
    for previous in history:
        if _similar(candidate["quote"], previous["quote"], .90):
            return "a reused quote"
        if candidate["source_url"] and candidate["topic"] == previous["topic"] == "trending_for_company":
            if candidate["source_url"].split("?")[0].rstrip("/") == previous["source_url"].split("?")[0].rstrip("/"):
                return "a previously used news source"
        same_occasion = candidate["occasion"] and candidate["occasion"] == previous["occasion"]
        if candidate["topic"] == previous["topic"] == "quick_tips":
            def tip(value: str) -> str:
                return re.sub(r"^\s*\d+[.)]\s*", "", value)
            if sum(
                any(_similar(tip(line), tip(old), .85) for old in previous["lines"])
                for line in candidate["lines"]
            ) >= 2:
                return "previously used quick tips"
        if (not same_occasion and _similar(candidate["headline"], previous["headline"], .88)) or (
            _similar(candidate["caption"], previous["caption"], .83)
            or _similar(" ".join(candidate["lines"]), " ".join(previous["lines"]), .83)
        ):
            return "a repeated headline, angle or set of tips"
    return None

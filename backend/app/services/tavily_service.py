"""Tavily search provider, isolated from API routes and research orchestration."""

import logging
from typing import Any

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class TavilySearchError(RuntimeError):
    """Sanitized search provider failure."""


def _normalize_result(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": item.get("title") or "",
        "url": item.get("url") or "",
        "content": item.get("content") or item.get("snippet") or "",
        "score": item.get("score"),
        "published_date": item.get("published_date") or item.get("publishedDate") or item.get("date"),
    }


async def search(
    query: str,
    topic: str = "general",
    search_depth: str = "basic",
    max_results: int = 5,
    timeout_seconds: float = 20,
    include_images: bool = False,
) -> list[dict[str, Any]]:
    settings = get_settings()
    if not settings.tavily_api_key:
        raise TavilySearchError("TAVILY_API_KEY is not configured in backend/.env.")
    if not query.strip():
        raise ValueError("Search query must not be empty.")
    if topic not in {"general", "news"}:
        raise ValueError("topic must be 'general' or 'news'.")
    if search_depth not in {"basic", "advanced"}:
        raise ValueError("search_depth must be 'basic' or 'advanced'.")
    if not 1 <= max_results <= 20:
        raise ValueError("max_results must be between 1 and 20.")

    try:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            response = await client.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": settings.tavily_api_key,
                    "query": query,
                    "topic": topic,
                    "search_depth": search_depth,
                    "max_results": max_results,
                    "include_images": include_images,
                },
            )
            response.raise_for_status()
            payload = response.json()
    except httpx.TimeoutException as exc:
        logger.warning("Tavily search timed out (topic=%s)", topic)
        raise TavilySearchError("Tavily search timed out.") from exc
    except httpx.HTTPStatusError as exc:
        logger.warning("Tavily returned HTTP %s", exc.response.status_code)
        raise TavilySearchError(f"Tavily search failed with HTTP {exc.response.status_code}.") from exc
    except httpx.RequestError as exc:
        logger.error("Tavily connection failed (%s)", type(exc).__name__)
        raise TavilySearchError("Tavily search request failed due to a connection error.") from exc
    except ValueError as exc:
        logger.warning("Tavily returned invalid JSON")
        raise TavilySearchError("Tavily returned an invalid JSON response.") from exc
    except Exception as exc:
        logger.error("Tavily API request failed (%s)", type(exc).__name__)
        raise TavilySearchError("Tavily search request failed.") from exc

    results = payload.get("results", []) if isinstance(payload, dict) else []
    if not results:
        return []
    normalized = [_normalize_result(item) for item in results if isinstance(item, dict) and item.get("url")]
    image_results = payload.get("images", []) if isinstance(payload, dict) else []
    images = [item.get("url") if isinstance(item, dict) else item for item in image_results]
    images = [url for url in images if isinstance(url, str) and url.startswith(("https://", "http://"))][:6]
    if normalized and images:
        normalized[0]["images"] = images
    return normalized

from functools import lru_cache
from pathlib import Path

import os

from dotenv import load_dotenv

BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings:
    def __init__(self) -> None:
        load_dotenv(BACKEND_ROOT / ".env", override=False)
        self.groq_api_key = os.getenv("GROQ_API_KEY") or None
        self.groq_model = os.getenv("GROQ_MODEL") or None
        self.tavily_api_key = os.getenv("TAVILY_API_KEY") or None
        self.gemini_api_key = os.getenv("GEMINI_API_KEY") or None
        self.gemini_model = os.getenv("GEMINI_MODEL") or None
        self.gemini_image_model = os.getenv("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image")
        self.crawl_timeout_seconds = int(os.getenv("CRAWL_TIMEOUT_SECONDS", "25"))
        self.max_crawl_pages = int(os.getenv("MAX_CRAWL_PAGES", "8"))
        self.crawl_max_business_pages = int(os.getenv("CRAWL_MAX_BUSINESS_PAGES", "5"))
        self.max_content_chars = int(os.getenv("MAX_CONTENT_CHARS", "60000"))
        self.crawl_page_max_chars = int(os.getenv("CRAWL_PAGE_MAX_CHARS", "3500"))
        self.analyzer_max_input_chars = int(os.getenv("ANALYZER_MAX_INPUT_CHARS", "12000"))
        self.analyzer_max_input_tokens = int(os.getenv("ANALYZER_MAX_INPUT_TOKENS", "3500"))
        self.analyzer_page_max_chars = int(os.getenv("ANALYZER_PAGE_MAX_CHARS", "8000"))
        self.analyzer_chunk_chars = int(os.getenv("ANALYZER_CHUNK_CHARS", "4500"))


@lru_cache
def get_settings() -> Settings:
    return Settings()

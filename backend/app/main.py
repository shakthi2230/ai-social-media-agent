import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.company_admin import router as company_admin_router
from app.api.daily import router as daily_router
from app.api.company_logo import router as company_logo_router
from app.api.post_edit import router as post_edit_router
from app.api.posts import router as posts_router
from app.api.publish import router as publish_router
from app.api.routes import router
from app.core.config import get_settings
from app.database.db import init_db
from app.services.analyzer import AnalysisError
from app.services.crawler import CrawlError
from app.services.gemini_service import GeminiServiceError
from app.services.image_service import ImageServiceError
from app.services.logo_service import LogoError
from app.services.url_safety import UnsafeURLError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parents[1] / "static"
(STATIC_DIR / "generated").mkdir(parents=True, exist_ok=True)
FRONTEND_DIST = os.getenv("FRONTEND_DIST")


@asynccontextmanager
async def lifespan(_: FastAPI):
    get_settings()
    init_db()
    yield


app = FastAPI(title="AI Social Media Marketing Agent API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:4173", "http://127.0.0.1:4173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router, prefix="/api")
app.include_router(company_admin_router, prefix="/api")
app.include_router(company_logo_router, prefix="/api")
app.include_router(posts_router, prefix="/api")
app.include_router(daily_router, prefix="/api")
app.include_router(post_edit_router, prefix="/api")
app.include_router(publish_router, prefix="/api")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


async def api_root():
    return {
        "message": "AI Social Media Marketing Agent API is running",
        "status": "healthy",
        "docs": "/docs",
    }


if FRONTEND_DIST:
    frontend = Path(FRONTEND_DIST)
    app.mount("/assets", StaticFiles(directory=frontend / "assets"), name="frontend-assets")

    async def frontend_index():
        return FileResponse(frontend / "index.html")

    async def frontend_favicon():
        return FileResponse(frontend / "brandpilot-favicon.png")

    for path in ("/", "/studio", "/company", "/research", "/published", "/settings"):
        app.add_api_route(path, frontend_index, methods=["GET"], include_in_schema=False)
    app.add_api_route("/brandpilot-favicon.png", frontend_favicon, methods=["GET"], include_in_schema=False)
else:
    app.add_api_route("/", api_root, methods=["GET"])


@app.get("/health")
async def health():
    return {"status": "healthy"}


@app.exception_handler(UnsafeURLError)
async def unsafe_url_handler(_, exc: UnsafeURLError):
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(CrawlError)
async def crawl_error_handler(_, exc: CrawlError):
    logger.warning("Website crawl failed: %s", exc)
    return JSONResponse(status_code=502, content={"detail": str(exc)})


@app.exception_handler(AnalysisError)
async def analysis_error_handler(_, exc: AnalysisError):
    logger.error("Company analysis failed: %s", exc)
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(GeminiServiceError)
async def gemini_error_handler(_, exc: GeminiServiceError):
    logger.error("Gemini failed: %s", exc)
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(ImageServiceError)
async def image_error_handler(_, exc: ImageServiceError):
    logger.error("Image generation failed: %s", exc)
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(LogoError)
async def logo_error_handler(_, exc: LogoError):
    return JSONResponse(status_code=503, content={"detail": str(exc)})

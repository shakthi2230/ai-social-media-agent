"""Upload a local image to Cloudinary and return a public JPEG URL (Instagram needs JPEG)."""

import hashlib
import logging
import os
import time
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)


class CloudinaryError(RuntimeError):
    pass


async def upload_image(path: Path) -> str:
    cloud = os.getenv("CLOUDINARY_CLOUD_NAME")
    api_key = os.getenv("CLOUDINARY_API_KEY")
    api_secret = os.getenv("CLOUDINARY_API_SECRET")
    if not (cloud and api_key and api_secret):
        raise CloudinaryError("CLOUDINARY_CLOUD_NAME / CLOUDINARY_API_KEY / CLOUDINARY_API_SECRET are not configured.")
    if not path.exists():
        raise CloudinaryError("Image file not found on disk.")

    timestamp = str(int(time.time()))
    folder = "ai-social-agent"
    signature = hashlib.sha1(f"folder={folder}&timestamp={timestamp}{api_secret}".encode()).hexdigest()

    try:
        async with httpx.AsyncClient(timeout=90) as client:
            resp = await client.post(
                f"https://api.cloudinary.com/v1_1/{cloud}/image/upload",
                data={"api_key": api_key, "timestamp": timestamp, "folder": folder, "signature": signature},
                files={"file": (path.name, path.read_bytes(), "image/png")},
            )
    except httpx.HTTPError as exc:
        logger.error("Cloudinary request failed: %s", type(exc).__name__)
        raise CloudinaryError("Could not reach Cloudinary.") from exc

    if resp.status_code != 200:
        try:
            detail = resp.json().get("error", {}).get("message", resp.text[:200])
        except ValueError:
            detail = resp.text[:200]
        logger.error("Cloudinary upload failed (HTTP %s): %s", resp.status_code, detail)
        raise CloudinaryError(f"Cloudinary upload failed (HTTP {resp.status_code}): {detail}")

    secure_url = resp.json().get("secure_url")
    if not secure_url:
        raise CloudinaryError("Cloudinary did not return an image URL.")
    # Instagram accepts JPEG only; Cloudinary converts based on the extension.
    return secure_url.rsplit(".", 1)[0] + ".jpg"
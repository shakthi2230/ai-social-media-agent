"""Free AI image generation with Cloudflare Workers AI (FLUX.1 schnell)."""

import base64
import logging
import os

import httpx

logger = logging.getLogger(__name__)

MODEL = "@cf/black-forest-labs/flux-1-schnell"


class CloudflareImageError(RuntimeError):
    def __init__(self, message: str, quota: bool = False):
        super().__init__(message)
        self.quota = quota


def cloudflare_configured() -> bool:
    return bool(os.getenv("CLOUDFLARE_ACCOUNT_ID") and os.getenv("CLOUDFLARE_API_TOKEN"))


async def generate_flux_image(prompt: str) -> bytes:
    account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID")
    token = os.getenv("CLOUDFLARE_API_TOKEN")
    if not (account_id and token):
        raise CloudflareImageError("CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN are not configured.")

    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{MODEL}"
    text = prompt.strip()[:1800] + " Square composition, no text, no letters, no watermark."
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {token}"},
                json={"prompt": text, "steps": 4},
            )
    except httpx.HTTPError as exc:
        logger.error("Cloudflare image request failed: %s", type(exc).__name__)
        raise CloudflareImageError("Could not reach Cloudflare.") from exc

    if resp.status_code != 200:
        detail = resp.text[:300]
        quota = resp.status_code == 429 or "4006" in detail
        logger.error("Cloudflare image failed (HTTP %s): %s", resp.status_code, detail)
        raise CloudflareImageError(f"Cloudflare image failed (HTTP {resp.status_code}).", quota=quota)

    if resp.headers.get("content-type", "").startswith("image/"):
        return resp.content

    try:
        encoded = (resp.json().get("result") or {}).get("image")
    except ValueError:
        encoded = None
    if not encoded:
        raise CloudflareImageError("Cloudflare returned no image data.")
    return base64.b64decode(encoded)
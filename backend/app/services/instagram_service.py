"""Publish a single image post through the Instagram Graph API."""

import asyncio
import logging
import os

import httpx

logger = logging.getLogger(__name__)


class InstagramError(RuntimeError):
    pass


class InstagramAuthError(InstagramError):
    pass


def _credentials() -> tuple[str, str]:
    account = (os.getenv("IG_USER_ID") or "").strip()
    token = (os.getenv("IG_ACCESS_TOKEN") or "").strip()
    if not account or not token:
        raise InstagramAuthError("Set IG_USER_ID and IG_ACCESS_TOKEN in backend/.env, then restart the backend.")
    return account, token


def _base_url() -> str:
    version = (os.getenv("GRAPH_API_VERSION") or "").strip()
    return f"https://graph.facebook.com/{version}" if version else "https://graph.facebook.com"


def build_caption(caption: str, hashtags: list[str]) -> str:
    tags = " ".join(t if t.startswith("#") else f"#{t}" for t in hashtags[:30])
    return f"{caption.strip()}\n\n{tags}".strip()[:2200]


def _error_text(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        err = body.get("error", {}) if isinstance(body, dict) else {}
        if not isinstance(err, dict):
            return resp.text[:500]
        parts = [err.get("message") or resp.text[:300]]
        if err.get("type"):
            parts.append(f"type {err['type']}")
        if err.get("code") is not None:
            parts.append(f"code {err['code']}")
        if err.get("error_subcode") is not None:
            parts.append(f"subcode {err['error_subcode']}")
        if err.get("error_user_title"):
            parts.append(f"{err['error_user_title']}")
        if err.get("error_user_msg"):
            parts.append(str(err["error_user_msg"]))
        if err.get("fbtrace_id"):
            parts.append(f"Meta trace {err['fbtrace_id']}")
        return " — ".join(parts)
    except (ValueError, TypeError):
        return resp.text[:300]


def _check_auth(resp: httpx.Response) -> None:
    if resp.is_success:
        return
    try:
        error = resp.json().get("error", {})
        code = error.get("code")
    except (ValueError, AttributeError):
        code = None
    if code in (102, 190) or resp.status_code == 401:
        raise InstagramAuthError(
            "Meta rejected the access token. Replace IG_ACCESS_TOKEN in backend/.env with a valid Facebook Page "
            "access token, restart the backend, then retry publishing."
        )


async def validate_publishing_account() -> None:
    account, token = _credentials()
    try:
        async with httpx.AsyncClient(timeout=15, headers={"Authorization": f"Bearer {token}"}) as client:
            response = await client.get(f"{_base_url()}/{account}", params={"fields": "id"})
    except httpx.HTTPError as exc:
        raise InstagramError("Could not reach Meta to verify the Instagram publishing account.") from exc
    _check_auth(response)
    if not response.is_success:
        raise InstagramError("Meta could not read the Instagram account. Check IG_USER_ID and the Page token permissions.")


async def publish_image(image_url: str, caption: str) -> str:
    """Returns the Instagram media id of the published post."""
    ig_user_id, token = _credentials()

    base = _base_url()
    try:
        async with httpx.AsyncClient(timeout=60, headers={"Authorization": f"Bearer {token}"}) as client:
            # 1) create media container
            resp = await client.post(
                f"{base}/{ig_user_id}/media",
                data={"image_url": image_url, "caption": caption},
            )
            _check_auth(resp)
            if resp.status_code != 200:
                detail = _error_text(resp)
                logger.error("Instagram media container failed (HTTP %s): %s", resp.status_code, detail)
                raise InstagramError(f"Create container failed: {detail}")
            container_id = resp.json()["id"]

            # 2) wait until Instagram has processed the image
            status = "IN_PROGRESS"
            for _ in range(15):
                st = await client.get(
                    f"{base}/{container_id}",
                    params={"fields": "status_code"},
                )
                _check_auth(st)
                status = st.json().get("status_code", "IN_PROGRESS") if st.status_code == 200 else "IN_PROGRESS"
                if status in ("FINISHED", "ERROR", "EXPIRED"):
                    break
                await asyncio.sleep(2)
            if status != "FINISHED":
                raise InstagramError(f"Instagram could not process the image (status: {status}).")

            # 3) publish
            pub = await client.post(
                f"{base}/{ig_user_id}/media_publish",
                data={"creation_id": container_id},
            )
            _check_auth(pub)
            if pub.status_code != 200:
                detail = _error_text(pub)
                logger.error("Instagram media publish failed (HTTP %s): %s", pub.status_code, detail)
                raise InstagramError(f"Publish failed: {detail}")
            return pub.json()["id"]
    except httpx.HTTPError as exc:
        logger.error("Instagram request failed: %s", type(exc).__name__)
        raise InstagramError("Could not reach the Instagram Graph API.") from exc

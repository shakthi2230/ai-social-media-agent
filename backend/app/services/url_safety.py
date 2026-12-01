import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlsplit, urlunsplit


class UnsafeURLError(ValueError):
    pass


def normalize_url(value: str) -> str:
    parts = urlsplit(value)
    if parts.scheme.lower() not in {"http", "https"}:
        raise UnsafeURLError("Only HTTP and HTTPS website URLs are allowed.")
    if not parts.hostname or parts.username or parts.password:
        raise UnsafeURLError("URL must have a hostname and cannot contain credentials.")
    try:
        port = parts.port
    except ValueError as exc:
        raise UnsafeURLError("URL contains an invalid port.") from exc
    if port not in (None, 80, 443):
        raise UnsafeURLError("Only standard HTTP and HTTPS ports are allowed.")
    host = parts.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise UnsafeURLError("Local and internal hosts are not allowed.")
    netloc = host
    if ":" in host:
        netloc = f"[{host}]"
    if port:
        netloc += f":{port}"
    return urlunsplit((parts.scheme.lower(), netloc, parts.path or "/", parts.query, ""))


async def validate_public_host(url: str) -> str:
    normalized = normalize_url(url)
    hostname = urlsplit(normalized).hostname
    try:
        literal = ipaddress.ip_address(hostname)
        addresses = [literal]
    except ValueError:
        try:
            records = await asyncio.wait_for(
                asyncio.get_running_loop().getaddrinfo(hostname, None, type=socket.SOCK_STREAM), timeout=5
            )
        except (OSError, asyncio.TimeoutError) as exc:
            raise UnsafeURLError("Website hostname could not be safely resolved.") from exc
        addresses = [ipaddress.ip_address(record[4][0]) for record in records]
    if not addresses or any(not address.is_global for address in addresses):
        raise UnsafeURLError("Website must resolve only to public IP addresses.")
    return normalized


async def validate_result_url(base_url: str, result_url: str) -> str:
    candidate = await validate_public_host(urljoin(base_url, result_url))
    if urlsplit(candidate).hostname != urlsplit(base_url).hostname:
        raise UnsafeURLError("Crawling was redirected outside the website's domain.")
    return candidate

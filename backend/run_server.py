"""Start the FastAPI application with Windows' subprocess-capable asyncio loop."""

import asyncio
import json
import sys
from urllib.request import ProxyHandler, build_opener

import uvicorn

from app.main import app


HOST = "127.0.0.1"
PORT = 8000
BASE_URL = f"http://{HOST}:{PORT}"


def backend_is_running() -> bool:
    # Keep this loopback probe local even when an outbound proxy is configured.
    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open(f"{BASE_URL}{app.openapi_url}", timeout=1) as response:
            return json.load(response)["info"]["title"] == app.title
    except (OSError, ValueError, KeyError, TypeError):
        return False


def main() -> None:
    if backend_is_running():
        print(f"The backend is already running at {BASE_URL}/docs")
        return

    if sys.platform == "win32" and sys.version_info >= (3, 11):
        # Playwright launches its driver as a subprocess; keep a Proactor loop.
        server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=PORT))
        try:
            with asyncio.Runner(loop_factory=asyncio.ProactorEventLoop) as runner:
                runner.run(server.serve())
        except KeyboardInterrupt:
            pass
        if not server.started:
            raise SystemExit(3)
        return

    # A single worker uses the default Proactor loop on Windows with Python 3.10.
    uvicorn.run(app, host=HOST, port=PORT, loop="asyncio", reload=False)


if __name__ == "__main__":
    main()

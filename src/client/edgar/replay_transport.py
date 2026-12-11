"""Serves recorded EDGAR responses from `EDGAR_FIXTURES_DIR`; never opens a socket (research
R-108). A URL without a recorded file is a 404, exactly what the SEC answers for an unknown CIK."""

from pathlib import Path

import httpx

# URL path prefix -> fixture subdirectory. The file name is the last path segment.
ROUTES = {
    "/files/company_tickers_exchange.json": "tickers",
    "/api/xbrl/frames/dei/EntityPublicFloat/USD/": "frames",
    "/submissions/": "submissions",
    "/api/xbrl/companyfacts/": "companyfacts",
}


def fixture_path(fixtures_dir: Path, url: httpx.URL) -> Path | None:
    for prefix, subdirectory in ROUTES.items():
        if url.path.startswith(prefix):
            return fixtures_dir / subdirectory / url.path.rsplit("/", 1)[-1]
    return None


class ReplayTransport(httpx.AsyncBaseTransport):
    def __init__(self, fixtures_dir: Path) -> None:
        self._fixtures_dir = fixtures_dir

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        path = fixture_path(self._fixtures_dir, request.url)
        if path is None or not path.is_file():
            return httpx.Response(404, request=request)
        return httpx.Response(
            200,
            request=request,
            content=path.read_bytes(),
            headers={"Content-Type": "application/json"},
        )

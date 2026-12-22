"""Serves recorded EDGAR responses from `EDGAR_FIXTURES_DIR`; never opens a socket (research
R-108). A URL without a recorded file is a 404, exactly what the SEC answers for an unknown CIK."""

from pathlib import Path

import httpx

# URL path prefix -> fixture subdirectory. The file name is the last path segment.
ROUTES = {
    "/files/company_tickers_exchange.json": "tickers",
    "/api/xbrl/frames/dei/EntityPublicFloat/USD/": "frames",
    "/api/xbrl/frames/dei/EntityCommonStockSharesOutstanding/shares/": "shares-frames",
    "/submissions/": "submissions",
    "/api/xbrl/companyfacts/": "companyfacts",
}
# Filing archive files keep their <cik>/<accession>/<name> path: every filing has an index.json.
ARCHIVES_PREFIX = "/Archives/edgar/data/"
ARCHIVES_DIR = "instances"


def fixture_path(fixtures_dir: Path, url: httpx.URL) -> Path | None:
    if url.path.startswith(ARCHIVES_PREFIX):
        parts = url.path.removeprefix(ARCHIVES_PREFIX).split("/")
        if len(parts) != 3 or not all(parts) or ".." in parts:
            return None
        return fixtures_dir / ARCHIVES_DIR / parts[0] / parts[1] / parts[2]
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

"""Serves recorded EODHD responses from `EODHD_FIXTURES_DIR`; never opens a socket (003 R-222).

A request maps to a file by its path under `/api/` plus its sorted query without `api_token` and
`fmt`: `/api/eod-bulk-last-day/US?date=2020-08-31&type=splits` is
`eod-bulk-last-day/US__date=2020-08-31&type=splits.json`. `/api/eod/{symbol}` is served from the
symbol's whole recorded history (`eod/AAPL.US.json`), filtered to the request's `from`/`to`, so a
job asking for any range gets the rows the provider would have sent. A URL without a recorded file
is a 404, which is what EODHD answers for an unknown symbol. [fixture_name] is shared with the
recorder, so the two cannot drift apart.
"""

import json
from pathlib import Path

import httpx

from client.eodhd.redaction import TOKEN_PARAMETER

API_PREFIX = "/api/"
EOD_PREFIX = "eod/"
IGNORED_PARAMETERS = frozenset({TOKEN_PARAMETER, "fmt"})


def fixture_name(url: httpx.URL) -> str | None:
    """The fixture file (relative to the fixtures directory) that answers [url]; None when the
    URL is not an EODHD API path."""
    if not url.path.startswith(API_PREFIX):
        return None
    path = url.path.removeprefix(API_PREFIX)
    if path.startswith(EOD_PREFIX):
        return f"{path}.json"
    query = sorted(
        (key, value) for key, value in url.params.multi_items() if key not in IGNORED_PARAMETERS
    )
    if not query:
        return f"{path}.json"
    return f"{path}__{'&'.join(f'{key}={value}' for key, value in query)}.json"


def _in_range(row: object, start: str | None, end: str | None) -> bool:
    if not isinstance(row, dict):
        return True
    day = str(row.get("date", ""))
    return (start is None or day >= start) and (end is None or day <= end)


class ReplayTransport(httpx.AsyncBaseTransport):
    def __init__(self, fixtures_dir: Path) -> None:
        self._fixtures_dir = fixtures_dir

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        name = fixture_name(request.url)
        path = None if name is None else self._fixtures_dir / name
        if path is None or not path.is_file():
            return httpx.Response(404, request=request)
        content = path.read_bytes()
        if name is not None and name.startswith(EOD_PREFIX):
            rows = json.loads(content)
            start, end = request.url.params.get("from"), request.url.params.get("to")
            content = json.dumps([row for row in rows if _in_range(row, start, end)]).encode()
        return httpx.Response(
            200, request=request, content=content, headers={"Content-Type": "application/json"}
        )

"""Serves recorded Frankfurter responses from `FX_FIXTURES_DIR`; never opens a socket.

`/v1/{from}..{to}?base=EUR&symbols=...` is answered from the whole recorded series
(`timeseries.json`), cut to the request's dates and symbols, so a job asking for any range gets
what Frankfurter would have sent. Frankfurter answers a range with no ECB date in it with an empty
`rates` object; so does this. Any other path is a 404.
"""

import json
import re
from pathlib import Path

import httpx

SERIES_FILE = "timeseries.json"
RANGE_PATH = re.compile(r"^/v1/(?P<start>\d{4}-\d{2}-\d{2})\.\.(?P<end>\d{4}-\d{2}-\d{2})?$")


class ReplayTransport(httpx.AsyncBaseTransport):
    def __init__(self, fixtures_dir: Path) -> None:
        self._fixtures_dir = fixtures_dir

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        match = RANGE_PATH.match(request.url.path)
        path = self._fixtures_dir / SERIES_FILE
        if match is None or not path.is_file():
            return httpx.Response(404, request=request)
        start, end = match["start"], match["end"] or "9999-12-31"
        wanted = request.url.params.get("symbols")
        symbols = None if wanted is None else set(wanted.split(","))
        recorded = json.loads(path.read_bytes())
        rates = {
            day: {k: v for k, v in quotes.items() if symbols is None or k in symbols}
            for day, quotes in recorded["rates"].items()
            if start <= day <= end
        }
        body = {"amount": 1.0, "base": recorded["base"], "rates": rates}
        if rates:
            body |= {"start_date": min(rates), "end_date": max(rates)}
        return httpx.Response(
            200,
            request=request,
            content=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )

"""Print the class-conversion facts of one 10-K's XBRL instance (003 T081). Operator-run only.

Reads the filing live from SEC EDGAR (2 requests, `SEC_USER_AGENT` exported) and prints every
fact whose name mentions a conversion rate or "as-converted", with its class member and period,
so a person can copy the rates into `rules/market-rules.yaml` `class_conversions`. Writes
nothing.

    SEC_USER_AGENT="..." make class-conversions ARGS="1403161 0001403161-26-000134"
"""

import argparse
import asyncio
import io
import sys
from dataclasses import dataclass
from xml.etree.ElementTree import Element

from defusedxml.ElementTree import iterparse
from pydantic import ValidationError

from client.edgar.edgar_client import build_edgar_client
from config.edgar import EdgarSettings

XBRLI = "{http://www.xbrl.org/2003/instance}"
XBRLDI = "{http://xbrl.org/2006/xbrldi}"
KEYWORDS = ("conversionrate", "asconverted", "conversionratio")


@dataclass(frozen=True)
class Fact:
    name: str
    members: tuple[str, ...]
    period: str
    value: str


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _context(element: Element) -> tuple[tuple[str, ...], str]:
    members = tuple(
        f"{m.get('dimension', '')}={(m.text or '').strip()}"
        for m in element.iter(f"{XBRLDI}explicitMember")
    )
    instant = element.find(f".//{XBRLI}instant")
    if instant is not None:
        return members, (instant.text or "").strip()
    start = element.findtext(f".//{XBRLI}startDate") or ""
    end = element.findtext(f".//{XBRLI}endDate") or ""
    return members, f"{start}..{end}"


def conversion_facts(document: bytes) -> list[Fact]:
    contexts: dict[str, tuple[tuple[str, ...], str]] = {}
    raw: list[tuple[str, str, str]] = []
    for _, element in iterparse(io.BytesIO(document), events=("end",)):
        if element.tag == f"{XBRLI}context":
            contexts[element.get("id", "")] = _context(element)
        elif any(k in _local(element.tag).lower() for k in KEYWORDS):
            raw.append((element.tag, element.get("contextRef", ""), (element.text or "").strip()))
    facts = {
        Fact(_local(tag), *contexts.get(ref, ((), "?")), value) for tag, ref, value in raw if value
    }
    return sorted(facts, key=lambda f: (f.name, f.members, f.period))


async def main(cik: int, accession: str) -> int:
    try:
        settings = EdgarSettings(edgar_mode="live")
    except ValidationError as exc:
        # Names the variable and the rule, never the value (the user agent is a secret).
        for error in exc.errors(include_input=False, include_url=False):
            variable = "_".join(str(part) for part in error["loc"]).upper()
            print(f"error: {variable}: {error['msg']}", file=sys.stderr)
        return 2
    client = build_edgar_client(settings)
    try:
        index = await client.filing_index(cik, accession)
        name = index.instance_name() if index is not None else None
        document = await client.filing_document(cik, accession, name) if name else None
    finally:
        await client.aclose()
    if document is None:
        print(f"no XBRL instance for {accession}", file=sys.stderr)
        return 1
    print(f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{name}")
    for fact in conversion_facts(document):
        print(f"{fact.name}\t{fact.period}\t{fact.value}\t{' '.join(fact.members) or '-'}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cik", type=int)
    parser.add_argument("accession")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.cik, args.accession)))

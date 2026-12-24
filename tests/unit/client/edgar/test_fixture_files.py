"""Every recorded and synthetic EDGAR fixture parses with the client's payload models, so a fixture
that drifts from the SEC's shape fails here rather than inside a job test."""

from pathlib import Path

import pytest
from pydantic import BaseModel

from client.edgar.payloads import (
    CompanyFacts,
    FilingIndex,
    Frame,
    Submissions,
    TickersFile,
    loads,
)

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "edgar"
MODELS: dict[str, type[BaseModel]] = {
    "companyfacts": CompanyFacts,
    "submissions": Submissions,
    "frames": Frame,
    "shares-frames": Frame,
    "instances": FilingIndex,
    "tickers": TickersFile,
}


def fixture_files() -> list[Path]:
    return sorted(p for p in FIXTURES.rglob("*.json"))


def model_for(path: Path) -> type[BaseModel]:
    kind = next(part for part in path.relative_to(FIXTURES).parts if part in MODELS)
    return MODELS[kind]


def test_the_synthetic_cases_are_present() -> None:
    synthetic = [p for p in fixture_files() if "synthetic" in p.parts]

    assert len(synthetic) == 15
    assert (FIXTURES / "synthetic" / "README.md").is_file()


@pytest.mark.parametrize("path", fixture_files(), ids=lambda p: str(p.relative_to(FIXTURES)))
def test_each_fixture_parses(path: Path) -> None:
    model_for(path).model_validate(loads(path.read_bytes()))


def test_each_recorded_filing_index_names_its_instance() -> None:
    for path in sorted((FIXTURES / "instances").rglob("index.json")):
        name = FilingIndex.model_validate(loads(path.read_bytes())).instance_name()
        assert name is not None
        assert (path.parent / name).is_file()

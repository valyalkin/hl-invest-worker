"""`fundamentals-refresh` reads per-class share counts from the recorded 10-K instances (003 T071,
research R-211, analysis I1)."""

from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from model.domain.job_run import RunOutcome
from runner.dependencies import Dependencies
from tests.support.fundamentals import fundamentals_job, run_fundamentals
from tests.support.prices import CountingTransport, prices_job, run_prices
from tests.support.universe import FIXTURES, run_job, universe_job

ALPHABET, BERKSHIRE, VISA, APPLE = 1652044, 1067983, 1403161, 320193


async def rows(engine: AsyncEngine, sql: str, **params: object) -> list[dict[str, Any]]:
    async with engine.connect() as connection:
        result = await connection.execute(text(sql), params)
        return [dict(row._mapping) for row in result]


async def counts(engine: AsyncEngine, cik: int) -> dict[str, tuple[str | None, int]]:
    found = await rows(
        engine,
        "SELECT s.class_member, s.trading_symbol, s.shares FROM class_share_counts s"
        " JOIN companies c ON c.id = s.company_id WHERE c.cik = :cik"
        # The latest filing's classes: every 10-K since 2009 is read, one row per class each.
        " AND s.filed_on = (SELECT max(x.filed_on) FROM class_share_counts x"
        " WHERE x.company_id = s.company_id)",
        cik=cik,
    )
    return {r["class_member"]: (r["trading_symbol"], int(r["shares"])) for r in found}


async def load(dependencies: Dependencies) -> RunOutcome:
    universe = universe_job(dependencies, fixtures=FIXTURES, eodhd=CountingTransport())
    assert await run_job(dependencies, universe) is RunOutcome.SUCCEEDED
    return await run_fundamentals(dependencies, fundamentals_job(dependencies))


async def test_each_class_gets_its_count_and_the_company_is_marked_loaded(
    dependencies: Dependencies, engine: AsyncEngine, tmp_path: Path
) -> None:
    assert await load(dependencies) is RunOutcome.SUCCEEDED

    assert await counts(engine, ALPHABET) == {
        "us-gaap:CommonClassAMember": ("GOOGL", 5_822_000_000),
        "goog:CapitalClassCMember": ("GOOG", 5_438_000_000),
        # Unlisted: no ticker (its market cap comes from a class conversion).
        "us-gaap:CommonClassBMember": (None, 837_000_000),
    }
    # The cover page says BRK.A; stored in the listings' form so the closes match.
    assert await counts(engine, BERKSHIRE) == {
        "us-gaap:CommonClassAMember": ("BRK-A", 511_820),
        "us-gaap:CommonClassBMember": ("BRK-B", 1_389_605_139),
    }
    # No listed notes: they carry a symbol but no shares.
    assert not [m for m in await counts(engine, BERKSHIRE) if "Notes" in m]
    # Visa: one listing, and no total shares outstanding since 2019 (only a 2009 cover), so its
    # classes are read too.
    assert set(await counts(engine, VISA)) >= {
        "us-gaap:CommonClassAMember",
        "us-gaap:CommonClassCMember",
        "v:CommonClassB1Member",
        "v:CommonClassB2Member",
        "v:CommonClassB3Member",
    }
    # Pre-2019 10-Ks are read too: shares per class member, no trading symbol (T111 finding).
    history = await rows(
        engine,
        "SELECT s.filed_on, s.class_member, s.trading_symbol, s.shares FROM class_share_counts s"
        " JOIN companies c ON c.id = s.company_id WHERE c.cik = :cik AND s.filed_on < '2015-01-01'"
        " ORDER BY s.filed_on, s.class_member",
        cik=BERKSHIRE,
    )
    assert [
        (str(r["filed_on"]), r["class_member"], r["trading_symbol"], int(r["shares"]))
        for r in history
    ][:2] == [
        ("2012-02-27", "us-gaap:CommonClassAMember", None, 936_053),
        ("2012-02-27", "us-gaap:CommonClassBMember", None, 1_072_262_656),
    ]
    # A single-class company with total shares is not read at all.
    assert await counts(engine, APPLE) == {}

    loaded = await rows(
        engine,
        "SELECT cik, class_facts_loaded_at FROM companies WHERE cik IN (:a, :b, :v, :p)",
        a=ALPHABET,
        b=BERKSHIRE,
        v=VISA,
        p=APPLE,
    )
    by_cik = {r["cik"]: r["class_facts_loaded_at"] for r in loaded}
    assert all(by_cik[c] is not None for c in (ALPHABET, BERKSHIRE, VISA))
    assert by_cik[APPLE] is None


async def test_a_second_run_inserts_nothing(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    assert await load(dependencies) is RunOutcome.SUCCEEDED
    [before] = await rows(engine, "SELECT count(*) AS n FROM class_share_counts")
    assert before["n"] > 0

    again = await run_fundamentals(dependencies, fundamentals_job(dependencies))

    assert again is RunOutcome.SUCCEEDED
    [after] = await rows(engine, "SELECT count(*) AS n FROM class_share_counts")
    assert after["n"] == before["n"]


async def test_visa_gets_ten_years_of_class_a_diluted_shares(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    assert await load(dependencies) is RunOutcome.SUCCEEDED

    years = await rows(
        engine,
        "SELECT DISTINCT f.fiscal_year FROM financial_facts f JOIN companies c"
        " ON c.id = f.company_id WHERE c.cik = :cik AND f.fact_key = 'diluted_shares'"
        " AND f.share_class_basis = 'Class A equivalents' AND NOT f.is_fallback",
        cik=VISA,
    )
    assert len(years) >= 10  # SC-004
    # Berkshire's FY2010-2013 come from the instances; its share facts are on a class A basis.
    berkshire = await rows(
        engine,
        "SELECT f.fiscal_year FROM financial_facts f JOIN companies c ON c.id = f.company_id"
        " WHERE c.cik = :cik AND f.fact_key = 'diluted_shares' AND f.share_class_basis IS NOT NULL",
        cik=BERKSHIRE,
    )
    assert {r["fiscal_year"] for r in berkshire} == {2010, 2011, 2012, 2013}
    [basis] = await rows(
        engine, "SELECT share_class_basis FROM companies WHERE cik = :cik", cik=BERKSHIRE
    )
    assert basis["share_class_basis"] == "us-gaap:CommonClassAMember"

    [before] = await rows(engine, "SELECT count(*) AS n FROM financial_facts")
    assert await run_fundamentals(dependencies, fundamentals_job(dependencies)) is (
        RunOutcome.SUCCEEDED
    )
    [after] = await rows(engine, "SELECT count(*) AS n FROM financial_facts")
    assert after["n"] == before["n"]


async def test_past_market_caps_use_the_class_counts_known_on_each_day(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    # T111 finding: before, a multi-class company's days before its latest 10-K were priced from a
    # company-wide total (Berkshire's is in class A equivalents: US$0.1-0.5B), and Visa's 2009
    # total switched its class counts off for every day.
    assert await load(dependencies) is RunOutcome.SUCCEEDED
    assert await run_prices(dependencies, prices_job(dependencies)) is RunOutcome.SUCCEEDED

    found = await rows(
        engine,
        "SELECT c.cik, m.market_cap, m.market_cap_partial, m.missing_classes, m.shares_as_of"
        " FROM company_market_measures m JOIN companies c ON c.id = m.company_id"
        " WHERE m.trade_date = '2015-06-30' AND c.cik IN (:b, :v)",
        b=BERKSHIRE,
        v=VISA,
    )
    by_cik = {r["cik"]: r for r in found}
    berkshire, visa = by_cik[BERKSHIRE], by_cik[VISA]
    # Each class at its own close, from the 10-K filed 2014-02 (counts as of 2014-02-18).
    assert 300e9 < float(berkshire["market_cap"]) < 400e9
    assert not berkshire["market_cap_partial"]
    assert str(berkshire["shares_as_of"]) == "2014-02-18"
    # Visa before 2019: class A from the FY2014 cover; B and C have no conversion rate yet.
    assert visa["market_cap_partial"]
    assert set(visa["missing_classes"]) == {
        "us-gaap:CommonClassBMember",
        "us-gaap:CommonClassCMember",
    }
    assert str(visa["shares_as_of"]) == "2014-11-14"
    # No day before a company's first class count has a market cap (never a total as one class).
    early = await rows(
        engine,
        "SELECT count(*) AS n FROM company_market_measures m"
        " JOIN companies c ON c.id = m.company_id WHERE c.cik IN (:a, :b, :v)"
        " AND m.market_cap IS NOT NULL AND m.trade_date <"
        " (SELECT min(s.filed_on) FROM class_share_counts s WHERE s.company_id = m.company_id)",
        a=ALPHABET,
        b=BERKSHIRE,
        v=VISA,
    )
    assert early[0]["n"] == 0

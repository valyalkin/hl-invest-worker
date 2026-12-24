"""The worker's fact-rules.yaml and the backend's fact_definitions agree (SC-010, research R-113,
R-114): same keys, same unit kinds, and scorecards that mirror `not_applicable`."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from config.edgar import PROJECT_ROOT
from model.rules.fact_rules import load_fact_rules
from model.rules.universe_rules import Scorecard

ALL_SCORECARDS = {card.value for card in Scorecard}


async def definitions(engine: AsyncEngine) -> dict[str, tuple[set[str], str]]:
    async with engine.connect() as connection:
        rows = await connection.execute(
            # 003's MARKET entries describe daily market measures, not facts: no fact rule maps
            # them.
            text(
                "SELECT key, scorecards, unit_kind FROM fact_definitions "
                "WHERE statement_group <> 'MARKET'"
            )
        )
        return {row.key: (set(row.scorecards), row.unit_kind) for row in rows}


async def test_every_rule_key_has_a_definition_and_every_definition_a_rule(
    engine: AsyncEngine,
) -> None:
    rules = load_fact_rules(PROJECT_ROOT / "rules")
    defined = await definitions(engine)

    referenced = {
        *rules.facts,
        *(k for keys in rules.core_facts.values() for k in keys),
        *(k for keys in rules.not_applicable.values() for k in keys),
        *rules.optional_facts,
    }
    assert sorted(referenced - set(defined)) == [], "rule keys without a fact_definitions row"
    assert sorted(set(defined) - set(rules.facts)) == [], "fact_definitions keys without a rule"


async def test_unit_kinds_match(engine: AsyncEngine) -> None:
    rules = load_fact_rules(PROJECT_ROOT / "rules")
    defined = await definitions(engine)

    mismatched = {
        key: (rule.unit.value, defined[key][1])
        for key, rule in rules.facts.items()
        if key in defined and rule.unit.value != defined[key][1]
    }
    assert mismatched == {}, "fact key: (rule unit, definition unit_kind)"


async def test_scorecards_mirror_not_applicable(engine: AsyncEngine) -> None:
    rules = load_fact_rules(PROJECT_ROOT / "rules")
    defined = await definitions(engine)

    mismatched = {}
    for key in rules.facts:
        expected = ALL_SCORECARDS - {
            card.value for card, keys in rules.not_applicable.items() if key in keys
        }
        actual = defined[key][0]
        if expected != actual:
            mismatched[key] = (sorted(expected), sorted(actual))
    assert mismatched == {}, "fact key: (from fact-rules.yaml, from fact_definitions)"


async def test_the_repeatable_migration_and_the_data_jobs_were_applied(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        scripts = (
            await connection.execute(text("SELECT script FROM flyway_schema_history WHERE success"))
        ).scalars()
        jobs = (await connection.execute(text("SELECT name FROM jobs ORDER BY name"))).scalars()
        assert "R__fact_definitions.sql" in set(scripts)
        assert list(jobs) == [
            "fundamentals-refresh",
            "fx-daily",
            "heartbeat",
            "prices-daily",
            "universe-refresh",
        ]

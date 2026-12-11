"""`python -m main run universe-refresh` is wired: replay mode, rules from RULES_DIR, and a bad
rule file stops the run before it starts (exit 2, worker-cli.md)."""

from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from config.edgar import EdgarSettings
from config.settings import Settings
from runner import cli


async def test_the_cli_runs_universe_refresh_on_the_fixtures(
    settings: Settings, engine: AsyncEngine
) -> None:
    assert await cli.main(["run", "universe-refresh"], load_settings=lambda: settings) == 0

    async with engine.connect() as connection:
        version = await connection.scalar(text("SELECT rule_set_version FROM job_runs"))
        companies = await connection.scalar(text("SELECT count(*) FROM companies"))
    assert version == "universe-rules@1.0.1"
    assert companies


async def test_a_bad_rule_file_exits_2_without_a_run(
    settings: Settings, engine: AsyncEngine, tmp_path: Path
) -> None:
    (tmp_path / "universe-rules.yaml").write_text("version: not-a-version\n")
    broken = settings.model_copy(
        update={"edgar": EdgarSettings(edgar_mode="replay", rules_dir=tmp_path)}
    )

    assert await cli.main(["run", "universe-refresh"], load_settings=lambda: broken) == 2

    async with engine.connect() as connection:
        assert await connection.scalar(text("SELECT count(*) FROM job_runs")) == 0

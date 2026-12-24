"""Bad configuration fails at startup naming every bad variable, never echoing a value."""

import pytest

from config.settings import ConfigurationError, Settings

REQUIRED = {
    "DATABASE_HOST": "db.internal",
    "DATABASE_NAME": "hl_invest",
    "DATABASE_USERNAME": "worker",
    "DATABASE_PASSWORD": "s3cret-value",
}


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for variable in [
        *REQUIRED,
        "DATABASE_PORT",
        "WORKER_VERSION",
        "HEARTBEAT_DELAY_SECONDS",
        "LOG_LEVEL",
        "EDGAR_MODE",
        "EDGAR_FIXTURES_DIR",
        "SEC_USER_AGENT",
        "EDGAR_MAX_RPS",
        "EDGAR_MAX_IN_FLIGHT",
        "RULES_DIR",
        "EODHD_MODE",
        "EODHD_API_TOKEN",
        "EODHD_DAILY_CALL_BUDGET",
        "FX_MODE",
    ]:
        monkeypatch.delenv(variable, raising=False)
    for variable, value in REQUIRED.items():
        monkeypatch.setenv(variable, value)
    return monkeypatch


def test_a_valid_environment_loads_with_defaults(env: pytest.MonkeyPatch) -> None:
    settings = Settings.load()

    assert settings.database.host == "db.internal"
    assert settings.database.port == 5432
    assert settings.database.name == "hl_invest"
    assert settings.database.password.get_secret_value() == "s3cret-value"
    assert settings.app.worker_version == "dev"
    assert settings.app.heartbeat_delay_seconds == 0
    assert settings.logging.level == "INFO"
    assert settings.edgar.edgar_mode == "replay"
    assert settings.edgar.edgar_fixtures_dir.parts[-3:] == ("tests", "fixtures", "edgar")
    assert settings.edgar.sec_user_agent is None
    assert settings.edgar.edgar_max_rps == 8
    assert settings.edgar.edgar_max_in_flight == 4
    assert settings.edgar.rules_dir.name == "rules"


def test_optional_variables_are_read(env: pytest.MonkeyPatch) -> None:
    env.setenv("DATABASE_PORT", "6543")
    env.setenv("WORKER_VERSION", "12-a1b2c3d")
    env.setenv("HEARTBEAT_DELAY_SECONDS", "60")
    env.setenv("LOG_LEVEL", "DEBUG")

    settings = Settings.load()

    assert settings.database.port == 6543
    assert settings.app.worker_version == "12-a1b2c3d"
    assert settings.app.heartbeat_delay_seconds == 60
    assert settings.logging.level == "DEBUG"


@pytest.mark.parametrize("variable", list(REQUIRED))
def test_each_missing_required_variable_is_named(env: pytest.MonkeyPatch, variable: str) -> None:
    env.delenv(variable)

    with pytest.raises(ConfigurationError, match=variable):
        Settings.load()


def test_every_problem_is_reported_at_once(env: pytest.MonkeyPatch) -> None:
    env.delenv("DATABASE_HOST")
    env.setenv("LOG_LEVEL", "LOUD")

    with pytest.raises(ConfigurationError) as raised:
        Settings.load()

    assert "DATABASE_HOST" in str(raised.value)
    assert "LOG_LEVEL" in str(raised.value)


def test_a_delay_above_300_seconds_is_refused(env: pytest.MonkeyPatch) -> None:
    env.setenv("HEARTBEAT_DELAY_SECONDS", "301")

    with pytest.raises(ConfigurationError, match="HEARTBEAT_DELAY_SECONDS"):
        Settings.load()


def test_the_password_never_appears_in_str_repr_or_errors(env: pytest.MonkeyPatch) -> None:
    settings = Settings.load()
    env.setenv("DATABASE_PORT", "not-a-port")

    with pytest.raises(ConfigurationError) as raised:
        Settings.load()

    for text in (str(settings), repr(settings), str(settings.database), str(raised.value)):
        assert "s3cret-value" not in text


# ------------------------------------------------------------------------------- EDGAR (002)

AGENT = "HL Invest ops-contact@example.org"


def test_edgar_variables_are_read(env: pytest.MonkeyPatch) -> None:
    env.setenv("EDGAR_MODE", "live")
    env.setenv("SEC_USER_AGENT", AGENT)
    env.setenv("EDGAR_MAX_RPS", "10")
    env.setenv("EDGAR_MAX_IN_FLIGHT", "2")
    env.setenv("EDGAR_FIXTURES_DIR", "/tmp/fixtures")  # noqa: S108 - only parsed, never opened
    env.setenv("RULES_DIR", "/app/rules")

    edgar = Settings.load().edgar

    assert edgar.edgar_mode == "live"
    assert edgar.sec_user_agent is not None
    assert edgar.sec_user_agent.get_secret_value() == AGENT
    assert edgar.edgar_max_rps == 10
    assert edgar.edgar_max_in_flight == 2
    assert str(edgar.edgar_fixtures_dir) == "/tmp/fixtures"  # noqa: S108
    assert str(edgar.rules_dir) == "/app/rules"


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("EDGAR_MAX_RPS", "12"),
        ("EDGAR_MAX_RPS", "0"),
        ("EDGAR_MAX_IN_FLIGHT", "0"),
        ("EDGAR_MODE", "record"),
    ],
)
def test_bad_edgar_values_are_named(env: pytest.MonkeyPatch, variable: str, value: str) -> None:
    env.setenv(variable, value)

    with pytest.raises(ConfigurationError, match=variable):
        Settings.load()


def test_live_mode_needs_a_user_agent(env: pytest.MonkeyPatch) -> None:
    env.setenv("EDGAR_MODE", "live")

    with pytest.raises(
        ConfigurationError, match=r"SEC_USER_AGENT: .*required when EDGAR_MODE is live"
    ):
        Settings.load()


def test_a_user_agent_without_an_email_is_refused_without_echoing_it(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("EDGAR_MODE", "live")
    env.setenv("SEC_USER_AGENT", "HL Invest no-contact")

    with pytest.raises(ConfigurationError, match="SEC_USER_AGENT") as raised:
        Settings.load()

    assert "no-contact" not in str(raised.value)


def test_replay_mode_needs_no_user_agent(env: pytest.MonkeyPatch) -> None:
    env.setenv("EDGAR_MODE", "replay")

    assert Settings.load().edgar.sec_user_agent is None


def test_the_user_agent_never_appears_in_str_or_repr(env: pytest.MonkeyPatch) -> None:
    env.setenv("EDGAR_MODE", "live")
    env.setenv("SEC_USER_AGENT", AGENT)

    settings = Settings.load()

    for text in (str(settings), repr(settings), str(settings.edgar)):
        assert "ops-contact" not in text

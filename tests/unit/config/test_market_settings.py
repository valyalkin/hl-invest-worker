"""EODHD and FX settings (003 worker-cli.md "Environment (added)"): defaults, bounds, and the token
never appearing in str, repr or errors (R-222)."""

import pytest

from config.settings import ConfigurationError, Settings

REQUIRED = {
    "DATABASE_HOST": "db.internal",
    "DATABASE_NAME": "hl_invest",
    "DATABASE_USERNAME": "worker",
    "DATABASE_PASSWORD": "s3cret-value",
}
MARKET_VARIABLES = [
    "EODHD_MODE",
    "EODHD_FIXTURES_DIR",
    "EODHD_API_TOKEN",
    "EODHD_DAILY_CALL_BUDGET",
    "EODHD_CALL_RESERVE",
    "EODHD_MAX_RPS",
    "FX_MODE",
    "FX_FIXTURES_DIR",
]
TOKEN = "tok-test-not-a-real-key"


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for variable in MARKET_VARIABLES:
        monkeypatch.delenv(variable, raising=False)
    for variable, value in REQUIRED.items():
        monkeypatch.setenv(variable, value)
    return monkeypatch


def test_defaults_replay_with_no_token(env: pytest.MonkeyPatch) -> None:
    settings = Settings.load()

    assert settings.eodhd.eodhd_mode == "replay"
    assert settings.eodhd.eodhd_fixtures_dir.parts[-3:] == ("tests", "fixtures", "eodhd")
    assert settings.eodhd.eodhd_api_token is None
    assert settings.eodhd.eodhd_daily_call_budget == 9000
    assert settings.eodhd.eodhd_call_reserve == 300
    assert settings.eodhd.eodhd_max_rps == 10
    assert settings.fx.fx_mode == "replay"
    assert settings.fx.fx_fixtures_dir.parts[-3:] == ("tests", "fixtures", "frankfurter")


def test_market_variables_are_read(env: pytest.MonkeyPatch) -> None:
    env.setenv("EODHD_MODE", "live")
    env.setenv("EODHD_API_TOKEN", TOKEN)
    env.setenv("EODHD_DAILY_CALL_BUDGET", "10000")
    env.setenv("EODHD_CALL_RESERVE", "0")
    env.setenv("EODHD_MAX_RPS", "5")
    env.setenv("FX_MODE", "live")

    settings = Settings.load()

    assert settings.eodhd.eodhd_mode == "live"
    assert settings.eodhd.eodhd_api_token is not None
    assert settings.eodhd.eodhd_api_token.get_secret_value() == TOKEN
    assert settings.eodhd.eodhd_daily_call_budget == 10000
    assert settings.eodhd.eodhd_call_reserve == 0
    assert settings.eodhd.eodhd_max_rps == 5
    assert settings.fx.fx_mode == "live"


def test_live_mode_without_a_token_is_valid(env: pytest.MonkeyPatch) -> None:
    """FR-026: the price jobs degrade (NO_PROVIDER_KEY) instead of failing at startup."""
    env.setenv("EODHD_MODE", "live")

    assert Settings.load().eodhd.eodhd_api_token is None


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("EODHD_DAILY_CALL_BUDGET", "10001"),
        ("EODHD_DAILY_CALL_BUDGET", "0"),
        ("EODHD_CALL_RESERVE", "-1"),
        ("EODHD_MAX_RPS", "0"),
        ("EODHD_MAX_RPS", "21"),
        ("EODHD_MODE", "record"),
        ("FX_MODE", "record"),
    ],
)
def test_bad_market_values_are_named(env: pytest.MonkeyPatch, variable: str, value: str) -> None:
    env.setenv(variable, value)

    with pytest.raises(ConfigurationError, match=variable):
        Settings.load()


def test_the_token_never_appears_in_str_repr_or_errors(env: pytest.MonkeyPatch) -> None:
    env.setenv("EODHD_API_TOKEN", TOKEN)
    settings = Settings.load()
    env.setenv("EODHD_DAILY_CALL_BUDGET", "99999")

    with pytest.raises(ConfigurationError) as raised:
        Settings.load()

    for text in (str(settings), repr(settings), str(settings.eodhd), repr(settings.eodhd)):
        assert TOKEN not in text
    assert TOKEN not in str(raised.value)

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

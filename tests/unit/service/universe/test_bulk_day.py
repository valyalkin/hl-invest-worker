"""A Sunday universe run reads Friday's closes, not Saturday's empty file (003 T117)."""

from datetime import date

from service.universe.universe_job import previous_weekday


def test_the_weekday_before_skips_the_weekend() -> None:
    assert previous_weekday(date(2026, 12, 27)) == date(2026, 12, 25)  # Sunday -> Friday
    assert previous_weekday(date(2026, 12, 28)) == date(2026, 12, 25)  # Monday -> Friday
    assert previous_weekday(date(2026, 12, 22)) == date(2026, 12, 21)  # Tuesday -> Monday

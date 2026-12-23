"""Where an fx-daily run starts (T097, R-215)."""

from datetime import date

from service.fx.fx_job import first_missing_date

START = date(2007, 1, 1)


def test_a_first_run_starts_at_history_start() -> None:
    assert first_missing_date({}, frozenset({"USD", "CAD"}), START) == START


def test_a_later_run_starts_the_day_after_the_oldest_last_date() -> None:
    latest = {"USD": date(2026, 12, 18), "CAD": date(2026, 12, 17)}
    assert first_missing_date(latest, frozenset({"USD", "CAD"}), START) == date(2026, 12, 18)


def test_a_newly_added_quote_reloads_from_history_start() -> None:
    latest = {"USD": date(2026, 12, 18)}
    assert first_missing_date(latest, frozenset({"USD", "CAD"}), START) == START

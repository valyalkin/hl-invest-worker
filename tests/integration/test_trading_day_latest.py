"""The universe run's bulk day is the last stored trading day before it (003 T117)."""

from datetime import UTC, date, datetime

from runner.dependencies import Dependencies


async def test_the_last_trading_day_before_a_sunday_is_the_thursday_before_christmas(
    dependencies: Dependencies,
) -> None:
    async with dependencies.database.unit_of_work() as uow:
        assert await uow.trading_days.latest_before(date(2026, 12, 27)) is None
        await uow.trading_days.add(
            [date(2026, 12, 22), date(2026, 12, 23), date(2026, 12, 24)], datetime.now(UTC)
        )
        await uow.commit()
        assert await uow.trading_days.latest_before(date(2026, 12, 27)) == date(2026, 12, 24)
        assert await uow.trading_days.latest_before(date(2026, 12, 24)) == date(2026, 12, 23)

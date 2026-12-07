"""Fase 5: _sum_period prefers long-term statistics, then falls back to history."""

from __future__ import annotations

import datetime as dt
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.core import HomeAssistant

from custom_components.epe_tarifa import EpeCoordinator

ENTITY = "sensor.epe_consumo_diario_total"
WINDOW_START = dt.datetime(2026, 6, 22, tzinfo=dt.UTC)


def _executor() -> MagicMock:
    """Recorder instance stand-in: async_add_executor_job just runs the function."""
    inst = MagicMock()
    inst.async_add_executor_job = AsyncMock(side_effect=lambda fn, *args: fn(*args))
    return inst


def _history_rows(start: dt.datetime, days: int, daily: float) -> list[dict]:
    """One state per local day, the shape get_significant_states returns."""
    return [{"state": str(daily), "last_updated": (start + dt.timedelta(days=i)).isoformat()} for i in range(days)]


async def test_sum_period_prefers_statistics_over_history(hass: HomeAssistant) -> None:
    """Statistics win even when history has data (the October inverted-window bug)."""
    coord = EpeCoordinator(hass, options={})
    end = WINDOW_START + dt.timedelta(days=61)
    stats = {ENTITY: [{"sum": 100.0}, {"sum": 700.0}]}
    with (
        patch(
            "homeassistant.components.recorder.statistics.statistics_during_period",
            return_value=stats,
        ),
        patch("homeassistant.components.recorder.get_instance", return_value=_executor()),
        patch(
            "homeassistant.components.recorder.history.get_significant_states",
            return_value={ENTITY: _history_rows(WINDOW_START, 61, 10.0)},
        ) as hist,
    ):
        total = await coord._sum_period(ENTITY, WINDOW_START, end)
    # max(sum) - min(sum) from statistics; history would have returned 61 * 10 = 610.
    assert total == 600.0
    hist.assert_not_called()


async def test_sum_period_falls_back_to_history_for_the_full_range(hass: HomeAssistant) -> None:
    """Without statistics, history must cover the whole 60-66 day window."""
    coord = EpeCoordinator(hass, options={})
    start = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
    end = start + dt.timedelta(days=66)
    with (
        patch(
            "homeassistant.components.recorder.statistics.statistics_during_period",
            return_value={ENTITY: []},
        ),
        patch("homeassistant.components.recorder.get_instance", return_value=_executor()),
        patch(
            "homeassistant.components.recorder.history.get_significant_states",
            return_value={ENTITY: _history_rows(start, 66, 10.0)},
        ) as hist,
    ):
        total = await coord._sum_period(ENTITY, start, end)
    # Every one of the 66 days, not a truncated tail of the retained window.
    assert total == 660.0
    hist.assert_called_once()

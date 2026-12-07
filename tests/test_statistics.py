"""Fase 7: estadísticas externas por bimestre facturado.

Usa el recorder REAL (``async_setup_component`` + helpers de
``pytest_homeassistant``) y las mismas herramientas de lectura que los tests
de ``sum`` de core: ``statistics_during_period`` + ``async_wait_recording_done``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

# El fixture real de recorder sólo existe con pytest-homeassistant completo;
# sin él (p. ej. entorno local sin HA) el archivo se salta entero.
pytest.importorskip("pytest_homeassistant.components.recorder.common")

from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import get_metadata, statistics_during_period
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import async_wait_recorder, async_wait_recording_done

from custom_components.epe_tarifa import EpeCoordinator
from custom_components.epe_tarifa.const import DOMAIN, VERSION_STORAGE
from custom_components.epe_tarifa.statistics import (
    CONSUMO_STATISTIC_ID,
    COSTO_STATISTIC_ID,
    publish_bimester_statistics,
)

BILLS = [
    {"end": "2026-04-21", "fecha": "2026-04-22", "kwh_meter": 300.0, "total_ars": 120000.0},
    {"end": "2026-06-21", "fecha": "2026-06-22", "kwh_meter": 320.5, "total_ars": 131000.0},
    {"end": "2026-08-21", "fecha": "2026-08-22", "kwh_meter": 359.0, "total_ars": 151494.88},
]
WINDOW_START = datetime(2026, 1, 1, tzinfo=UTC)
WINDOW_END = datetime(2027, 1, 1, tzinfo=UTC)
CLOSES = [
    datetime(2026, 4, 21, 12, 0, tzinfo=UTC),
    datetime(2026, 6, 21, 12, 0, tzinfo=UTC),
    datetime(2026, 8, 21, 12, 0, tzinfo=UTC),
]


async def _read_rows(hass: HomeAssistant, statistic_ids: set[str]) -> dict:
    """Lectura de las series en el executor (mismo patrón que los tests core de sum)."""
    return await hass.async_add_executor_job(
        statistics_during_period, hass, WINDOW_START, WINDOW_END, statistic_ids, "hour", None, {"state", "sum"}
    )


async def _get_meta(hass: HomeAssistant, statistic_ids: set[str]) -> dict:
    return await hass.async_add_executor_job(lambda: get_metadata(hass, statistic_ids=statistic_ids))


async def _start_recorder(hass: HomeAssistant) -> None:
    # recorder.async_setup lee config[DOMAIN]: la key debe existir (vacío = defaults).
    assert await async_setup_component(hass, "recorder", {"recorder": {}})
    assert await async_wait_recorder(hass)


async def _setup_entry(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data={}, title="EPE Tarifa")
    entry.add_to_hass(hass)
    with patch.object(EpeCoordinator, "async_refresh_dolar", AsyncMock(return_value=True)):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


async def test_publish_bimester_statistics(hass: HomeAssistant) -> None:
    """Sin recorder es no-op; con recorder, statistics_during_period devuelve ambas series."""
    # Guard: recorder aún no configurado → el publish no lanza ni escribe.
    publish_bimester_statistics(hass, BILLS)

    await _start_recorder(hass)

    publish_bimester_statistics(hass, BILLS)
    await async_wait_recording_done(hass)

    rows = await _read_rows(hass, {CONSUMO_STATISTIC_ID, COSTO_STATISTIC_ID})
    consumo = rows[CONSUMO_STATISTIC_ID]
    costo = rows[COSTO_STATISTIC_ID]

    # Un punto por factura, en el cierre a mediodía UTC.
    assert [r["start"] for r in consumo] == CLOSES
    assert [r["state"] for r in consumo] == [300.0, 320.5, 359.0]
    assert consumo[-1]["sum"] == pytest.approx(979.5)  # 300 + 320.5 + 359
    assert [r["start"] for r in costo] == CLOSES
    assert [r["state"] for r in costo] == [120000.0, 131000.0, 151494.88]
    assert costo[-1]["sum"] == pytest.approx(402494.88)

    # Reimportar el histórico completo es idempotente (upsert por start).
    publish_bimester_statistics(hass, BILLS)
    await async_wait_recording_done(hass)
    rows2 = await _read_rows(hass, {CONSUMO_STATISTIC_ID, COSTO_STATISTIC_ID})
    assert len(rows2[CONSUMO_STATISTIC_ID]) == 3
    assert len(rows2[COSTO_STATISTIC_ID]) == 3

    meta = await _get_meta(hass, {CONSUMO_STATISTIC_ID, COSTO_STATISTIC_ID})
    consumo_meta = meta[CONSUMO_STATISTIC_ID][1]
    costo_meta = meta[COSTO_STATISTIC_ID][1]
    assert consumo_meta["source"] == "epe_tarifa"
    assert consumo_meta["statistic_id"] == CONSUMO_STATISTIC_ID
    assert consumo_meta["unit_of_measurement"] == "kWh"
    assert consumo_meta["unit_class"] == "energy"
    assert consumo_meta["has_sum"] is True
    assert consumo_meta["mean_type"] == StatisticMeanType.NONE
    assert costo_meta["source"] == "epe_tarifa"
    assert costo_meta["statistic_id"] == COSTO_STATISTIC_ID
    assert costo_meta["unit_of_measurement"] == "ARS"
    assert costo_meta["unit_class"] is None
    assert costo_meta["has_sum"] is True
    assert costo_meta["mean_type"] == StatisticMeanType.NONE


async def test_setup_entry_publishes_stored_bills(hass: HomeAssistant) -> None:
    """El arranque de la entrada publica el histórico guardado en los stores."""
    await _start_recorder(hass)
    store = Store(hass, VERSION_STORAGE, "epe_tarifa.bills")
    await store.async_save({"list": BILLS})

    await _setup_entry(hass)
    await async_wait_recording_done(hass)

    rows = await _read_rows(hass, {CONSUMO_STATISTIC_ID, COSTO_STATISTIC_ID})
    assert [r["start"] for r in rows[CONSUMO_STATISTIC_ID]] == CLOSES
    assert rows[CONSUMO_STATISTIC_ID][-1]["sum"] == pytest.approx(979.5)
    assert rows[COSTO_STATISTIC_ID][-1]["sum"] == pytest.approx(402494.88)


async def test_register_bill_publishes_statistics(hass: HomeAssistant) -> None:
    """register_bill publica un punto en ambas series (hook del coordinator)."""
    await _start_recorder(hass)
    await _setup_entry(hass)

    await hass.services.async_call(
        DOMAIN,
        "register_bill",
        {"start": "2026-06-22", "end": "2026-08-21", "kwh_meter": 359.0, "total_ars": 151494.88},
        blocking=True,
    )
    await async_wait_recording_done(hass)

    rows = await _read_rows(hass, {CONSUMO_STATISTIC_ID, COSTO_STATISTIC_ID})
    consumo = rows[CONSUMO_STATISTIC_ID]
    costo = rows[COSTO_STATISTIC_ID]
    assert len(consumo) == 1
    assert consumo[0]["start"] == CLOSES[2]
    assert consumo[0]["state"] == 359.0
    assert consumo[0]["sum"] == pytest.approx(359.0)
    assert len(costo) == 1
    assert costo[0]["state"] == 151494.88
    assert costo[0]["sum"] == pytest.approx(151494.88)

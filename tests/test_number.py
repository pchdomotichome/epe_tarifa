"""Fase 5: the number entity reads period.trifasica_dia and calls set_period."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceRegistry
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.epe_tarifa import EpeCoordinator
from custom_components.epe_tarifa.const import DOMAIN


async def test_number_reads_period_and_calls_set_period(hass: HomeAssistant) -> None:
    """native_value mirrors period.trifasica_dia; setting it invokes the service."""
    entry = MockConfigEntry(domain=DOMAIN, data={}, title="EPE Tarifa")
    entry.add_to_hass(hass)

    with patch.object(EpeCoordinator, "async_refresh_dolar", AsyncMock(return_value=True)):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    coordinator = hass.data[DOMAIN]
    entity_id = er.async_get(hass).async_get_entity_id("number", DOMAIN, f"{DOMAIN}_trifasica_dia")
    assert entity_id is not None
    entity = hass.data[Platform.NUMBER].get_entity(entity_id)
    assert entity is not None

    coordinator.period._data["trifasica_dia"] = 2.5
    assert entity.native_value == 2.5
    assert entity.native_unit_of_measurement == "kWh"

    # ServiceRegistry uses __slots__, so the class (not the instance) must be patched.
    with patch.object(ServiceRegistry, "async_call", new_callable=AsyncMock) as svc:
        await entity.async_set_native_value(1.25)
    svc.assert_awaited_once_with(DOMAIN, "set_period", {"trifasica_dia": 1.25}, blocking=True)

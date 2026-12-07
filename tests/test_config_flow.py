"""Fase 5: config flow creates one entry, aborts duplicates, OptionsFlow saves sensors."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.epe_tarifa import EpeCoordinator
from custom_components.epe_tarifa.const import DOMAIN


async def test_user_flow_creates_entry_and_aborts_on_duplicate(hass: HomeAssistant) -> None:
    """One user flow → CREATE_ENTRY; a second entry aborts already_configured."""
    with patch.object(EpeCoordinator, "async_refresh_dolar", AsyncMock(return_value=True)):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        assert result["type"] is FlowResultType.FORM

        created = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        assert created["type"] is FlowResultType.CREATE_ENTRY
        assert created["title"] == "EPE Tarifa"
        await hass.async_block_till_done()

        dup = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert dup["type"] is FlowResultType.ABORT
    assert dup["reason"] == "already_configured"


async def test_options_flow_saves_source_sensors(hass: HomeAssistant) -> None:
    """OptionsFlow persists sensor_epe/sensor_home and the listener reloads the entry."""
    with patch.object(EpeCoordinator, "async_refresh_dolar", AsyncMock(return_value=True)):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        created = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        entry = hass.config_entries.async_entries(DOMAIN)[0]
        await hass.async_block_till_done()

        options = await hass.config_entries.options.async_init(entry.entry_id)
        assert options["type"] is FlowResultType.FORM
        saved = await hass.config_entries.options.async_configure(
            options["flow_id"],
            {"sensor_epe": "sensor.custom_epe", "sensor_home": "sensor.custom_home"},
        )
        await hass.async_block_till_done()

    assert saved["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["sensor_epe"] == "sensor.custom_epe"
    assert entry.options["sensor_home"] == "sensor.custom_home"
    # The Fase 3 update listener reloaded the entry: hass.data holds the new coordinator.
    assert created["type"] is FlowResultType.CREATE_ENTRY
    coordinator = hass.data[DOMAIN]
    assert coordinator.sensor_epe == "sensor.custom_epe"
    assert coordinator.sensor_home == "sensor.custom_home"

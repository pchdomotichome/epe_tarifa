"""Fase 3/5: source sensors are configurable; empty options keep historical defaults."""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from custom_components.epe_tarifa import EpeCoordinator
from custom_components.epe_tarifa.const import (
    CONF_SENSOR_EPE,
    CONF_SENSOR_HOME,
    SENSOR_EPE,
    SENSOR_HOME,
)


async def test_source_sensors_default_with_empty_options(hass: HomeAssistant) -> None:
    """Without options the coordinator must use the historical source sensors."""
    coord = EpeCoordinator(hass, options={})
    assert coord.sensor_epe == SENSOR_EPE
    assert coord.sensor_home == SENSOR_HOME


async def test_source_sensors_absent_options_match_defaults(hass: HomeAssistant) -> None:
    """options=None (entry created before the OptionsFlow existed) == defaults."""
    coord = EpeCoordinator(hass)
    assert coord.sensor_epe == SENSOR_EPE
    assert coord.sensor_home == SENSOR_HOME


async def test_source_sensors_honor_configured_options(hass: HomeAssistant) -> None:
    """Configured options replace the source sensors."""
    coord = EpeCoordinator(
        hass,
        options={
            CONF_SENSOR_EPE: "sensor.custom_epe",
            CONF_SENSOR_HOME: "sensor.custom_home",
        },
    )
    assert coord.sensor_epe == "sensor.custom_epe"
    assert coord.sensor_home == "sensor.custom_home"

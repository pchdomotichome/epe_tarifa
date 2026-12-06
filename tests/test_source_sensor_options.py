"""Fase 3: source sensors are configurable; empty options keep historical defaults."""

from __future__ import annotations

import threading
from unittest.mock import MagicMock

import pytest

pytest.importorskip("homeassistant")

from homeassistant.helpers import frame

from custom_components.epe_tarifa import EpeCoordinator
from custom_components.epe_tarifa.const import (
    CONF_SENSOR_EPE,
    CONF_SENSOR_HOME,
    SENSOR_EPE,
    SENSOR_HOME,
)


def _bare_hass() -> MagicMock:
    """Minimal hass stand-in for constructing the coordinator.

    Newer HA releases call frame.report_usage() from DataUpdateCoordinator when
    no config_entry is passed. That helper needs (a) the frame helper set up
    (normally done at HA boot) and (b) it hops to the event loop unless the
    caller is already the loop thread - with a MagicMock loop that hop raises
    "event loop is shutting down". Match the loop thread id so report_usage
    runs synchronously and the custom-integration IGNORE branch applies.
    """
    hass = MagicMock()
    hass.loop_thread_id = threading.get_ident()
    if hasattr(frame, "async_setup"):
        frame.async_setup(hass)
    return hass


def test_source_sensors_default_with_empty_options():
    """Without options the coordinator must use the historical source sensors."""
    coord = EpeCoordinator(_bare_hass(), options={})
    assert coord.sensor_epe == SENSOR_EPE
    assert coord.sensor_home == SENSOR_HOME


def test_source_sensors_absent_options_match_defaults():
    """options=None (entry created before the OptionsFlow existed) == defaults."""
    coord = EpeCoordinator(_bare_hass())
    assert coord.sensor_epe == SENSOR_EPE
    assert coord.sensor_home == SENSOR_HOME


def test_source_sensors_honor_configured_options():
    """Configured options replace the source sensors."""
    coord = EpeCoordinator(
        _bare_hass(),
        options={
            CONF_SENSOR_EPE: "sensor.custom_epe",
            CONF_SENSOR_HOME: "sensor.custom_home",
        },
    )
    assert coord.sensor_epe == "sensor.custom_epe"
    assert coord.sensor_home == "sensor.custom_home"

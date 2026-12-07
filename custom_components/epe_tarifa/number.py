"""Number platform for EPE Tarifa (editable three-phase daily usage)."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = hass.data[DOMAIN]
    async_add_entities([EpeTrifasicaDiaNumber(coordinator)])


class EpeTrifasicaDiaNumber(CoordinatorEntity, NumberEntity):
    """Daily three-phase usage; writes through the set_period service."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "trifasica_dia"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 0.0
    _attr_native_max_value = 9999.0
    _attr_native_step = 0.001
    _attr_native_unit_of_measurement = "kWh"
    _attr_icon = "mdi:engine"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator)
        self._coord = coordinator
        self._attr_unique_id = f"{DOMAIN}_trifasica_dia"

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, DOMAIN)},
            name="EPE Tarifa",
            manufacturer="EPE",
            model="epe_tarifa",
            entry_type=None,
        )

    @property
    def native_value(self) -> float:
        try:
            return round(float(self._coord.period._data.get("trifasica_dia", 0) or 0), 3)
        except (TypeError, ValueError):
            return 0.0

    async def async_set_native_value(self, value: float) -> None:
        # Persist through the service so the store, recompute and listeners stay central.
        await self.hass.services.async_call(DOMAIN, "set_period", {"trifasica_dia": value}, blocking=True)

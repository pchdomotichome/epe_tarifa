"""Plataforma de binary sensors del componente EPE Tarifa."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .cut import cut_pendiente


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = hass.data[DOMAIN]
    async_add_entities([EpeCutPendienteSensor(coordinator)])


class EpeCutPendienteSensor(CoordinatorEntity, BinarySensorEntity):
    """Encendido cuando EPE publicó un CUT más nuevo que el importado."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "cut_nuevo_disponible"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:file-alert-outline"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_cut_nuevo_disponible"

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
    def is_on(self) -> bool:
        return cut_pendiente(self.coordinator.cut._data)

    @property
    def extra_state_attributes(self) -> dict:
        cut = self.coordinator.cut._data
        return {
            "cut_disponible": cut.get("available_month"),
            "cut_importado": cut.get("month"),
        }

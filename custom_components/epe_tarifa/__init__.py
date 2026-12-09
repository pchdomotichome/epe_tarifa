"""EPE Tarifa y Amortización — integración personalizada.

Este archivo es sólo el *entry point* de Home Assistant: crea el coordinator,
levanta las plataformas y registra/da de baja los servicios. El código vive en:

- `coordinator.py` — `EpeCoordinator`: stores, cálculo y refresco.
- `services.py` — los `svc_*` y el alta/baja en el bus de servicios.
- `cut_actions.py` — descubrir, bajar, parsear y guardar el CUT.
- `storage.py` — `EpeStore`, un documento JSON del `.storage`.
- `billing.py` / `cut.py` — el cálculo y el parser, módulos puros (sin HA).

Ver `docs/arquitectura.md`.
"""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_START, Platform
from homeassistant.core import Event, HomeAssistant

from . import sensor  # noqa: F401
from .billing import fancy_total, simulate_bill
from .const import DOMAIN
from .coordinator import EpeCoordinator
from .services import async_register_services, async_unregister_services
from .storage import EpeStore

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR, Platform.NUMBER, Platform.BINARY_SENSOR]

# El cálculo vive en `billing.py` (módulo puro, sin HA): `fancy_total()` y
# `simulate_bill()` se reexportan acá por compatibilidad con los imports viejos.
__all__ = [
    "EpeCoordinator",
    "EpeStore",
    "fancy_total",
    "simulate_bill",
]


async def async_migrate_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Migra la entrada de configuración. El entry es data={} y no requiere migración real."""
    _LOGGER.debug(
        "Migrando entrada epe_tarifa de versión %s.%s",
        config_entry.version,
        config_entry.minor_version,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Crear coordinaador, plataformas y registrar servicios."""
    coordinator = EpeCoordinator(hass, entry.options)
    await coordinator.async_load()
    hass.data[DOMAIN] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Fase 7: publicar una vez las series por bimestre facturado (no-op sin recorder).
    coordinator.publish_bill_statistics()

    async def _options_updated(hass_: HomeAssistant, entry_: ConfigEntry) -> None:
        """Reload the entry when the options (source sensors) change."""
        await hass_.config_entries.async_reload(entry_.entry_id)

    entry.async_on_unload(entry.add_update_listener(_options_updated))

    async def _started(_event: Event) -> None:
        await coordinator.async_start()

    if hass.is_running:
        await coordinator.async_start()
    else:
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_START, _started)

    async_register_services(hass, coordinator)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator: EpeCoordinator = hass.data.get(DOMAIN)
    if coordinator:
        await coordinator.async_stop()
    async_unregister_services(hass)
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data.pop(DOMAIN, None)
    return unload_ok

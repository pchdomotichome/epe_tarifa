"""Almacenamiento JSON por documento (`.storage/epe_tarifa.*`).

Cada documento del dominio (tarifa, período, facturas, compras, ahorros, dólar
y CUT) es un `Store` de Home Assistant envuelto en `EpeStore`, que mantiene la
copia en memoria (`_data`) y la persiste. Movido desde `__init__.py` en la
Fase 10 sin cambios de comportamiento.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import VERSION_STORAGE


class EpeStore:
    """Almacenamiento JSON por documento (.storage/epe_tarifa.*)."""

    def __init__(self, hass: HomeAssistant, filename: str, default: dict) -> None:
        self._store = Store(hass, VERSION_STORAGE, filename)
        self._data: dict = dict(default)

    async def async_load(self) -> None:
        data = await self._store.async_load()
        if isinstance(data, dict):
            self._data.update(data)

    async def async_save(self, data: dict) -> None:
        self._data = data
        await self._store.async_save(data)

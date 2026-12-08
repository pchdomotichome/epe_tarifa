"""Diagnostics for EPE Tarifa (compact: counts and tails, never the full lists)."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .cut import cut_summary


def _tail(items: list) -> dict[str, Any]:
    """Count plus last element only - keeps the diagnostics zip small."""
    return {"count": len(items), "last": items[-1] if items else None}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    base: dict[str, Any] = {"entry": {"data": dict(entry.data), "options": dict(entry.options)}}
    coordinator = hass.data.get(DOMAIN)
    if coordinator is None:
        return base
    base.update(
        {
            "tariff": dict(coordinator.tariff._data),
            # CUT importado: sólo el resumen (mes, filas, bandas), no la tabla.
            "cut": cut_summary(coordinator.cut._data),
            "period": dict(coordinator.period._data),
            "dolar": dict(coordinator.dolar._data),
            "bills": _tail(coordinator.bills._data.get("list", [])),
            "ledger": _tail(coordinator.ledger._data.get("list", [])),
            "savings": _tail(coordinator.savings._data.get("list", [])),
            "values": dict(coordinator.values),
        }
    )
    return base

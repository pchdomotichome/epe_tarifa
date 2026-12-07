"""Series externas de estadísticas por bimestre facturado (Fase 7).

Publica en el recorder una serie por factura registrada, sin tocar los
``state_class`` de ninguna entidad existente:

- ``epe_tarifa:consumo_bimestre`` — kWh del medidor de cada bimestre.
- ``epe_tarifa:costo_bimestre`` — total en ARS de cada factura.

Cada punto se coloca en la fecha de cierre del bimestre a mediodía UTC (el
recorder exige timestamps "top of the hour") y la publicación es idempotente:
reimporta el histórico completo en cada llamada (upsert por ``start``).
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from homeassistant.core import HomeAssistant

CONSUMO_STATISTIC_ID = "epe_tarifa:consumo_bimestre"
COSTO_STATISTIC_ID = "epe_tarifa:costo_bimestre"
SOURCE = "epe_tarifa"


def _close_at_noon_utc(end: str) -> datetime | None:
    """Mediodía UTC del día de cierre; ``None`` si la fecha no es válida."""
    try:
        d = date.fromisoformat(end)
    except (TypeError, ValueError):
        return None
    return datetime(d.year, d.month, d.day, 12, 0, 0, tzinfo=UTC)


def publish_bimester_statistics(hass: HomeAssistant, bills: list[dict]) -> None:
    """(Re)publica las dos series del bimestre facturado.

    No-op si ``recorder`` no está entre los componentes de HA configurados.
    """
    if "recorder" not in hass.config.components or not bills:
        return

    # Imports perezosos: el componente no debe depender del recorder para
    # importar, y sólo se publica con recorder ya configurado.
    from homeassistant.components.recorder.models import StatisticMeanType, StatisticMetaData
    from homeassistant.components.recorder.statistics import async_add_external_statistics

    points: list[tuple[datetime, float, float]] = []
    for bill in sorted(bills, key=lambda b: (str(b.get("end", "")), str(b.get("fecha", "")))):
        start = _close_at_noon_utc(str(bill.get("end", "")))
        if start is None:
            continue
        points.append(
            (
                start,
                float(bill.get("kwh_meter", 0) or 0),
                float(bill.get("total_ars", 0) or 0),
            )
        )
    if not points:
        return

    consumo_rows: list[dict] = []
    costo_rows: list[dict] = []
    sum_kwh = 0.0
    sum_ars = 0.0
    for start, kwh, ars in points:
        sum_kwh += kwh
        sum_ars += ars
        consumo_rows.append({"start": start, "state": kwh, "sum": round(sum_kwh, 3)})
        costo_rows.append({"start": start, "state": ars, "sum": round(sum_ars, 2)})

    consumo_meta: StatisticMetaData = {
        "mean_type": StatisticMeanType.NONE,
        "has_sum": True,
        "name": "Consumo bimestre (EPE)",
        "source": SOURCE,
        "statistic_id": CONSUMO_STATISTIC_ID,
        "unit_class": "energy",
        "unit_of_measurement": "kWh",
    }
    costo_meta: StatisticMetaData = {
        "mean_type": StatisticMeanType.NONE,
        "has_sum": True,
        "name": "Costo bimestre (EPE)",
        "source": SOURCE,
        "statistic_id": COSTO_STATISTIC_ID,
        "unit_class": None,
        "unit_of_measurement": "ARS",
    }
    async_add_external_statistics(hass, consumo_meta, consumo_rows)
    async_add_external_statistics(hass, costo_meta, costo_rows)

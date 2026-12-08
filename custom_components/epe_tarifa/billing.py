"""Cálculo de la factura EPE con las filas del Cuadro Tarifario Único (Fase 8b).

Módulo **puro**: no importa Home Assistant, así el oráculo de la factura corre
con `pytest` sin el entorno de HA (igual que `cut.py`).

Modelo
======

Un período de facturación se describe como una lista de **tramos**: los trozos
del bimestre que cayeron bajo cada CUT, con los **días que declara la factura**
("Cuadro Tarifario Anterior / Intermedio / Actual"). No se deducen del
calendario: EPE factura los días que dice el papel::

    tramos = [
        {"month": "2026-08", "dias": 11, "row": fila_agosto,    "cap_bands": …, "taxes": …},
        {"month": "2026-09", "dias": 30, "row": fila_septiembre, …},
        {"month": "2026-10", "dias": 19, "row": fila_octubre,    …},
    ]

`row` es una fila del CUT tal como la devuelve :func:`cut.select_row`: cuota de
servicio, bloques (topes en kWh/**mes**) y, si la fila tiene varios tramos por
consumo mensual (p.ej. ``0–350`` y ``>350``), la lista ``tramos``.

Reglas (verificadas contra la factura 6/26, 239 kWh, 21/08–20/10):

1. **Cuota de servicio**: la de cada CUT prorrateada por sus días
   (``cuota × dias / 30``).
2. **kWh por tramo**: el consumo se reparte por días, por acumulado y con piso
   entero — 239 kWh en 11/30/19 días → 43 / 120 / 76 kWh.
3. **Bloques del período**: los topes del CUT son mensuales (75/150/300) y se
   prorratean por los días de cada tramo, así que un bimestre completo da
   150/300/600. Los bloques se llenan **en orden cronológico**: cada kWh paga
   el precio del CUT bajo el que se consumió, en el bloque donde cae.
4. **Bloque base (Decreto 943/2025)**: con subsidio, la bonificación sólo
   alcanza al bloque base del período — 300 kWh/mes en ene, feb, may, jun, jul,
   ago y dic; 150 kWh/mes en mar, abr, sep, oct y nov — prorrateado por los días
   de cada tramo. El excedente paga el precio pleno (el último bloque de la
   fila, que es el mismo de la fila sin subsidio).
5. **CAP e impuestos**: salen del **último** CUT del período. El CAP es la banda
   del consumo *del período* por los meses (``dias / 30``).
6. ``total = básico + leyes 6604/7797 + CAP + IVA + ley 12692``, con el IVA
   sobre ``básico + CAP``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

# Un "mes" tarifario son 30 días: así prorratea EPE cuota, bloques y CAP.
DIAS_MES = 30.0

# Decreto 943/2025 (vigente desde el 02/01/2026): bloque base bonificado, en
# kWh/mes, según el mes del consumo.
BLOQUE_BASE_MES: dict[int, float] = {
    1: 300.0,
    2: 300.0,
    3: 150.0,
    4: 150.0,
    5: 300.0,
    6: 300.0,
    7: 300.0,
    8: 300.0,
    9: 150.0,
    10: 150.0,
    11: 150.0,
    12: 300.0,
}

# Topes mensuales de los bloques cuando sólo hay tarifa plana (p1/p2/p3).
LEGACY_BLOCK_LIMITS: tuple[int | None, ...] = (75, 150, 300, None)

_EPS = 1e-9


# --------------------------------------------------------------------- utils


def _f(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _mes_numero(value: Any) -> int | None:
    """Número de mes de ``"2026-10"``, ``"2026-10-01"``, ``10`` o un date."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 1 <= value <= 12 else None
    mes = getattr(value, "month", None)
    if isinstance(mes, int):
        return mes
    texto = str(value).strip()
    partes = texto.replace("/", "-").split("-")
    if len(partes) >= 2 and partes[0].isdigit() and partes[1].isdigit():
        mes = int(partes[1])
        return mes if 1 <= mes <= 12 else None
    if texto.isdigit() and 1 <= int(texto) <= 12:
        return int(texto)
    return None


def bloque_base_mes(month: Any, default: float = 150.0) -> float:
    """Bloque base bonificado (kWh/mes) del mes de `month` (Decreto 943/2025)."""
    mes = _mes_numero(month)
    if mes is None:
        return default
    return BLOQUE_BASE_MES.get(mes, default)


def _tramos_lista(tramos: Mapping[str, Any] | Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Normaliza el argumento: un tramo suelto o una lista; descarta los vacíos."""
    if isinstance(tramos, Mapping):
        tramos = [tramos]
    out: list[dict[str, Any]] = []
    for tramo in tramos or []:
        if not isinstance(tramo, Mapping):
            continue
        dias = _f(tramo.get("dias"))
        if dias <= 0:
            continue
        out.append(dict(tramo))
    return out


def dias_total(tramos: Sequence[Mapping[str, Any]]) -> float:
    """Días del período = suma de los días declarados de cada tramo."""
    return sum(_f(t.get("dias")) for t in tramos)


def _row(tramo: Mapping[str, Any]) -> dict[str, Any]:
    row = tramo.get("row")
    return dict(row) if isinstance(row, Mapping) else {}


def _subsidio(tramos: Sequence[Mapping[str, Any]], override: bool | None) -> bool:
    """Si el período es con subsidio: el parámetro manda; si no, la última fila."""
    if override is not None:
        return bool(override)
    for tramo in reversed(tramos):
        if tramo.get("subsidio") is not None:
            return bool(tramo.get("subsidio"))
        row = _row(tramo)
        if row.get("subsidio") is not None:
            return bool(row.get("subsidio"))
    return False


def row_blocks(row: Mapping[str, Any], kwh_mes: float = 0.0) -> list[dict[str, Any]]:
    """Bloques de la fila para un consumo de `kwh_mes` kWh/mes.

    Una fila del CUT puede tener varios tramos por consumo mensual (``0–350`` y
    ``>350``, por ejemplo) con precios distintos; se elige el que contiene a
    `kwh_mes`.
    """
    tramos = row.get("tramos")
    if isinstance(tramos, Sequence) and not isinstance(tramos, (str, bytes)):
        for tramo in tramos:
            if not isinstance(tramo, Mapping):
                continue
            desde = _f(tramo.get("desde_kwh_mes"))
            hasta = tramo.get("hasta_kwh_mes")
            if kwh_mes + _EPS < desde:
                continue
            if hasta is None or kwh_mes < _f(hasta) + _EPS:
                blocks = tramo.get("blocks")
                if blocks:
                    return [dict(b) for b in blocks]
    return [dict(b) for b in (row.get("blocks") or [])]


def _cuota(row: Mapping[str, Any], kwh_mes: float = 0.0) -> float:
    """Cuota de servicio mensual de la fila (la del tramo si lo trae)."""
    tramos = row.get("tramos")
    if isinstance(tramos, Sequence) and not isinstance(tramos, (str, bytes)):
        for tramo in tramos:
            if not isinstance(tramo, Mapping) or tramo.get("cuota") is None:
                continue
            desde = _f(tramo.get("desde_kwh_mes"))
            hasta = tramo.get("hasta_kwh_mes")
            if kwh_mes + _EPS < desde:
                continue
            if hasta is None or kwh_mes < _f(hasta) + _EPS:
                return _f(tramo.get("cuota"))
    return _f(row.get("cuota"))


# ------------------------------------------------------------------- bloques


def split_kwh(kwh: float, tramos: Sequence[Mapping[str, Any]]) -> list[float]:
    """Reparte `kwh` entre los tramos por días: acumulado con piso entero.

    239 kWh en 11 + 30 + 19 días → ``[43, 120, 76]`` (así factura EPE: el
    acumulado se trunca y el último tramo se queda con el resto).
    """
    tramos = list(tramos)
    total_dias = dias_total(tramos)
    if not tramos:
        return []
    if total_dias <= 0:
        return [float(kwh)] + [0.0] * (len(tramos) - 1)
    kwh = max(_f(kwh), 0.0)
    out: list[float] = []
    acum_dias = 0.0
    previo = 0.0
    for i, tramo in enumerate(tramos):
        acum_dias += _f(tramo.get("dias"))
        if i == len(tramos) - 1:
            acumulado = kwh
        else:
            acumulado = math.floor(kwh * acum_dias / total_dias)
        out.append(max(acumulado - previo, 0.0))
        previo = acumulado
    return out


def period_blocks(
    tramos: Sequence[Mapping[str, Any]],
    kwh_mes: float = 0.0,
    *,
    subsidio: bool | None = None,
) -> list[dict[str, Any]]:
    """Escalones del período: ``[{"bloque": idx, "hasta": tope_acumulado}]``.

    Los topes del CUT son mensuales; cada tramo aporta ``tope × dias / 30``. Con
    subsidio, los bloques bonificados se recortan al bloque base del período
    (Decreto 943/2025) y el resto va al bloque pleno (el último de la fila).
    """
    tramos = list(tramos)
    if not tramos:
        return []
    bloques_por_tramo = [row_blocks(_row(t), kwh_mes) for t in tramos]
    n_bloques = max((len(b) for b in bloques_por_tramo), default=0)
    if n_bloques == 0:
        return []

    base: float | None = None
    if _subsidio(tramos, subsidio):
        base = sum(bloque_base_mes(t.get("month")) * _f(t.get("dias")) / DIAS_MES for t in tramos)

    escalones: list[dict[str, Any]] = []
    previo = 0.0
    for idx in range(n_bloques - 1):  # el último bloque nunca tiene tope
        tope: float | None = 0.0
        for tramo, bloques in zip(tramos, bloques_por_tramo):
            bloque = bloques[min(idx, len(bloques) - 1)] if bloques else {}
            hasta = bloque.get("hasta_kwh")
            if hasta is None:
                tope = None
                break
            tope += _f(hasta) * _f(tramo.get("dias")) / DIAS_MES
        if tope is None:
            escalones.append({"bloque": idx, "hasta": None})
            return escalones
        if base is not None:
            tope = min(tope, base)
        if tope <= previo + _EPS:
            continue  # bloque que el bloque base deja sin lugar
        escalones.append({"bloque": idx, "hasta": tope})
        previo = tope
        if base is not None and tope >= base - _EPS:
            break
    escalones.append({"bloque": n_bloques - 1, "hasta": None})
    return escalones


def energia(
    kwh: float,
    tramos: Sequence[Mapping[str, Any]],
    *,
    subsidio: bool | None = None,
) -> dict[str, Any]:
    """Energía del período: llena los bloques en orden cronológico.

    Devuelve ``{"total", "bloques", "reparto", "escalones"}``; `bloques` trae el
    detalle por bloque (kWh, importe y precio medio) como lo muestra la factura.
    """
    tramos = _tramos_lista(tramos)
    total_dias = dias_total(tramos)
    kwh = max(_f(kwh), 0.0)
    kwh_mes = kwh * DIAS_MES / total_dias if total_dias > 0 else kwh
    escalones = period_blocks(tramos, kwh_mes, subsidio=subsidio)
    reparto = split_kwh(kwh, tramos)
    detalle: dict[int, dict[str, Any]] = {}
    total = 0.0
    usado = 0.0
    if not escalones:
        return {"total": 0.0, "bloques": [], "reparto": reparto, "escalones": escalones}

    for tramo, parte in zip(tramos, reparto):
        bloques = row_blocks(_row(tramo), kwh_mes)
        if not bloques:
            continue
        restante = parte
        while restante > _EPS:
            escalon = next(
                (e for e in escalones if e["hasta"] is None or usado < _f(e["hasta"]) - _EPS),
                escalones[-1],
            )
            cabe = restante if escalon["hasta"] is None else min(restante, _f(escalon["hasta"]) - usado)
            if cabe <= _EPS:  # defensivo: nunca debería pasar con el último sin tope
                break
            idx = min(int(escalon["bloque"]), len(bloques) - 1)
            precio = _f(bloques[idx].get("precio"))
            importe = cabe * precio
            total += importe
            item = detalle.setdefault(
                int(escalon["bloque"]),
                {"bloque": int(escalon["bloque"]) + 1, "hasta": escalon["hasta"], "kwh": 0.0, "importe": 0.0},
            )
            item["kwh"] += cabe
            item["importe"] += importe
            usado += cabe
            restante -= cabe

    bloques_out = []
    for idx in sorted(detalle):
        item = detalle[idx]
        item["precio"] = item["importe"] / item["kwh"] if item["kwh"] > 0 else 0.0
        bloques_out.append(item)
    return {"total": total, "bloques": bloques_out, "reparto": reparto, "escalones": escalones}


# ----------------------------------------------------------------- impuestos


def band_value(kwh: float, bands: Sequence[Mapping[str, Any]] | None) -> float:
    """Valor del CAP (ARS/mes) de la banda que contiene a `kwh`."""
    # kWh proyectado/medido es float; las bandas son enteras → floor para no
    # caer en el hueco entre `hasta` y el `desde` de la siguiente (B8).
    kwh_floor = math.floor(max(_f(kwh), 0.0))
    for band in bands or []:
        desde = _f(band.get("desde"))
        hasta = _f(band.get("hasta"))
        valor = _f(band.get("valor"))
        if desde <= kwh_floor <= hasta:
            return valor
        if kwh_floor <= hasta and not band.get("desde"):
            return valor
    return 0.0


def _ultimo(tramos: Sequence[Mapping[str, Any]], clave: str) -> Any:
    """Primer valor no vacío de `clave` mirando los tramos del final al principio."""
    for tramo in reversed(list(tramos)):
        valor = tramo.get(clave)
        if valor:
            return valor
    return None


# -------------------------------------------------------------------- factura


def fancy_total(
    kwh: float,
    tramos: Mapping[str, Any] | Sequence[Mapping[str, Any]],
    *,
    cap_bands: Sequence[Mapping[str, Any]] | None = None,
    taxes: Mapping[str, Any] | None = None,
    subsidio: bool | None = None,
) -> dict[str, Any]:
    """Factura completa de `kwh` en el período descripto por `tramos`.

    `tramos` es la lista de tramos de CUT del período (fila + días); CAP e
    impuestos salen del último tramo salvo que se pasen explícitos.
    """
    tramos = _tramos_lista(tramos)
    dias = dias_total(tramos)
    meses = dias / DIAS_MES if dias > 0 else 0.0
    kwh = max(_f(kwh), 0.0)
    kwh_mes = kwh * DIAS_MES / dias if dias > 0 else kwh

    cuota = sum(_cuota(_row(t), kwh_mes) * _f(t.get("dias")) / DIAS_MES for t in tramos)
    ene = energia(kwh, tramos, subsidio=subsidio)
    basico = cuota + ene["total"]

    imp = dict(taxes or _ultimo(tramos, "taxes") or {})
    bandas = cap_bands if cap_bands is not None else (_ultimo(tramos, "cap_bands") or [])

    ley6604 = basico * _f(imp.get("pct_6604")) / 100
    ley7797 = basico * _f(imp.get("pct_7797")) / 100
    cap = band_value(kwh, bandas) * meses
    iva = (basico + cap) * _f(imp.get("pct_iva")) / 100
    ley12692 = _f(imp.get("ley12692")) * meses
    total = basico + ley6604 + ley7797 + cap + iva + ley12692

    return {
        "kwh": round(kwh, 2),
        "dias": round(dias, 2),
        "cuota": round(cuota, 2),
        "energia": round(ene["total"], 2),
        "basico": round(basico, 2),
        "ley6604": round(ley6604, 2),
        "ley7797": round(ley7797, 2),
        "leyes": round(ley6604 + ley7797, 2),
        "cap": round(cap, 2),
        "iva": round(iva, 2),
        "ley12692": round(ley12692, 2),
        "total": round(total, 2),
        "bloques": [
            {
                "bloque": b["bloque"],
                "kwh": round(b["kwh"], 2),
                "precio": round(b["precio"], 4),
                "importe": round(b["importe"], 2),
            }
            for b in ene["bloques"]
        ],
    }


def simulate_bill(
    kwh: float,
    tramos: Mapping[str, Any] | Sequence[Mapping[str, Any]],
    *,
    cap_bands: Sequence[Mapping[str, Any]] | None = None,
    taxes: Mapping[str, Any] | None = None,
    subsidio: bool | None = None,
) -> dict[str, Any]:
    """Desglose de la factura simulada (respuesta del servicio `simulate_bill`)."""
    ref = fancy_total(kwh, tramos, cap_bands=cap_bands, taxes=taxes, subsidio=subsidio)
    kwh_f = max(_f(kwh), 0.0)
    bloques = ref["bloques"]
    return {
        "basico": ref["basico"],
        "cap": ref["cap"],
        "leyes": ref["leyes"],  # leyes 6604 + 7797
        "iva": ref["iva"],
        "ley12692": ref["ley12692"],
        "total": ref["total"],
        "blended": round(ref["total"] / kwh_f, 2) if kwh_f > 0 else 0.0,
        "bloque": f"P{bloques[-1]['bloque']}" if bloques else "P1",
        "cuota": ref["cuota"],
        "energia": ref["energia"],
        "dias": ref["dias"],
        "bloques": bloques,
    }


def marginal_price(
    kwh: float,
    tramos: Sequence[Mapping[str, Any]],
    *,
    subsidio: bool | None = None,
) -> float:
    """Precio del próximo kWh (último bloque alcanzado, con el CUT vigente)."""
    tramos = _tramos_lista(tramos)
    if not tramos:
        return 0.0
    dias = dias_total(tramos)
    kwh_mes = _f(kwh) * DIAS_MES / dias if dias > 0 else _f(kwh)
    escalones = period_blocks(tramos, kwh_mes, subsidio=subsidio)
    bloques = row_blocks(_row(tramos[-1]), kwh_mes)
    if not escalones or not bloques:
        return 0.0
    escalon = next(
        (e for e in escalones if e["hasta"] is None or _f(kwh) < _f(e["hasta"]) - _EPS),
        escalones[-1],
    )
    return _f(bloques[min(int(escalon["bloque"]), len(bloques) - 1)].get("precio"))


# --------------------------------------------------------- tarifa plana (legacy)


def tariff_row(tariff: Mapping[str, Any]) -> dict[str, Any]:
    """Fila equivalente a la tarifa plana vigente (`p1`/`p2`/`p3`).

    Los topes de `p1`/`p2`/`p3` son los mensuales del CUT (75/150/300 kWh); el
    excedente repite `p3`. Sin CUT importado el cálculo sigue andando igual.
    """
    p1 = _f(tariff.get("p1"))
    p2 = _f(tariff.get("p2"))
    p3 = _f(tariff.get("p3"))
    return {
        "codigo": None,
        "descripcion": "tarifa plana configurada",
        "cuota": _f(tariff.get("cuota_servicio")),
        "subsidio": False,
        "blocks": [
            {"hasta_kwh": 75, "precio": p1},
            {"hasta_kwh": 150, "precio": p2},
            {"hasta_kwh": 300, "precio": p3},
            {"hasta_kwh": None, "precio": p3},
        ],
    }


def tramos_from_tariff(tariff: Mapping[str, Any], meses: float) -> list[dict[str, Any]]:
    """Un único tramo de `meses × 30` días con la tarifa plana vigente."""
    return [
        {
            "month": tariff.get("month"),
            "dias": max(_f(meses), 0.0) * DIAS_MES,
            "row": tariff_row(tariff),
            "cap_bands": list(tariff.get("cap_bands") or []),
            "taxes": {
                "pct_6604": _f(tariff.get("pct_6604")),
                "pct_7797": _f(tariff.get("pct_7797")),
                "pct_iva": _f(tariff.get("pct_iva")),
                "ley12692": _f(tariff.get("ley12692")),
            },
            "subsidio": False,
            "fuente": "tarifa",
        }
    ]


def tramo_from_cut(
    doc: Mapping[str, Any],
    row: Mapping[str, Any],
    dias: float,
    month: str | None = None,
) -> dict[str, Any]:
    """Tramo armado con una fila del CUT y el documento que la trae."""
    return {
        "month": str(month or doc.get("month") or ""),
        "dias": _f(dias),
        "codigo": row.get("codigo"),
        "row": dict(row),
        "cap_bands": list(doc.get("cap_bands") or []),
        "taxes": dict(doc.get("taxes") or {}),
        "subsidio": row.get("subsidio"),
        "fuente": "cut",
    }

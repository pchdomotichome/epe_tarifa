"""Servicios de `epe_tarifa`: los `svc_*` del coordinator y su registro.

`EpeServices` es un **mixin**: no hereda de nada y no tiene estado propio.
Sus métodos usan los atributos que define `EpeCoordinator` (`hass`, los stores
`tariff`/`period`/`bills`/`ledger`/`savings`/`dolar`, `tramos()`,
`async_recompute()`…), así que sólo tiene sentido mezclado en esa clase.

`async_register_services()` / `async_unregister_services()` son el alta y la
baja en el bus de servicios, con los esquemas `voluptuous` de cada servicio.

Movido desde `__init__.py` en la Fase 10: ni los cuerpos ni los esquemas
cambian.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv

from .billing import fancy_total, simulate_bill
from .const import (
    CONF_AHORRO_KWH,
    CONF_AHORRO_USD,
    CONF_API_KEY,
    CONF_ARS,
    CONF_CAP_BANDS,
    CONF_CARACTERISTICA,
    CONF_CUOTA,
    CONF_END,
    CONF_FECHA,
    CONF_FILE_HASH,
    CONF_KWH_METER,
    CONF_LEY12692,
    CONF_MONTH,
    CONF_P1,
    CONF_P2,
    CONF_P3,
    CONF_PATH,
    CONF_PCT_6604,
    CONF_PCT_7797,
    CONF_PCT_IVA,
    CONF_PRODUCTO,
    CONF_START,
    CONF_SUBSIDIO,
    CONF_TOTAL_ARS,
    CONF_TRAMOS,
    CONF_USD,
    CONF_ZONA,
    DOMAIN,
)

if TYPE_CHECKING:  # sólo para anotar; evita el ciclo services <-> coordinator
    from .coordinator import EpeCoordinator

_LOGGER = logging.getLogger(__name__)


class EpeServices:
    """Mixin con los servicios del dominio (menos los del CUT: `cut_actions`)."""

    # ------------------------------------------------------------------ servicios

    async def svc_update_tariff(self, call: ServiceCall) -> dict:
        patch = dict(call.data)
        month = patch.pop(CONF_MONTH, None)
        if month:
            self.tariff._data["month"] = str(month)
        for key in (CONF_CUOTA, CONF_P1, CONF_P2, CONF_P3, CONF_LEY12692, CONF_PCT_6604, CONF_PCT_7797, CONF_PCT_IVA):
            if key in patch:
                try:
                    self.tariff._data[key] = float(patch[key])
                except (TypeError, ValueError):
                    raise HomeAssistantError(f"{key} debe ser numérico") from None
        if patch.get(CONF_CAP_BANDS):
            bands = []
            for band in patch[CONF_CAP_BANDS]:
                if isinstance(band, dict):
                    try:
                        bands.append(
                            {
                                "desde": float(band.get("desde", 0)),
                                "hasta": float(band.get("hasta", 999999)),
                                "valor": float(band.get("valor", 0)),
                            }
                        )
                    except (TypeError, ValueError):
                        continue
            if bands:
                self.tariff._data["cap_bands"] = bands
        if patch.get("cap_bands_csv"):
            bands = self._parse_cap_bands_csv(str(patch["cap_bands_csv"]))
            if bands:
                self.tariff._data["cap_bands"] = bands
        # Suministro: con qué fila del CUT se calcula (Fase 8b).
        for key in (CONF_ZONA, CONF_CARACTERISTICA):
            if patch.get(key):
                self.tariff._data[key] = str(patch[key]).strip()
        if CONF_SUBSIDIO in patch:
            self.tariff._data[CONF_SUBSIDIO] = bool(patch[CONF_SUBSIDIO])
        await self.tariff.async_save(dict(self.tariff._data))
        await self.async_recompute()
        return dict(self.tariff._data)

    @staticmethod
    def _parse_cap_bands_csv(csv_text: str) -> list[dict]:
        """Parsea el CSV de bandas del CUT: `kWh_bim_min;kWh_bim_max;ars_cap_mes` por línea."""
        import csv as _csv

        bands = []
        for row in _csv.reader(csv_text.strip().splitlines(), delimiter=";"):
            if len(row) < 3:
                continue
            try:
                desde = float(row[0].strip().replace(",", "."))
                hasta = float(row[1].strip().replace(",", "."))
                valor = float(row[2].strip().replace(",", "."))
            except ValueError:
                continue
            bands.append({"desde": desde, "hasta": hasta, "valor": valor})
        return bands

    async def svc_set_period(self, call: ServiceCall) -> dict:
        data = call.data
        period = dict(self.period._data)
        if data.get(CONF_START):
            period["start"] = data[CONF_START]
        if data.get(CONF_END):
            period["end"] = data[CONF_END]
        if CONF_KWH_METER in data:
            period["kwh_meter"] = float(data[CONF_KWH_METER])
        if data.get("dias"):
            period["dias"] = float(data["dias"])
        if "trifasica_dia" in data:
            period["trifasica_dia"] = round(float(data["trifasica_dia"]), 3)
        if CONF_TRAMOS in data:
            # Los días de cada CUT los declara la factura ("Cuadro Tarifario
            # Anterior / Intermedio / Actual"); no se deducen del calendario.
            tramos = self._parse_tramos(data[CONF_TRAMOS])
            period[CONF_TRAMOS] = tramos
            if tramos and not data.get("dias"):
                period["dias"] = sum(t["dias"] for t in tramos)
        await self.period.async_save(period)
        await self.async_recompute()
        return dict(self.period._data)

    async def svc_simulate_bill(self, call: ServiceCall) -> dict:
        """Simula una factura con los tramos de CUT del período; no guarda nada."""
        kwh = float(call.data["kwh"])
        return simulate_bill(kwh, self.tramos())

    async def svc_register_bill(self, call: ServiceCall) -> dict:
        data = call.data
        start = str(data[CONF_START])
        end = str(data[CONF_END])
        med_ant = data.get("medidor_anterior")
        med_act = data.get("medidor_actual")
        kwh_meter = data.get(CONF_KWH_METER)
        if kwh_meter is None and med_ant is not None and med_act is not None:
            kwh_meter = float(med_act) - float(med_ant)
        if kwh_meter is None:
            raise HomeAssistantError("kwh_meter requerido (o medidor_anterior + medidor_actual)")  # B2
        try:
            kwh_meter = float(kwh_meter)
        except (TypeError, ValueError) as exc:
            raise HomeAssistantError(f"kwh_meter debe ser numérico: {kwh_meter!r}") from exc
        total_ars = float(data[CONF_TOTAL_ARS])
        tstamp = dt.datetime.now().isoformat(timespec="seconds")

        tmp = dict(self.period._data)
        tmp["start"], tmp["end"] = start, end
        tmp["kwh_meter"] = kwh_meter
        w_s, w_e = self._window(tmp)
        kwh_epe = await self._sum_period(self.sensor_epe, w_s, w_e)
        kwh_home = await self._sum_period(self.sensor_home, w_s, w_e)
        trifasica = max(0.0, kwh_meter - kwh_epe)

        period = dict(self.period._data)
        period["start"], period["end"] = start, end
        period["kwh_meter"] = kwh_meter
        # P8: dias desde (end-start+1) si no se puede usar un period.dias válido
        try:
            _s = dt.datetime.strptime(start, "%Y-%m-%d")
            _e = dt.datetime.strptime(end, "%Y-%m-%d")
            dias = float((_e - _s).days + 1)
        except (ValueError, TypeError):
            dias = float(period.get("dias", 60))
        if dias <= 0:
            dias = float(period.get("dias", 60))
        period["dias"] = dias
        if trifasica > 0:
            period["trifasica_dia"] = round(trifasica / dias, 3)
        await self.period.async_save(period)

        blended_real = total_ars / kwh_meter if kwh_meter > 0 else 0.0
        ahorro_kwh = max(kwh_home - kwh_epe, 0.0)
        dolar = self.dolar._data.get("venta")

        # ahorro directo (ARS) si se pasa el total sin FV; si no, estimado por blended
        total_sin_fv = data.get("total_sin_fv")
        if total_sin_fv is not None and float(total_sin_fv) > total_ars:
            ahorro_ars = float(total_sin_fv) - total_ars
        else:
            ahorro_ars = ahorro_kwh * blended_real
        ahorro_usd = ahorro_ars / dolar if dolar else None
        proyectado = fancy_total(kwh_meter, self.tramos(dias))["total"] if kwh_meter > 0 else 0.0
        desvio = (total_ars - proyectado) / total_ars * 100 if total_ars > 0 else 0.0

        record = {
            "fecha": tstamp,
            "start": start,
            "end": end,
            "dias": dias,
            "medidor_anterior": float(med_ant) if med_ant is not None else None,
            "medidor_actual": float(med_act) if med_act is not None else None,
            "kwh_meter": kwh_meter,
            "kwh_epe_ha": round(kwh_epe, 2),
            "kwh_home_ha": round(kwh_home, 2),
            "kwh_trifasica": round(trifasica, 2),
            "total_ars": total_ars,
            "total_sin_fv": float(total_sin_fv) if total_sin_fv is not None else None,
            "detalle": {
                k: round(float(data.get(k, 0) or 0), 2)
                for k in ("basico", "ley6604", "ley7797", "cap", "iva", "ley12692")
                if data.get(k) is not None
            },
            "blended": round(blended_real, 2),
            "proyectado": round(proyectado, 0),
            "desvio_pct": round(desvio, 2),
            "ahorro_kwh": round(ahorro_kwh, 2),
            "ahorro_ars": round(ahorro_ars, 0),
            "ahorro_usd": round(ahorro_usd, 2) if ahorro_usd is not None else None,
            "dolar": dolar,
        }
        self.bills._data.setdefault("list", []).append(record)
        await self.bills.async_save(dict(self.bills._data))
        self.publish_bill_statistics()
        if ahorro_usd is not None:
            self.savings._data.setdefault("list", []).append(
                {
                    "fecha": tstamp,
                    "start": start,
                    "end": end,
                    "ahorro_kwh": round(ahorro_kwh, 2),
                    "ahorro_usd": round(ahorro_usd, 2),
                    "dolar": dolar,
                }
            )
            await self.savings.async_save(dict(self.savings._data))
        await self.async_recompute()
        return record

    async def svc_add_purchase(self, call: ServiceCall) -> dict:
        data = call.data
        item = {
            "fecha": str(data.get(CONF_FECHA, "")),
            "producto": str(data.get(CONF_PRODUCTO, "")),
            "usd": float(data.get(CONF_USD, 0)),
            "ars": float(data.get(CONF_ARS, 0)),
        }
        items = self.ledger._data.setdefault("list", [])
        items.append(item)
        items.sort(key=lambda x: str(x.get("fecha", "")))  # P9
        await self.ledger.async_save(dict(self.ledger._data))
        await self.async_recompute()
        return item

    async def svc_update_dolar(self, _call: ServiceCall) -> dict:
        ok = await self.async_refresh_dolar(force=True)
        return {"ok": ok, **self.dolar._data}

    async def svc_add_saved_period(self, call: ServiceCall) -> dict:
        """Registra un período de ahorro manual (histórico CSV o factura con datos propios)."""
        data = call.data
        tstamp = data.get("fecha") or dt.datetime.now().isoformat(timespec="seconds")
        record = {
            "fecha": tstamp,
            "start": str(data.get(CONF_START, "")),
            "end": str(data.get(CONF_END, "")),
            "ahorro_kwh": float(data.get(CONF_AHORRO_KWH, 0)),
            "ahorro_usd": float(data.get(CONF_AHORRO_USD, 0)),
            "dolar": data.get("dolar"),
            "nota": data.get("nota", ""),
        }
        self.savings._data.setdefault("list", []).append(record)
        self.savings._data["list"].sort(key=lambda x: str(x.get("fecha", "")))
        await self.savings.async_save(dict(self.savings._data))
        await self.async_recompute()
        return record

    async def svc_remove_purchase(self, call: ServiceCall) -> dict:
        """Elimina una compra del ledger por índice (0-based)."""
        index = int(call.data.get("index", -1))
        items = self.ledger._data.get("list", [])
        if not (0 <= index < len(items)):
            raise HomeAssistantError(f"Índice fuera de rango: {index}")
        removed = items.pop(index)
        await self.ledger.async_save(dict(self.ledger._data))
        await self.async_recompute()
        return {"removido": removed}

    async def svc_import_history_csv(self, call: ServiceCall) -> dict:
        """Sincroniza el histórico de facturas desde un CSV local (reemplaza bills+savings).

        Es un sync completo: al importar se reconstruyen las listas de facturas y
        de ahorros desde cero. Re-ejecutar el servicio tras corregir el CSV o el
        parser repara el estado sin duplicar registros.
        """
        path = str(call.data.get(CONF_PATH, "www/epe/epe_historico.csv"))
        full = self.hass.config.path(path)
        dolar = self.dolar._data.get("venta")
        records = await self.hass.async_add_executor_job(self._parse_history_csv, full, dolar)

        bills = [rec["bill"] for rec in records]
        savings = [rec["saved"] for rec in records if rec.get("saved")]
        savings.sort(key=lambda x: str(x.get("fecha", "")))
        # B4: ordenar bills (last_bill=bills[-1]) + reconstruir proyectado
        for b in bills:
            dias = self._bill_dias(b)
            kwh = float(b.get("kwh_meter", 0) or 0)
            b["dias"] = dias
            b["proyectado"] = fancy_total(kwh, self.tramos(dias))["total"] if kwh > 0 else 0.0
        bills.sort(key=lambda x: (str(x.get("end", "")), str(x.get("fecha", ""))))
        self.bills._data["list"] = bills
        self.savings._data["list"] = savings
        await self.bills.async_save(dict(self.bills._data))
        await self.savings.async_save(dict(self.savings._data))
        self.publish_bill_statistics()
        # B4: no dejar `period` stale tras reconstruir bills
        if bills:
            last = bills[-1]
            period = dict(self.period._data)
            if last.get("start"):
                period["start"] = last["start"]
            if last.get("end"):
                period["end"] = last["end"]
            period["dias"] = self._bill_dias(last)
            period["kwh_meter"] = float(last.get("kwh_meter", 0) or 0)
            await self.period.async_save(period)
        await self.async_recompute()
        return {
            "filas_parseadas": len(records),
            "facturas": len(bills),
            "ahorros": len(savings),
            "ahorro_usd_acumulado": round(sum(float(s.get("ahorro_usd", 0) or 0) for s in savings), 2),
        }

    @staticmethod
    def _bill_dias(bill: dict) -> float:
        try:
            _s = dt.datetime.strptime(str(bill.get("start", "")), "%Y-%m-%d")
            _e = dt.datetime.strptime(str(bill.get("end", "")), "%Y-%m-%d")
            n = (_e - _s).days + 1
            if n > 0:
                return float(n)
        except (ValueError, TypeError):
            pass
        try:
            return float(bill.get("dias", 60) or 60)
        except (TypeError, ValueError):
            return 60.0

    @staticmethod
    def _parse_history_csv(full: str, dolar: float | None) -> list[dict]:
        import csv as _csv
        import os

        if not os.path.exists(full):
            raise HomeAssistantError(f"CSV no encontrado: {full}")
        with open(full, encoding="utf-8-sig", newline="") as fh:
            content = fh.read()
        delimiter = ";" if ";" in content.splitlines()[0] else ","
        reader = list(_csv.reader(content.splitlines(), delimiter=delimiter))
        if not reader:
            return []

        def norm(x: str) -> str:
            return (x or "").strip().lower().replace(" ", "_").replace("á", "a")

        header = [norm(c) for c in reader[0]]
        aliases = {
            "inicio": ["inicio", "desde", "inicio_periodo", "fecha_inicio", "ini", "inicio_periodo"],
            "fin": ["fin", "hasta", "fecha_fin", "fin_periodo"],
            "kwh": ["kwh", "kwh_facturado", "consumo", "kwh_meter", "kwh_medidor", "kwh_factura"],
            "kwh_real": ["kwh_real_consumido", "kwh_real", "kwh_consumido", "kwh_medidor_real", "consumo_real"],
            "total": ["total", "total_ars", "total_factura_ars", "importe", "monto", "monto_factura"],
            "sin_fv": ["total_sin_fv_ars", "total_sin_fv", "sin_fv", "total_factura_sin_fv_ars", "sin_fv_ars"],
            "ahorro_kwh": ["ahorro_kwh", "kwh_ahorrado", "ahorro", "kwh_ahorro"],
            "dolar": ["dolar", "dolar_ref", "usd"],
            "nota": ["nota", "observacion", "periodo", "descripcion"],
            "fecha": ["fecha", "fecha_factura", "fechafactura", "fecha_emision"],
        }
        col = {}
        for key, words in aliases.items():
            for i, h in enumerate(header):
                if h in words:
                    col[key] = i
                    break
        if "kwh" not in col or "total" not in col:
            # template posicional: inicio;fin;kwh;total;ahorro;dolar;nota
            col = {"inicio": 0, "fin": 1, "kwh": 2, "total": 3, "ahorro_kwh": 4, "dolar": 5, "nota": 6}

        def _num(v):
            if v in (None, ""):
                return None
            s = str(v).strip()
            try:
                if "," in s and "." in s and s.rfind(",") > s.rfind("."):
                    s = s.replace(".", "").replace(",", ".")
                elif "," in s:
                    s = s.replace(",", ".")
                return float(s)
            except ValueError:
                return None

        def _date(v):
            if v in (None, ""):
                return None
            s = str(v).strip()
            for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
                try:
                    return dt.datetime.strptime(s, fmt).strftime("%Y-%m-%d")
                except ValueError:
                    continue
            return None

        def _get(idx):
            if idx is None or len(row) <= idx:
                return None
            return row[idx].strip() if row[idx] is not None else None

        out = []
        for row in reader[1:]:
            if len(row) < 2 or not row[0].strip():
                continue
            kwh = _num(_get(col.get("kwh")))
            total = _num(_get(col.get("total")))
            if not kwh or not total:
                continue
            inicio = _date(_get(col.get("inicio")))
            fin = _date(_get(col.get("fin")))
            kwh_real = _num(_get(col.get("kwh_real")))
            sin_fv = _num(_get(col.get("sin_fv")))
            ahorro_kwh = _num(_get(col.get("ahorro_kwh")))
            dolar_row = _num(_get(col.get("dolar")))
            nota = _get(col.get("nota")) or ""
            fecha = _date(_get(col.get("fecha"))) or inicio or dt.datetime.now().strftime("%Y-%m-%d")

            blended = total / kwh if kwh else 0.0
            dolar_ef = dolar_row or dolar
            saved = None
            if dolar_ef:
                # ahorro directo (ARS): factura sin FV − factura con FV
                ahorro_ars = (sin_fv - total) if (sin_fv and sin_fv > total) else 0.0
                # ahorro kWh: consumo real medido − kWh facturados
                ahorro_kwh_ef = ahorro_kwh
                if (kwh_real and kwh_real > kwh) and not ahorro_kwh_ef:
                    ahorro_kwh_ef = kwh_real - kwh
                ahorro_usd = (ahorro_ars / float(dolar_ef)) if ahorro_ars else 0.0
                if ahorro_usd or ahorro_kwh_ef:
                    saved = {
                        "fecha": fecha,
                        "start": inicio or "",
                        "end": fin or "",
                        "ahorro_kwh": round(ahorro_kwh_ef or 0.0, 2),
                        "ahorro_usd": round(ahorro_usd, 2),
                        "dolar": float(dolar_ef),
                        "nota": nota,
                    }
            bill = {
                "fecha": fecha,
                "start": inicio or "",
                "end": fin or "",
                "kwh_meter": round(kwh, 0),
                "total_ars": round(total, 0),
                "blended": round(blended, 2),
                "historico": True,
                "nota": nota,
            }
            item = {"bill": bill}
            if saved:
                item["saved"] = saved
            out.append(item)
        return out


def async_register_services(hass: HomeAssistant, coordinator: EpeCoordinator) -> None:
    """Da de alta los servicios del dominio con sus esquemas.

    Se llama una vez por entrada, desde `async_setup_entry`.
    """

    def _register(name: str, schema, func) -> None:
        async def _handler(call: ServiceCall):
            result = await func(call)
            if isinstance(result, dict):
                _LOGGER.info("epe_tarifa.%s → %s", name, result)
            return result  # P1: no descartar resultados

        hass.services.async_register(DOMAIN, name, _handler, schema=schema, supports_response=SupportsResponse.OPTIONAL)

    _register(
        "update_tariff",
        vol.Schema(
            {
                vol.Optional(CONF_MONTH): cv.string,
                vol.Optional(CONF_CUOTA): vol.Coerce(float),
                vol.Optional(CONF_P1): vol.Coerce(float),
                vol.Optional(CONF_P2): vol.Coerce(float),
                vol.Optional(CONF_P3): vol.Coerce(float),
                vol.Optional(CONF_LEY12692): vol.Coerce(float),
                vol.Optional(CONF_PCT_6604): vol.Coerce(float),
                vol.Optional(CONF_PCT_7797): vol.Coerce(float),
                vol.Optional(CONF_PCT_IVA): vol.Coerce(float),
                vol.Optional(CONF_CAP_BANDS): cv.ensure_list,
                vol.Optional("cap_bands_csv"): cv.string,
                vol.Optional(CONF_ZONA): cv.string,
                vol.Optional(CONF_SUBSIDIO): cv.boolean,
                vol.Optional(CONF_CARACTERISTICA): cv.string,
            }
        ),
        coordinator.svc_update_tariff,
    )
    _register(
        "set_period",
        vol.Schema(
            {
                vol.Optional(CONF_START): cv.string,
                vol.Optional(CONF_END): cv.string,
                vol.Optional("dias"): cv.positive_float,
                vol.Optional(CONF_KWH_METER): cv.positive_float,
                vol.Optional("trifasica_dia"): vol.All(vol.Coerce(float), vol.Range(min=0)),
                vol.Optional(CONF_TRAMOS): vol.Any(cv.string, list),
            }
        ),
        coordinator.svc_set_period,
    )
    _register(
        "simulate_bill",
        vol.Schema({vol.Required("kwh"): vol.Coerce(float)}),
        coordinator.svc_simulate_bill,
    )
    _register(
        "register_bill",
        vol.Schema(
            {
                vol.Required(CONF_START): cv.string,
                vol.Required(CONF_END): cv.string,
                vol.Optional(CONF_KWH_METER): vol.Any(vol.Coerce(float), None),
                vol.Required(CONF_TOTAL_ARS): vol.Coerce(float),
                vol.Optional("medidor_anterior"): vol.Any(vol.Coerce(float), None),
                vol.Optional("medidor_actual"): vol.Any(vol.Coerce(float), None),
                vol.Optional("total_sin_fv"): vol.Any(vol.Coerce(float), None),
                vol.Optional("basico"): vol.Any(vol.Coerce(float), None),
                vol.Optional("ley6604"): vol.Any(vol.Coerce(float), None),
                vol.Optional("ley7797"): vol.Any(vol.Coerce(float), None),
                vol.Optional("cap"): vol.Any(vol.Coerce(float), None),
                vol.Optional("iva"): vol.Any(vol.Coerce(float), None),
                vol.Optional("ley12692"): vol.Any(vol.Coerce(float), None),
            }
        ),
        coordinator.svc_register_bill,
    )
    _register(
        "add_purchase",
        vol.Schema(
            {
                vol.Optional(CONF_FECHA): cv.string,
                vol.Optional(CONF_PRODUCTO): cv.string,
                vol.Required(CONF_USD): vol.Coerce(float),
                vol.Required(CONF_ARS): vol.Coerce(float),
            }
        ),
        coordinator.svc_add_purchase,
    )
    _register(
        "add_saved_period",
        vol.Schema(
            {
                vol.Optional("fecha"): cv.string,
                vol.Optional(CONF_START): cv.string,
                vol.Optional(CONF_END): cv.string,
                vol.Required(CONF_AHORRO_KWH): vol.Coerce(float),
                vol.Required(CONF_AHORRO_USD): vol.Coerce(float),
                vol.Optional("dolar"): vol.Coerce(float),
                vol.Optional("nota"): cv.string,
            }
        ),
        coordinator.svc_add_saved_period,
    )
    _register(
        "remove_purchase",
        vol.Schema({vol.Required("index"): vol.Coerce(int)}),
        coordinator.svc_remove_purchase,
    )
    _register("update_dolar_now", vol.Schema({}), coordinator.svc_update_dolar)
    _register(
        "import_history_csv",
        vol.Schema(
            {
                vol.Optional(CONF_PATH): cv.string,
            }
        ),
        coordinator.svc_import_history_csv,
    )
    _register(
        "import_cut_month",
        vol.Schema(
            {
                vol.Required(CONF_PATH): cv.string,
                vol.Optional(CONF_MONTH): cv.string,
            }
        ),
        coordinator.svc_import_cut_month,
    )
    _register(
        "import_cut_from_url",
        vol.Schema(
            {
                vol.Required(CONF_FILE_HASH): cv.string,
                vol.Optional(CONF_API_KEY): cv.string,
                vol.Optional(CONF_MONTH): cv.string,
            }
        ),
        coordinator.svc_import_cut_from_url,
    )
    _register(
        "import_cut_latest",
        vol.Schema(
            {
                vol.Optional(CONF_API_KEY): cv.string,
                vol.Optional("force"): cv.boolean,
                vol.Optional("check"): cv.boolean,
            }
        ),
        coordinator.svc_import_cut_latest,
    )


def async_unregister_services(hass: HomeAssistant) -> None:
    """Da de baja los servicios del dominio (`async_unload_entry`)."""
    for service in (
        "update_tariff",
        "set_period",
        "register_bill",
        "add_purchase",
        "remove_purchase",
        "add_saved_period",
        "update_dolar_now",
        "import_history_csv",
        "import_cut_month",
        "import_cut_from_url",
        "import_cut_latest",
        "simulate_bill",
    ):
        if hass.services.has_service(DOMAIN, service):
            hass.services.async_remove(DOMAIN, service)

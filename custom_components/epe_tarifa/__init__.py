"""EPE Tarifa y Amortización — integración personalizada."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
from collections.abc import Mapping
from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_START, Platform
from homeassistant.core import Event, HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.issue_registry import IssueSeverity, async_create_issue, async_delete_issue
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from . import sensor  # noqa: F401
from .billing import (
    DIAS_MES,
    fancy_total,
    marginal_price,
    period_blocks,
    simulate_bill,
    tramo_from_cut,
    tramos_from_tariff,
)
from .const import (
    BLOCKS,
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
    CONF_SENSOR_EPE,
    CONF_SENSOR_HOME,
    CONF_START,
    CONF_SUBSIDIO,
    CONF_TOTAL_ARS,
    CONF_TRAMOS,
    CONF_USD,
    CONF_ZONA,
    CUT_API_KEY,
    CUT_DISCOVERY_KEYS,
    CUT_DOWNLOAD_URL,
    CUT_KEEP_MONTHS,
    CUT_PAGE_URL,
    CUT_STORE,
    DEFAULT_CARACTERISTICA,
    DEFAULT_CUT,
    DEFAULT_DOLAR,
    DEFAULT_PERIOD,
    DEFAULT_SUBSIDIO,
    DEFAULT_TARIFF,
    DEFAULT_ZONA,
    DOLAR_STORE,
    DOLAR_URL,
    DOMAIN,
    SENSOR_EPE,
    SENSOR_HOME,
    SENSORS,
    VERSION_STORAGE,
)
from .cut import cut_summary, latest_cut, parse_cut_list, parse_cut_pdf, select_row
from .statistics import publish_bimester_statistics

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR, Platform.NUMBER, Platform.BINARY_SENSOR]

# `fileHash` tal como lo embebe el HTML del sitio: sólo hex/guiones/_ (evita
# que un valor con `/` o `?` arme otra URL).
_FILE_HASH = re.compile(r"[A-Za-z0-9._-]{4,128}")

# `YYYY-MM` de un tramo declarado (mes real: 01–12).
_MES = re.compile(r"^\d{4}-(?:0[1-9]|1[0-2])$")

# El cálculo vive en `billing.py` (módulo puro, sin HA): `fancy_total()` y
# `simulate_bill()` se reexportan acá por compatibilidad con los imports viejos.
__all__ = [
    "EpeCoordinator",
    "EpeStore",
    "fancy_total",
    "simulate_bill",
]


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


class EpeCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Estado en memoria + actualización de sensores + servicios."""

    def __init__(self, hass: HomeAssistant, options: Mapping[str, Any] | None = None) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=None)
        # Source sensors from the entry options; empty/absent options keep the
        # historical defaults, so existing installs behave identically (no migration).
        opts = dict(options or {})
        self.sensor_epe = opts.get(CONF_SENSOR_EPE, SENSOR_EPE)
        self.sensor_home = opts.get(CONF_SENSOR_HOME, SENSOR_HOME)
        self.values: dict[str, Any] = {}
        self.attrs: dict[str, Any] = {}
        self._lock = asyncio.Lock()
        self._again = False
        self._unsub_interval = None
        self._unsub_state = None
        self.tariff = EpeStore(hass, "epe_tarifa.tariff", dict(DEFAULT_TARIFF))
        self.period = EpeStore(hass, "epe_tarifa.period", dict(DEFAULT_PERIOD))
        self.bills = EpeStore(hass, "epe_tarifa.bills", {"list": []})
        self.ledger = EpeStore(hass, "epe_tarifa.ledger", {"list": []})
        self.savings = EpeStore(hass, "epe_tarifa.savings", {"list": []})
        self.dolar = EpeStore(hass, DOLAR_STORE, dict(DEFAULT_DOLAR))
        # Fase 8a: el CUT importado vive en su propio documento y no toca la
        # tarifa vigente (el cálculo con estas filas es la Fase 8b).
        self.cut = EpeStore(hass, CUT_STORE, dict(DEFAULT_CUT))

    # ------------------------------------------------------------------ setup

    async def async_load(self) -> None:
        for store in (self.tariff, self.period, self.bills, self.ledger, self.savings, self.dolar, self.cut):
            await store.async_load()
        await self.async_recompute()

    async def async_start(self) -> None:
        self._unsub_interval = async_track_time_interval(self.hass, self._on_interval, dt.timedelta(hours=2))
        self._unsub_state = async_track_state_change_event(
            self.hass, [self.sensor_epe, self.sensor_home], self._on_state_change
        )
        await self.async_refresh_dolar()

    async def async_stop(self) -> None:
        if self._unsub_interval:
            self._unsub_interval()
        if self._unsub_state:
            self._unsub_state()

    async def _on_interval(self, _now: dt.datetime) -> None:
        await self.async_refresh_dolar()

    async def _on_state_change(self, _event: Event) -> None:
        await self.hass.async_create_task(self.async_recompute())

    def _notify(self, ok: bool = True) -> None:
        # P2/P5: Coordinated entities se actualizan vía listeners y available = last_update_success
        self.last_update_success = ok
        if ok:
            self.async_set_updated_data(dict(self.values))
        else:
            self.async_update_listeners()

    def _set_repair(self, issue_id: str, active: bool, translation_key: str, placeholders: dict | None = None) -> None:
        # P11: Repairs no bloquean; señalar problemas recuperables. _parse_cut_pdf corre en executor.
        def _apply() -> None:
            if active:
                async_create_issue(
                    self.hass,
                    DOMAIN,
                    issue_id,
                    is_fixable=False,
                    severity=IssueSeverity.ERROR,
                    translation_key=translation_key,
                    translation_placeholders=placeholders or {},
                )
            else:
                async_delete_issue(self.hass, DOMAIN, issue_id)

        self.hass.loop.call_soon_threadsafe(_apply)

    # ------------------------------------------------------------------ dólar

    async def async_refresh_dolar(self, force: bool = False) -> bool:
        # solo consultar la API dentro de la ventana de mercado 08:00–16:00 local,
        # salvo que se fuerce manualmente
        if not force:
            local = dt_util.now().astimezone(dt_util.get_time_zone(self.hass.config.time_zone))
            if not (8 <= local.hour < 16):
                return False
        try:
            session = async_get_clientsession(self.hass)
            timeout = aiohttp.ClientTimeout(total=20)  # P6
            async with session.get(DOLAR_URL, timeout=timeout) as resp:
                resp.raise_for_status()  # P6
                data = await resp.json()
            # P6: no silenciar con or 0; datos inválidos -> error, conservar stale + Repairs
            self.dolar._data["compra"] = float(data["compra"])
            self.dolar._data["venta"] = float(data["venta"])
            self.dolar._data["updated"] = data.get("fechaActualizacion")
            await self.dolar.async_save(self.dolar._data)
            await self.async_recompute()  # B6
            self._set_repair("dolar", False, "dolar_unavailable")
            return True
        except (
            aiohttp.ClientError,
            TimeoutError,
            HomeAssistantError,
            KeyError,
            TypeError,
            ValueError,
        ) as exc:  # P6: no `except Exception`
            _LOGGER.warning("epe_tarifa: dólar no actualizable (%s)", exc)
            self._set_repair("dolar", True, "dolar_unavailable", {"error": str(exc)})  # P11
            return False

    # ------------------------------------------------------------------ stats

    async def _sum_period(self, entity: str, start: dt.datetime, end: dt.datetime) -> float:
        """Consumo de un contador dentro de la ventana.

        Estrategia:
        1. Estadísticas de largo plazo (retención permanente, no las toca el purge
           del recorder): la serie 'sum' de un medidor es acumulada → el consumo de
           la ventana = último − primero.
        2. Historial de estados (máx por día local), solo como respaldo: cubre
           únicamente la ventana retenida por el recorder (purge_keep_days).

        El orden importa: el historial devuelve datos PARCIALES (y > 0) cuando la
        ventana excede la retención, y eso cortaba el fallback dejando el consumo
        subestimado.
        """
        total = await self._sum_period_stats(entity, start, end)
        if total > 0:
            return total
        return await self._sum_period_hist(entity, start, end)

    async def _sum_period_hist(self, entity: str, start: dt.datetime, end: dt.datetime) -> float:
        try:
            from homeassistant.components.recorder import get_instance, history
        except Exception:  # noqa: BLE001
            return 0.0
        try:
            inst = get_instance(self.hass)
            rows = await inst.async_add_executor_job(
                history.get_significant_states,
                self.hass,
                start,
                end,
                [entity],
                None,  # filters → None
                False,  # include_start_time_state
                True,  # significant_changes_only
                True,  # minimal_response
                True,  # no_attributes
                False,  # compressed_state_format
            )
            states = rows.get(entity, [])
            if not states:
                return 0.0
            local = dt_util.get_time_zone(self.hass.config.time_zone)
            by_day: dict[str, float] = {}
            for st in states:
                if isinstance(st, dict):
                    val = float(st.get("state")) if st.get("state") not in (None, "", "unknown", "unavailable") else 0.0
                    ts = st.get("last_updated") or st.get("lu") or st.get("last_changed")
                else:
                    val = float(st.state) if st.state not in (None, "", "unknown", "unavailable") else 0.0
                    ts = st.last_updated
                if ts is None:
                    continue
                if isinstance(ts, str):
                    ts = dt_util.parse_datetime(ts)
                if ts is None:
                    continue
                day = ts.astimezone(local).strftime("%Y-%m-%d")
                by_day[day] = max(by_day.get(day, 0.0), val)
            return sum(by_day.values())
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("epe_tarifa: fallo historial %s (%s)", entity, exc)
            return 0.0

    async def _sum_period_stats(self, entity: str, start: dt.datetime, end: dt.datetime) -> float:
        try:
            from homeassistant.components.recorder import get_instance
            from homeassistant.components.recorder.statistics import statistics_during_period
        except Exception:  # noqa: BLE001
            return 0.0
        try:
            inst = get_instance(self.hass)
            # statistics_during_period es síncrona → se ejecuta en el executor del recorder
            res = await inst.async_add_executor_job(
                statistics_during_period, self.hass, start, end, {entity}, "day", None, {"sum"}
            )
            valid = [float(r["sum"]) for r in res.get(entity, []) if isinstance(r.get("sum"), (int, float))]
            if valid:
                return max(valid) - min(valid)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("epe_tarifa: fallo estadísticas %s → 0 (%s)", entity, exc)
        return 0.0

    # ------------------------------------------------------------- tramos CUT

    @property
    def zona(self) -> str:
        """Zona tarifaria del suministro (la fila del CUT se busca por acá)."""
        return str(self.tariff._data.get(CONF_ZONA) or DEFAULT_ZONA)

    @property
    def subsidio(self) -> bool:
        valor = self.tariff._data.get(CONF_SUBSIDIO)
        return DEFAULT_SUBSIDIO if valor is None else bool(valor)

    @property
    def caracteristica(self) -> str:
        return str(self.tariff._data.get(CONF_CARACTERISTICA) or DEFAULT_CARACTERISTICA)

    def _cut_doc(self, month: str | None = None) -> dict | None:
        """CUT guardado para `month` (o el último importado si no se pide uno)."""
        cut = self.cut._data
        months = cut.get("months") or {}
        if month:
            doc = months.get(str(month))
            if isinstance(doc, dict) and doc.get("rows"):
                return doc
            if str(cut.get("month") or "") == str(month) and cut.get("rows"):
                return cut
            return None
        return cut if cut.get("rows") else None

    def _cut_tramo(self, month: str | None, dias: float) -> dict | None:
        """Tramo con la fila del CUT de `month` para el suministro configurado."""
        doc = self._cut_doc(month)
        if not doc:
            return None
        row = select_row(
            doc,
            zona=self.zona,
            subsidio=self.subsidio,
            caracteristica=self.caracteristica,
        )
        if not row:
            _LOGGER.warning(
                "epe_tarifa: el CUT %s no tiene fila para zona=%s subsidio=%s caracteristica=%s",
                doc.get("month"),
                self.zona,
                self.subsidio,
                self.caracteristica,
            )
            return None
        return tramo_from_cut(doc, row, dias, month)

    def tramos(self, dias: float | None = None) -> list[dict]:
        """Tramos de CUT del período, en orden cronológico.

        1. Los que declara la factura en `period.tramos` (mes + días), con la
           fila que salga del CUT de ese mes.
        2. Si no hay tramos declarados, un único tramo con el último CUT
           importado y los días del período.
        3. Sin CUT importado (o sin fila para el suministro), la tarifa plana
           vigente: el cálculo nunca se queda sin tabla.
        """
        period = self.period._data
        dias = float(dias) if dias else float(period.get("dias") or 60)
        declarados = period.get(CONF_TRAMOS) or []
        armados: list[dict] = []
        for item in declarados:
            if not isinstance(item, Mapping):
                continue
            dias_tramo = float(item.get("dias") or 0)
            if dias_tramo <= 0:
                continue
            month = str(item.get("month") or "") or None
            row = item.get("row")
            if isinstance(row, Mapping) and row.get("blocks"):
                # Snapshot guardado con el período: manda sobre el store.
                armados.append(
                    {
                        "month": month or "",
                        "dias": dias_tramo,
                        "codigo": row.get("codigo"),
                        "row": dict(row),
                        "cap_bands": list(item.get("cap_bands") or []),
                        "taxes": dict(item.get("taxes") or {}),
                        "subsidio": row.get("subsidio"),
                        "fuente": "period",
                    }
                )
                continue
            tramo = self._cut_tramo(month, dias_tramo)
            if tramo is None:
                _LOGGER.debug("epe_tarifa: sin CUT para el tramo %s; se usa la tarifa plana", month)
                tramo = tramos_from_tariff(self.tariff._data, dias_tramo / DIAS_MES)[0]
                tramo["month"] = month or ""
            armados.append(tramo)
        if armados:
            return armados
        tramo = self._cut_tramo(None, dias)
        if tramo is not None:
            return [tramo]
        return tramos_from_tariff(self.tariff._data, dias / DIAS_MES)

    @staticmethod
    def _parse_tramos(value: Any) -> list[dict]:
        """Normaliza el campo `tramos` de `set_period`.

        Acepta una lista de dicts (`{month, dias}`), una lista de strings o un
        texto con una línea por tramo: `2026-08;11`.
        """
        if isinstance(value, str):
            value = [line for line in value.replace(",", "\n").splitlines() if line.strip()]
        out: list[dict] = []
        for item in value or []:
            month: str | None = None
            dias = 0.0
            if isinstance(item, Mapping):
                month = str(item.get("month") or "").strip() or None
                try:
                    dias = float(item.get("dias") or 0)
                except (TypeError, ValueError) as exc:
                    raise HomeAssistantError(f"tramo con días inválidos: {item!r}") from exc
            elif isinstance(item, str):
                partes = [p.strip() for p in item.replace(":", ";").split(";")]
                if len(partes) < 2:
                    raise HomeAssistantError(f"tramo inválido: {item!r} (formato `YYYY-MM;dias`)")
                month = partes[0] or None
                try:
                    dias = float(partes[1].replace(",", "."))
                except ValueError as exc:
                    raise HomeAssistantError(f"tramo con días inválidos: {item!r}") from exc
            else:
                raise HomeAssistantError(f"tramo inválido: {item!r}")
            if month and not _MES.match(month):
                raise HomeAssistantError(f"mes inválido en el tramo: {month!r} (formato `YYYY-MM`)")
            if dias <= 0:
                raise HomeAssistantError(f"tramo sin días: {item!r}")
            out.append({"month": month, "dias": dias})
        return out

    def _window(self, period: dict) -> tuple[dt.datetime, dt.datetime]:
        local = dt_util.get_time_zone(self.hass.config.time_zone)
        start = dt.datetime.strptime(str(period.get("start", "")), "%Y-%m-%d").replace(tzinfo=local)
        end = dt.datetime.strptime(str(period.get("end", "")), "%Y-%m-%d").replace(tzinfo=local)
        end = end + dt.timedelta(days=1)
        return start.astimezone(dt_util.UTC), end.astimezone(dt_util.UTC)

    # ------------------------------------------------------------------ compute

    def publish_bill_statistics(self) -> None:
        """Publica las series por bimestre facturado (Fase 7, sin tocar entidades)."""
        publish_bimester_statistics(self.hass, self.bills._data.get("list", []))

    async def async_recompute(self) -> None:
        # B10: triggers concurrentes no se descartan; re-ejecutar al soltar el lock
        if self._lock.locked():
            self._again = True
            return
        ok = True
        async with self._lock:
            while True:
                try:
                    await self._compute()
                    ok = True  # P5
                    self._set_repair("recompute", False, "recompute_failed")  # P11
                except Exception as exc:
                    _LOGGER.exception("epe_tarifa: recompute falló")
                    ok = False  # P5
                    self._set_repair("recompute", True, "recompute_failed", {"error": str(exc)})  # P11
                if not self._again:
                    break
                self._again = False
        self._notify(ok)

    @staticmethod
    def _state_float(entity) -> float:
        # B9: no reventar si la fuente está unknown/unavailable/vacía/no numérica
        if entity is None:
            return 0.0
        state = getattr(entity, "state", None)
        if state in (None, "", "unknown", "unavailable"):
            return 0.0
        try:
            return float(state)
        except (TypeError, ValueError):
            return 0.0

    async def _compute(self) -> None:
        tariff = self.tariff._data
        period = self.period._data
        try:
            dias = float(period.get("dias", 60))
        except (TypeError, ValueError):
            dias = 60.0
        meses = dias / 30.0

        values: dict[str, Any] = {k: 0.0 for k, *_ in SENSORS}
        attrs: dict[str, Any] = {}

        # Última factura registrada → fuente del dato real de la trifásica.
        # La trifásica solo se conoce al cierre del período: kwh_factura − kwh_red.
        bills_list = self.bills._data.get("list", [])
        last_bill = bills_list[-1] if bills_list else {}
        # B7: usar period.* como fallback; kwh_meter/trifasica_dia ya no son no-op
        kwh_factura = float(last_bill.get("kwh_meter") or period.get("kwh_meter") or 0)
        trifasica = float(last_bill.get("kwh_trifasica", 0) or 0)
        if not trifasica:
            trifasica = float(period.get("trifasica_dia", 0) or 0) * dias
        trifasica_dia = trifasica / dias if (trifasica > 0 and dias > 0) else 0.0

        kwh_epe_bill = kwh_home_bill = 0.0
        if period.get("start") and period.get("end"):
            w_s, w_e = self._window(period)
            kwh_epe_bill = await self._sum_period(self.sensor_epe, w_s, w_e)
            kwh_home_bill = await self._sum_period(self.sensor_home, w_s, w_e)

        now = dt_util.utcnow()

        # Período EN CURSO y período CERRADO sin facturar.
        #
        # `period.end` es el último cierre REAL conocido (la última factura registrada).
        # Los bimestres siguientes se cierran con la regla histórica de EPE (+60 días;
        # si cae sábado/domingo → lunes hábil). Cuando el cierre estimado vence, el
        # bimestre se da por cerrado y ARRANCA el siguiente aunque la factura no haya
        # llegado: la ventana nunca se congela.
        #
        # - `kwh_cerrado`    = consumo medido del último bimestre cerrado sin facturar
        #                      (= lo que va a facturar EPE cuando llegue el papel).
        # - `kwh_epe_actual` = consumo medido del bimestre en curso, hasta hoy.
        # Los dos se suman sin solape ni hueco: cerrado = [cierre anterior, corte),
        # abierto = [corte, ahora).
        kwh_epe_actual = 0.0
        kwh_cerrado = 0.0
        dias_transcurridos = 0
        dias_para_cierre = None
        cierre_efectivo = period.get("end")
        cierre_pendiente = None
        inicio_actual = None
        fin_actual = None
        if cierre_efectivo:
            local = dt_util.get_time_zone(self.hass.config.time_zone)
            corte = dt.datetime.strptime(str(cierre_efectivo), "%Y-%m-%d").replace(tzinfo=local)
            hoy = now.astimezone(local)
            # Avanzar hasta el bimestre que contiene a hoy. Cada vuelta cierra el
            # anterior con la regla estimada.
            # shortcut: si se acumulan varios bimestres sin facturar solo se informa
            # el último cerrado, no la suma de todos.
            while True:
                fin = corte + dt.timedelta(days=60)
                while fin.weekday() >= 5:  # sábado o domingo → lunes hábil
                    fin += dt.timedelta(days=1)
                if fin.date() > hoy.date():
                    break
                cierre_pendiente = fin
                kwh_cerrado = await self._sum_period(
                    self.sensor_epe, corte.astimezone(dt_util.UTC), fin.astimezone(dt_util.UTC)
                )
                corte = fin
            inicio_actual = corte.astimezone(dt_util.UTC)
            fin_actual = fin
            kwh_epe_actual = await self._sum_period(self.sensor_epe, inicio_actual, now)
            dias_transcurridos = max((now - inicio_actual).days, 1)
            dias_para_cierre = (fin.date() - hoy.date()).days

        # Proyección: si hay un bimestre cerrado sin facturar, ese total medido ES lo
        # que va a facturar EPE. Si no, se proyecta el bimestre en curso con el
        # promedio diario × días del período.
        if kwh_cerrado > 0:
            kwh_red_proj = kwh_cerrado
        elif dias_transcurridos:
            kwh_red_proj = (kwh_epe_actual / dias_transcurridos) * dias
        else:
            kwh_red_proj = 0.0
        # Fase 8b: el cálculo usa las filas del CUT de cada tramo del período.
        tramos = self.tramos(dias)
        proyectado = fancy_total(kwh_red_proj, tramos)

        # Tope de consumo diario para no pasar cada banda en el bimestre en curso.
        # Los topes salen de los bloques del período (los del CUT, prorrateados).
        promedio_dia_actual = kwh_epe_actual / dias_transcurridos if dias_transcurridos else 0.0
        dias_restantes = dias_para_cierre if (dias_para_cierre or 0) > 0 else 0
        topes = [float(e["hasta"]) for e in period_blocks(tramos, kwh_red_proj / meses if meses else 0.0) if e["hasta"]]
        tope_b1 = topes[0] if topes else float(BLOCKS)
        tope_b2 = topes[1] if len(topes) > 1 else tope_b1 * 2
        if dias_restantes:
            max_dia_b1 = max(tope_b1 - kwh_epe_actual, 0.0) / dias_restantes
            max_dia_b2 = max(tope_b2 - kwh_epe_actual, 0.0) / dias_restantes
        else:
            max_dia_b1 = max_dia_b2 = 0.0

        epe_state = self.hass.states.get(self.sensor_epe)
        home_state = self.hass.states.get(self.sensor_home)
        epe_diario = self._state_float(epe_state)
        home_diario = self._state_float(home_state)

        blended = proyectado["total"] / kwh_red_proj if kwh_red_proj > 0 else 0.0

        # Marginal: el precio del próximo kWh en el bloque donde cae la proyección.
        impuestos = dict(tramos[-1].get("taxes") or {}) if tramos else {}
        marginal_puro = marginal_price(kwh_red_proj, tramos) or float(tariff.get("p3", 0))
        marginal_fiscal = (
            marginal_puro
            * (
                1
                + (
                    float(impuestos.get("pct_6604", tariff.get("pct_6604", 0)))
                    + float(impuestos.get("pct_7797", tariff.get("pct_7797", 0)))
                )
                / 100
            )
            * (1 + float(impuestos.get("pct_iva", tariff.get("pct_iva", 0))) / 100)
        )

        values["kwh_red_periodo_anterior"] = round(kwh_epe_bill, 2)
        values["kwh_red_periodo_actual"] = round(kwh_epe_actual, 2)
        values["kwh_home_periodo"] = round(kwh_home_bill, 2)
        values["kwh_trifasica_periodo"] = round(trifasica, 2)
        values["kwh_trifasica_dia"] = round(trifasica_dia, 3)
        values["kwh_red_dia_estimado"] = round(epe_diario, 2)
        values["kwh_red_proyectado"] = round(kwh_red_proj, 2)
        values["kwh_promedio_dia_actual"] = round(promedio_dia_actual, 2)
        values["kwh_max_dia_banda1"] = round(max_dia_b1, 2)
        values["kwh_max_dia_banda2"] = round(max_dia_b2, 2)
        values["blended"] = round(blended, 2)
        values["total_proyectado_periodo"] = proyectado["total"]
        values["costo_epe_dia"] = round(epe_diario * blended, 0)
        values["costo_ahorro_dia"] = round(max(home_diario - epe_diario, 0) * blended, 0)
        values["costo_consumo_dia"] = round(home_diario * blended, 0)
        values["marginal_puro"] = round(marginal_puro, 2)
        values["marginal_fiscal"] = round(marginal_fiscal, 2)
        values["kwh_factura_meter"] = round(kwh_factura, 0)
        attrs["tariff_month"] = tariff.get("month")
        attrs["tariff"] = tariff

        # Fase 8a: diagnóstico del CUT importado (sin las filas completas, que
        # no entran en los atributos de una entidad).
        cut = self.cut._data
        cut_rows = cut.get("rows") or {}
        attrs["cut_month"] = cut.get("month")
        attrs["cut_rows"] = len(cut_rows)
        attrs["cut_codigos"] = sorted(cut_rows)
        attrs["cut_cap_bands"] = len(cut.get("cap_bands") or [])
        attrs["cut_imported"] = cut.get("imported")
        attrs["cut_file_hash"] = cut.get("file_hash")
        attrs["cut_months"] = sorted(cut.get("months") or {})
        # Fase 9: lo último que se vio publicado en la página de la EPE.
        attrs["cut_available_month"] = cut.get("available_month")
        attrs["cut_available_checked"] = cut.get("available_checked")
        attrs["cut_zona"] = self.zona
        attrs["cut_subsidio"] = self.subsidio
        # Tramos usados en el cálculo (sin las filas completas: no entran en los
        # atributos de una entidad).
        attrs["cut_tramos"] = [
            {
                "month": t.get("month"),
                "dias": t.get("dias"),
                "codigo": t.get("codigo"),
                "fuente": t.get("fuente"),
            }
            for t in tramos
        ]
        attrs["detalle_proyectado"] = proyectado

        total_factura = 0.0
        desvio = 0.0
        if last_bill:
            total_factura = float(last_bill.get("total_ars", 0))
            proy_raw = last_bill.get("proyectado")
            # B5: sin proyectado no inventar desvío=100%
            if total_factura and proy_raw:
                proy = float(proy_raw)
                desvio = (total_factura - proy) / total_factura * 100
        values["total_factura_periodo"] = round(total_factura, 0)
        values["desvio_pct"] = round(desvio, 2)

        values["dolar_oficial"] = self.dolar._data.get("venta")  # P6: no or 0; unknown si no hay
        attrs["dolar_compra"] = self.dolar._data.get("compra")
        attrs["dolar_updated"] = self.dolar._data.get("updated")

        inv_usd = sum(float(x.get("usd", 0) or 0) for x in self.ledger._data.get("list", []))
        inv_ars = sum(float(x.get("ars", 0) or 0) for x in self.ledger._data.get("list", []))
        ahorros = [float(x.get("ahorro_usd", 0) or 0) for x in self.savings._data.get("list", [])]
        ahorro_usd = sum(ahorros)
        values["inversion_total_usd"] = round(inv_usd, 2)
        values["inversion_total_ars"] = round(inv_ars, 0)
        values["ahorro_acumulado_usd"] = round(ahorro_usd, 2)
        values["amortizacion_pct"] = round(ahorro_usd / inv_usd * 100, 2) if inv_usd > 0 else 0.0
        values["meses_restantes"] = 0.0
        if inv_usd > 0 and ahorros:
            faltante = inv_usd - ahorro_usd
            # P9: ahorro mensual por (end-start+1); no asumir bimestral /2
            savings_list = self.savings._data.get("list", [])
            meses_items = [float(s.get("ahorro_usd", 0) or 0) * 30.0 / self._bill_dias(s) for s in savings_list]
            medio_mes = sum(meses_items) / len(meses_items) if meses_items else 0.0
            if faltante > 0 and medio_mes > 0:
                values["meses_restantes"] = round(faltante / medio_mes, 1)
        values["ledger_count"] = len(self.ledger._data.get("list", []))
        attrs["bills"] = self.bills._data.get("list", [])
        attrs["ledger"] = self.ledger._data.get("list", [])
        attrs["savings"] = self.savings._data.get("list", [])

        # Períodos: `efectivo` es el último cierre real (última factura registrada);
        # `pendiente` el cierre estimado del bimestre que cerró sin factura (si lo
        # hay); `periodo_actual_*` la ventana del bimestre en curso.
        attrs["cierre_efectivo"] = cierre_efectivo
        attrs["cierre_pendiente"] = cierre_pendiente.strftime("%Y-%m-%d") if cierre_pendiente else None
        attrs["factura_pendiente"] = cierre_pendiente is not None
        attrs["periodo_actual_inicio"] = dt_util.as_local(inicio_actual).strftime("%Y-%m-%d") if inicio_actual else None
        attrs["periodo_actual_cierre"] = fin_actual.strftime("%Y-%m-%d") if fin_actual else None
        attrs["dias_restantes_periodo"] = dias_para_cierre

        # Desglose 1:1 de la última factura como lista {concepto, monto} para
        # tablas flex-table ("Concepto | Monto").
        _CONCEPTOS = [
            ("basico", "Básico (cuota + bloques)"),
            ("ley6604", "Ley 6604"),
            ("ley7797", "Ley 7797"),
            ("cap", "CAP"),
            ("iva", "IVA"),
            ("ley12692", "Ley 12692"),
        ]
        detalle_lista = []
        if last_bill:
            d = last_bill.get("detalle") or {}
            for key, label in _CONCEPTOS:
                if key in d:
                    detalle_lista.append({"concepto": label, "monto": float(d.get(key, 0) or 0)})
        attrs["detalle_ultima"] = detalle_lista

        self.values = values
        self.attrs = attrs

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

    async def svc_import_cut_month(self, call: ServiceCall) -> dict:
        path = str(call.data[CONF_PATH])
        month = call.data.get(CONF_MONTH)
        extracted = await self.hass.async_add_executor_job(self._parse_cut_pdf, path, month)
        await self.tariff.async_save(dict(self.tariff._data))  # B3: no async_create_task
        await self.async_recompute()  # B3: refrescar sensores
        return extracted

    def _parse_cut_pdf(self, path: str, month: str | None) -> dict:
        """Parseo best-effort del Cuadro Tarifario (PDF)."""
        try:
            from pdfminer.high_level import extract_text
        except ImportError as exc:
            self._set_repair("pdfminer", True, "pdfminer_missing", {"error": str(exc)})  # P11
            raise HomeAssistantError("pdfminer.six no instalado") from exc
        try:
            text = extract_text(path)
        except Exception as exc:
            self._set_repair("cut_pdf", True, "cut_pdf_failed", {"path": path, "error": str(exc)})  # P11
            raise HomeAssistantError(f"No se pudo leer el PDF del CUT: {exc}") from exc
        self._set_repair("pdfminer", False, "pdfminer_missing")
        self._set_repair("cut_pdf", False, "cut_pdf_failed")
        tariff = dict(self.tariff._data)

        def _num(pattern: str, default: float | None = None) -> float | None:
            m = re.search(pattern, text, re.IGNORECASE)
            if not m:
                return default
            raw = (m.group(1) or (m.group(2) if len(m.groups()) > 1 else None) or "").strip().strip(".,")  # B3
            if not any(ch.isdigit() for ch in raw):
                return default
            try:
                return float(raw.replace(".", "").replace(",", "."))
            except ValueError:
                return default

        num = r"(\d[\d.,]*\d|\d)"  # no `[\d.,]+` junk; no capturar 300/150
        cuota = _num(r"Cuota de Servicio.*?" + num)
        p1 = _num(r"Primeros 150.*?" + num)
        p2 = _num(r"Siguientes 150.*?" + num)
        # B3: no capturar el "300/150" de "Excedente de 300/150 kWh"; group(1) or group(2)
        p3 = _num(r"Excedente(?:\s+de\s+\d+\s*kWh)?[\s\S]*?" + num)
        ley = _num(r"Ley 12692.*?" + num)

        bands = []
        for m in re.finditer(r"(\d{1,3})\s*[–-]?\s*(\d{1,4})\s*kWh.*?([\d.,]{4,})", text, re.IGNORECASE):
            try:
                hasta = int(m.group(2))
                valor = float(m.group(3).replace(".", "").replace(",", "."))
            except ValueError:
                continue
            if 0 < hasta <= 5000:
                bands.append({"hasta": hasta, "valor": valor})

        extracted = {
            "cuota_servicio": cuota,
            "p1": p1,
            "p2": p2,
            "p3": p3,
            "cap_bands": bands if len(bands) > 1 else None,
            "ley12692": ley,
            "fuente": path,
        }
        if month:
            tariff["month"] = str(month)
        for key, val in extracted.items():
            if val is not None and key not in ("fuente",):
                tariff[key] = val
        self.tariff._data = tariff
        return extracted

    # --------------------------------------------------------------- CUT (8a)

    async def svc_import_cut_from_url(self, call: ServiceCall) -> dict:
        """Descarga el PDF del CUT por `file_hash`, lo parsea y lo guarda aparte.

        No toca la tarifa vigente: la Fase 8a sólo deja el cuadro disponible en
        el store `epe_tarifa.cut` (y en los atributos de diagnóstico).
        """
        file_hash = str(call.data[CONF_FILE_HASH]).strip()
        if not _FILE_HASH.fullmatch(file_hash):
            raise HomeAssistantError(f"file_hash inválido: {file_hash!r}")
        api_key = str(call.data.get(CONF_API_KEY) or CUT_API_KEY)
        parsed = await self._import_cut(file_hash, api_key, call.data.get(CONF_MONTH))
        return cut_summary(parsed)

    async def _save_cut(self, parsed: dict) -> dict:
        """Guarda el CUT nuevo archivando los meses y sin perder lo publicado."""
        parsed["months"] = self._archive_cut(parsed)
        for key in CUT_DISCOVERY_KEYS:
            if key not in parsed and key in self.cut._data:
                parsed[key] = self.cut._data[key]
        await self.cut.async_save(parsed)
        return parsed

    def _archive_cut(self, parsed: dict, keep: int = CUT_KEEP_MONTHS) -> dict:
        """Archiva el CUT por mes: un bimestre cruza hasta tres cuadros (8b)."""
        months = dict(self.cut._data.get("months") or {})
        month = str(parsed.get("month") or "")
        if month and parsed.get("rows"):
            months[month] = {
                key: parsed.get(key)
                for key in ("month", "vigencia", "rows", "cap_bands", "taxes", "file_hash", "source", "imported")
            }
        for viejo in sorted(months)[: max(len(months) - keep, 0)]:
            months.pop(viejo, None)
        return months

    async def svc_import_cut_latest(self, call: ServiceCall) -> dict:
        """Descubre el CUT publicado y lo importa si es nuevo (Fase 9).

        Lee la página de la EPE, se queda con el residencial más reciente y lo
        baja con el mismo camino que `import_cut_from_url`. Es idempotente: si
        el cuadro de ese mes ya está guardado con ese mismo `fileHash`, no
        descarga nada y responde `imported: false`. Con `check: true` sólo
        consulta qué hay publicado (tampoco descarga).
        """
        api_key = str(call.data.get(CONF_API_KEY) or CUT_API_KEY)
        force = bool(call.data.get("force", False))
        solo_consultar = bool(call.data.get("check", False))

        items = await self._discover_cut()
        latest = latest_cut(items)
        if latest is None:
            self._set_repair("cut_list", True, "cut_list_empty", {"source": CUT_PAGE_URL})  # P11
            raise HomeAssistantError(
                f"No se reconoció ningún CUT residencial en {CUT_PAGE_URL} "
                f"({len(items)} archivos leídos); revisá si cambió la página"
            )
        self._set_repair("cut_list", False, "cut_list_empty")

        month = str(latest["month"])
        file_hash = str(latest["file_hash"])
        respuesta = {
            "imported": False,
            "month": month,
            "file_name": latest.get("file_name"),
            "file_hash": file_hash,
            "title": latest.get("title"),
            "available": [item["month"] for item in items if item.get("month")],
            "stored_month": self.cut._data.get("month"),
        }
        if solo_consultar:
            respuesta["reason"] = "check: sólo se consultó lo publicado"
            return respuesta

        if not force and self._cut_ya_importado(month, file_hash):
            respuesta["reason"] = f"el CUT de {month} ya está importado"
            return respuesta

        parsed = await self._import_cut(file_hash, api_key, month)
        respuesta["imported"] = True
        respuesta["stored_month"] = parsed.get("month")
        respuesta["cut"] = cut_summary(parsed)
        return respuesta

    def _cut_ya_importado(self, month: str, file_hash: str) -> bool:
        """Si ese mes ya está guardado con ese mismo archivo (mismo `fileHash`)."""
        cut = self.cut._data
        guardado = (cut.get("months") or {}).get(month)
        if guardado is None and str(cut.get("month") or "") == month:
            guardado = cut
        return bool(guardado) and str(guardado.get("file_hash") or "") == file_hash

    async def _discover_cut(self) -> list[dict]:
        """Lista de CUT residenciales publicados, con lo encontrado guardado."""
        html = await self._download_cut_page(CUT_PAGE_URL)
        items = parse_cut_list(html)
        cut = dict(self.cut._data)
        cut["available"] = items
        cut["available_month"] = (latest_cut(items) or {}).get("month")
        cut["available_checked"] = dt_util.utcnow().isoformat()
        await self.cut.async_save(cut)
        await self.async_recompute()  # refresca cut_available_month
        return items

    async def _download_cut_page(self, url: str) -> str:
        """GET del HTML del listado; errores como HomeAssistantError + Repairs."""
        try:
            session = async_get_clientsession(self.hass)
            timeout = aiohttp.ClientTimeout(total=30)
            async with session.get(url, timeout=timeout) as resp:
                resp.raise_for_status()
                data = await resp.read()
        except (aiohttp.ClientError, TimeoutError) as exc:
            self._set_repair("cut_page", True, "cut_page_failed", {"error": str(exc)})  # P11
            raise HomeAssistantError(f"No se pudo leer la página del CUT: {exc}") from exc
        self._set_repair("cut_page", False, "cut_page_failed")
        # La página declara utf-8; si viniera roto, mejor texto con reemplazos
        # que una excepción de decodificación.
        return data.decode("utf-8", "replace")

    async def _import_cut(self, file_hash: str, api_key: str, month: str | None = None) -> dict:
        """Descarga, parsea y guarda el CUT de `file_hash` (camino común)."""
        url = CUT_DOWNLOAD_URL.format(file_hash=file_hash)
        data = await self._download_cut(url, api_key)
        # pdfminer bloquea: parsear en el executor, nunca en el event loop.
        parsed = await self.hass.async_add_executor_job(parse_cut_pdf, data)
        if month:
            parsed["month"] = str(month)
        parsed.update(
            {
                "file_hash": file_hash,
                "source": url,
                "imported": dt_util.utcnow().isoformat(),
                "bytes": len(data),
            }
        )
        await self._save_cut(parsed)
        empty = not parsed.get("rows")
        self._set_repair("cut_parse", empty, "cut_parse_empty", {"source": url})  # P11
        if empty:
            _LOGGER.warning("epe_tarifa: el CUT descargado no tiene filas reconocibles (%s)", url)
        await self.async_recompute()  # refresca los atributos de diagnóstico
        return parsed

    async def _download_cut(self, url: str, api_key: str) -> bytes:
        """GET del PDF con la x-api-key del sitio; errores como HomeAssistantError."""
        try:
            session = async_get_clientsession(self.hass)
            timeout = aiohttp.ClientTimeout(total=60)  # PDF de 5 páginas
            async with session.get(url, headers={"x-api-key": api_key}, timeout=timeout) as resp:
                resp.raise_for_status()
                data = await resp.read()
        except (aiohttp.ClientError, TimeoutError) as exc:
            self._set_repair("cut_download", True, "cut_download_failed", {"error": str(exc)})  # P11
            raise HomeAssistantError(f"No se pudo descargar el CUT: {exc}") from exc
        self._set_repair("cut_download", False, "cut_download_failed")
        if not data.startswith(b"%PDF"):
            raise HomeAssistantError(f"La descarga no es un PDF ({len(data)} bytes); revisá el file_hash")
        return data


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
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator: EpeCoordinator = hass.data.get(DOMAIN)
    if coordinator:
        await coordinator.async_stop()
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
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data.pop(DOMAIN, None)
    return unload_ok

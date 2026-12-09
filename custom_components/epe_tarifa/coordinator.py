"""Coordinator de `epe_tarifa`: estado en memoria, cálculo y refresco.

`EpeCoordinator` es el único objeto con estado de la integración: carga los
stores, escucha los sensores fuente, refresca el dólar, arma los tramos de CUT
del período y recalcula los valores que publican las entidades. Los servicios
viven en dos mixins —`EpeCutActions` (el camino del CUT) y `EpeServices` (el
resto de los `svc_*`)— que van **antes** de `DataUpdateCoordinator` en las
bases para que el MRO resuelva primero los métodos propios.

Separado de `__init__.py` en la Fase 10 sin cambios de comportamiento.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
from collections.abc import Mapping
from typing import Any

import aiohttp
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.issue_registry import IssueSeverity, async_create_issue, async_delete_issue
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .billing import (
    DIAS_MES,
    fancy_total,
    marginal_price,
    period_blocks,
    tramo_from_cut,
    tramos_from_tariff,
)
from .const import (
    BLOCKS,
    CONF_CARACTERISTICA,
    CONF_SENSOR_EPE,
    CONF_SENSOR_HOME,
    CONF_SUBSIDIO,
    CONF_TRAMOS,
    CONF_ZONA,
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
)
from .cut import select_row
from .cut_actions import EpeCutActions
from .services import EpeServices
from .statistics import publish_bimester_statistics
from .storage import EpeStore

_LOGGER = logging.getLogger(__name__)

# `YYYY-MM` de un tramo declarado (mes real: 01–12).
_MES = re.compile(r"^\d{4}-(?:0[1-9]|1[0-2])$")


class EpeCoordinator(EpeCutActions, EpeServices, DataUpdateCoordinator[dict[str, Any]]):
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

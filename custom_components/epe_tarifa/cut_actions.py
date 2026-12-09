"""Acciones sobre el Cuadro Tarifario Único: descubrir, bajar, parsear, guardar.

`EpeCutActions` es un **mixin** (no hereda de nada): sus métodos usan los
atributos de `EpeCoordinator` (`hass`, el store `cut`, `tariff`,
`_set_repair()`, `async_recompute()`). Acá vive todo el camino del CUT —
`import_cut_month` (PDF local), `import_cut_from_url` (por `fileHash`) e
`import_cut_latest` (descubrimiento desde la página)— mientras que el parseo
puro del PDF y del listado está en `cut.py`.

Movido desde `__init__.py` en la Fase 10 sin cambios de comportamiento.
"""

from __future__ import annotations

import logging
import re

import aiohttp
from homeassistant.core import ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .const import (
    CONF_API_KEY,
    CONF_FILE_HASH,
    CONF_MONTH,
    CONF_PATH,
    CUT_API_KEY,
    CUT_DISCOVERY_KEYS,
    CUT_DOWNLOAD_URL,
    CUT_KEEP_MONTHS,
    CUT_PAGE_URL,
)
from .cut import cut_summary, latest_cut, parse_cut_list, parse_cut_pdf

_LOGGER = logging.getLogger(__name__)

# `fileHash` tal como lo embebe el HTML del sitio: sólo hex/guiones/_ (evita
# que un valor con `/` o `?` arme otra URL).
_FILE_HASH = re.compile(r"[A-Za-z0-9._-]{4,128}")


class EpeCutActions:
    """Mixin con los servicios y helpers del CUT."""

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

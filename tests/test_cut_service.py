"""Servicios del CUT: `import_cut_from_url` (8a) e `import_cut_latest` (9).

Descarga (mockeada) del PDF del CUT con la x-api-key, parseo y guardado en el
store nuevo `epe_tarifa.cut` — **sin tocar la tarifa vigente**. El PDF y la
página de listados son los sintéticos de `conftest.py`.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

# El fixture `hass` y el mock de aiohttp sólo existen con pytest-homeassistant.
pytest.importorskip("pytest_homeassistant.common")

from conftest import CUT_HASH_OCTUBRE, CUT_HASH_SEPTIEMBRE, build_cut_page
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.epe_tarifa import EpeCoordinator
from custom_components.epe_tarifa.const import (
    CUT_API_KEY,
    CUT_DOWNLOAD_URL,
    CUT_PAGE_URL,
    CUT_STORE,
    DEFAULT_TARIFF,
    DOMAIN,
    VERSION_STORAGE,
)

FILE_HASH = "0e1f2a3b-4c5d-6e7f-8a9b-0c1d2e3f4a5b"
URL = CUT_DOWNLOAD_URL.format(file_hash=FILE_HASH)
URL_OCTUBRE = CUT_DOWNLOAD_URL.format(file_hash=CUT_HASH_OCTUBRE)
URL_SEPTIEMBRE = CUT_DOWNLOAD_URL.format(file_hash=CUT_HASH_SEPTIEMBRE)


async def _setup(hass: HomeAssistant) -> EpeCoordinator:
    entry = MockConfigEntry(domain=DOMAIN, data={}, title="EPE Tarifa")
    entry.add_to_hass(hass)
    with patch.object(EpeCoordinator, "async_refresh_dolar", AsyncMock(return_value=True)):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return hass.data[DOMAIN]


async def _call(hass: HomeAssistant, **data) -> dict:
    return await hass.services.async_call(
        DOMAIN,
        "import_cut_from_url",
        {"file_hash": FILE_HASH, **data},
        blocking=True,
        return_response=True,
    )


async def test_import_cut_from_url_stores_cut_without_touching_tariff(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    cut_pdf: bytes,
) -> None:
    """Descarga con la x-api-key, guarda el CUT y deja la tarifa intacta."""
    pytest.importorskip("pdfminer.high_level")
    aioclient_mock.get(URL, content=cut_pdf)
    coordinator = await _setup(hass)
    tarifa_antes = dict(coordinator.tariff._data)

    response = await _call(hass)
    await hass.async_block_till_done()

    # Resumen de la respuesta del servicio.
    assert response["month"] == "2026-10"
    assert response["rows"] == 11
    assert "1AG" in response["codigos"]
    assert response["cap_bands"] == 10
    assert response["cap_rangos"][0] == "0-120"
    assert response["taxes"]["ley12692"] == 230.81
    assert response["errors"] == []
    assert response["file_hash"] == FILE_HASH

    # La descarga llevó la x-api-key del sitio.
    assert aioclient_mock.call_count == 1
    _method, url, _data, headers = aioclient_mock.mock_calls[0]
    assert str(url) == URL
    assert headers["x-api-key"] == CUT_API_KEY

    # Se guardó en el store nuevo (.storage/epe_tarifa.cut), con las filas completas.
    persistido = await Store(hass, VERSION_STORAGE, CUT_STORE).async_load()
    assert persistido is not None
    assert sorted(persistido["rows"]) == sorted(coordinator.cut._data["rows"])
    guardado = coordinator.cut._data
    assert guardado["rows"]["1AG"]["zona"] == "templadas calidas"  # normalizada, sin acentos
    assert guardado["rows"]["1AG"]["subsidio"] is True
    assert len(guardado["rows"]["1AG"]["tramos"]) == 2
    assert guardado["source"] == URL
    assert guardado["imported"]
    # Fase 8b: el cuadro queda archivado por mes para el cálculo por tramos.
    assert sorted(guardado["months"]) == ["2026-10"]
    assert guardado["months"]["2026-10"]["rows"].keys() == guardado["rows"].keys()

    # La tarifa vigente no se tocó (Fase 8a no cambia ningún cálculo).
    assert coordinator.tariff._data == tarifa_antes == dict(DEFAULT_TARIFF)

    # Diagnóstico en sensor.epe_tarifa_datos.
    attrs = coordinator.attrs
    assert attrs["cut_month"] == "2026-10"
    assert attrs["cut_rows"] == 11
    assert attrs["cut_cap_bands"] == 10
    assert attrs["cut_file_hash"] == FILE_HASH
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{DOMAIN}_status")
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.attributes["cut_month"] == "2026-10"
    assert state.attributes["cut_rows"] == 11


async def test_import_cut_from_url_month_override_and_custom_key(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    cut_pdf: bytes,
) -> None:
    """`month` fuerza la vigencia y `api_key` sobrescribe la clave del sitio."""
    pytest.importorskip("pdfminer.high_level")
    aioclient_mock.get(URL, content=cut_pdf)
    await _setup(hass)

    response = await _call(hass, month="2026-11", api_key="otra-clave")

    assert response["month"] == "2026-11"
    _method, _url, _data, headers = aioclient_mock.mock_calls[0]
    assert headers["x-api-key"] == "otra-clave"


async def test_import_cut_from_url_http_error_keeps_everything(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Un 404 termina en HomeAssistantError y no escribe nada."""
    aioclient_mock.get(URL, status=404)
    coordinator = await _setup(hass)

    with pytest.raises(HomeAssistantError):
        await _call(hass)

    assert coordinator.cut._data["rows"] == {}
    assert coordinator.cut._data["month"] is None
    assert coordinator.tariff._data == dict(DEFAULT_TARIFF)


async def test_import_cut_from_url_rejects_non_pdf_and_bad_hash(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Respuesta que no es PDF y file_hash con ruta: error, sin guardar."""
    aioclient_mock.get(URL, content=b"<html>not a pdf</html>")
    coordinator = await _setup(hass)

    with pytest.raises(HomeAssistantError):
        await _call(hass)

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            "import_cut_from_url",
            {"file_hash": "../../etc/passwd"},
            blocking=True,
            return_response=True,
        )

    assert coordinator.cut._data["rows"] == {}
    assert aioclient_mock.call_count == 1  # el hash inválido no llega a la red


# ------------------------------------------------- import_cut_latest (Fase 9)


async def _latest(hass: HomeAssistant, **data) -> dict:
    return await hass.services.async_call(DOMAIN, "import_cut_latest", data, blocking=True, return_response=True)


async def test_import_cut_latest_descubre_y_importa(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    cut_page: str,
    cut_pdf: bytes,
) -> None:
    """Lee la página, elige el residencial más nuevo y lo importa."""
    pytest.importorskip("pdfminer.high_level")
    aioclient_mock.get(CUT_PAGE_URL, text=cut_page)
    aioclient_mock.get(URL_OCTUBRE, content=cut_pdf)
    coordinator = await _setup(hass)

    response = await _latest(hass)
    await hass.async_block_till_done()

    assert response["imported"] is True
    assert response["month"] == "2026-10"
    assert response["file_name"] == "CUT_Residencial_Octubre_2026.pdf"
    assert response["file_hash"] == CUT_HASH_OCTUBRE
    assert response["available"] == ["2026-10", "2026-09"]
    assert response["cut"]["rows"] == 11

    # Se bajó la página y el PDF del mes nuevo, nada más.
    assert [str(call[1]) for call in aioclient_mock.mock_calls] == [CUT_PAGE_URL, URL_OCTUBRE]
    _method, _url, _data, headers = aioclient_mock.mock_calls[1]
    assert headers["x-api-key"] == CUT_API_KEY

    guardado = coordinator.cut._data
    assert guardado["month"] == "2026-10"
    assert guardado["file_hash"] == CUT_HASH_OCTUBRE
    assert sorted(guardado["months"]) == ["2026-10"]
    assert guardado["available_month"] == "2026-10"
    assert [item["file_hash"] for item in guardado["available"]] == [CUT_HASH_OCTUBRE, CUT_HASH_SEPTIEMBRE]
    assert coordinator.attrs["cut_available_month"] == "2026-10"
    assert coordinator.attrs["cut_available_checked"]
    # La tarifa vigente no se toca (el cálculo usa el store del CUT).
    assert coordinator.tariff._data == dict(DEFAULT_TARIFF)


async def test_import_cut_latest_es_idempotente(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    cut_page: str,
    cut_pdf: bytes,
) -> None:
    """El segundo llamado no descarga el PDF: ese mes ya está guardado."""
    pytest.importorskip("pdfminer.high_level")
    aioclient_mock.get(CUT_PAGE_URL, text=cut_page)
    aioclient_mock.get(URL_OCTUBRE, content=cut_pdf)
    await _setup(hass)

    assert (await _latest(hass))["imported"] is True
    descargas = aioclient_mock.call_count

    response = await _latest(hass)

    assert response["imported"] is False
    assert response["month"] == response["stored_month"] == "2026-10"
    assert "ya está importado" in response["reason"]
    # Sólo volvió a leer la página (una llamada más), no el PDF.
    assert aioclient_mock.call_count == descargas + 1
    assert str(aioclient_mock.mock_calls[-1][1]) == CUT_PAGE_URL

    # Con force sí vuelve a bajarlo.
    assert (await _latest(hass, force=True))["imported"] is True
    assert str(aioclient_mock.mock_calls[-1][1]) == URL_OCTUBRE


async def test_import_cut_latest_check_no_descarga(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    cut_page: str,
) -> None:
    """`check: true` sólo mira qué hay publicado: ni PDF ni cuadro guardado."""
    aioclient_mock.get(CUT_PAGE_URL, text=cut_page)
    coordinator = await _setup(hass)

    response = await _latest(hass, check=True)

    assert response["imported"] is False
    assert response["month"] == "2026-10"
    assert response["stored_month"] is None
    assert aioclient_mock.call_count == 1
    assert coordinator.cut._data["rows"] == {}
    assert coordinator.attrs["cut_available_month"] == "2026-10"
    assert coordinator.attrs["cut_month"] is None


async def test_import_cut_latest_importa_el_mes_que_falta(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    cut_page: str,
    cut_pdf: bytes,
) -> None:
    """Si lo guardado es de otro archivo, lo nuevo se importa igual."""
    pytest.importorskip("pdfminer.high_level")
    aioclient_mock.get(CUT_PAGE_URL, text=cut_page)
    aioclient_mock.get(URL_OCTUBRE, content=cut_pdf)
    aioclient_mock.get(URL, content=cut_pdf)
    await _setup(hass)

    # Un import manual deja el mes 2026-10 guardado, pero con otro fileHash.
    await _call(hass)
    response = await _latest(hass)

    assert response["imported"] is True
    assert response["file_hash"] == CUT_HASH_OCTUBRE


async def test_import_cut_latest_sin_cut_publicado_es_error(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Si la página cambia y no se reconoce nada: error claro, sin tocar nada."""
    aioclient_mock.get(CUT_PAGE_URL, text="<html><body>sin cuadros</body></html>")
    coordinator = await _setup(hass)

    with pytest.raises(HomeAssistantError, match="residencial"):
        await _latest(hass)

    assert coordinator.cut._data["rows"] == {}
    assert coordinator.cut._data["available"] == []
    assert coordinator.attrs["cut_available_month"] is None


async def test_import_cut_latest_pagina_caida_es_error(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Un 503 de la página termina en HomeAssistantError, no en un traceback."""
    aioclient_mock.get(CUT_PAGE_URL, status=503)
    await _setup(hass)

    with pytest.raises(HomeAssistantError, match="página del CUT"):
        await _latest(hass)


async def test_import_cut_latest_ignora_el_no_residencial(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    cut_pdf: bytes,
) -> None:
    """Un no residencial más nuevo no gana: se importa el residencial."""
    pytest.importorskip("pdfminer.high_level")
    page = build_cut_page(
        [
            ("9", "Cuadro Tarifario No Residencial Noviembre 2026", "CUT_No_Residencial_Noviembre_2026.pdf", "no-va"),
            ("8", "Cuadro Tarifario Octubre 2026", "CUT_Residencial_Octubre_2026.pdf", CUT_HASH_OCTUBRE),
        ]
    )
    aioclient_mock.get(CUT_PAGE_URL, text=page)
    aioclient_mock.get(URL_OCTUBRE, content=cut_pdf)
    await _setup(hass)

    response = await _latest(hass)

    assert response["month"] == "2026-10"
    assert response["available"] == ["2026-10"]

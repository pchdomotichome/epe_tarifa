"""Fase 8a: servicio `epe_tarifa.import_cut_from_url`.

Descarga (mockeada) del PDF del CUT con la x-api-key, parseo y guardado en el
store nuevo `epe_tarifa.cut` — **sin tocar la tarifa vigente**. El PDF es el
CUT sintético de `conftest.py`.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

# El fixture `hass` y el mock de aiohttp sólo existen con pytest-homeassistant.
pytest.importorskip("pytest_homeassistant.common")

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
    CUT_STORE,
    DEFAULT_TARIFF,
    DOMAIN,
    VERSION_STORAGE,
)

FILE_HASH = "0e1f2a3b-4c5d-6e7f-8a9b-0c1d2e3f4a5b"
URL = CUT_DOWNLOAD_URL.format(file_hash=FILE_HASH)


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

"""Fase 8b: el coordinator arma los tramos del período desde el store del CUT.

Se carga el store `epe_tarifa.cut` con los tres cuadros tarifarios reales del
período facturado (agosto, septiembre y octubre de 2026, de
`tests/fixtures`), se declaran los días de cada uno con `set_period` y se
comprueba que `simulate_bill` devuelve la factura 6/26 completa.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

# El fixture `hass` sólo existe con pytest-homeassistant (CI).
pytest.importorskip("pytest_homeassistant.common")

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from pytest_homeassistant.common import MockConfigEntry

from custom_components.epe_tarifa import EpeCoordinator, EpeStore
from custom_components.epe_tarifa.const import CUT_STORE, DOMAIN, VERSION_STORAGE
from custom_components.epe_tarifa.cut import parse_cut_text

FIXTURES = Path(__file__).parent / "fixtures"
TRAMOS_6_26 = (("2026-08", "agosto", 11), ("2026-09", "septiembre", 30), ("2026-10", "octubre", 19))
TOTAL_6_26 = 59739.28


def _cut(mes: str) -> dict:
    return parse_cut_text((FIXTURES / f"cut_{mes}_2026_layout.txt").read_text(encoding="utf-8"))


async def _setup(hass: HomeAssistant, *, months: bool = True) -> EpeCoordinator:
    """Entrada lista, con los tres CUT del período ya guardados en el store."""
    docs = {month: _cut(mes) for month, mes, _dias in TRAMOS_6_26}
    ultimo = docs["2026-10"]
    data = dict(ultimo)
    data["months"] = {month: doc for month, doc in docs.items()} if months else {}
    await Store(hass, VERSION_STORAGE, CUT_STORE).async_save(data)

    entry = MockConfigEntry(domain=DOMAIN, data={}, title="EPE Tarifa")
    entry.add_to_hass(hass)
    with patch.object(EpeCoordinator, "async_refresh_dolar", AsyncMock(return_value=True)):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return hass.data[DOMAIN]


async def _set_tramos(hass: HomeAssistant, tramos) -> dict:
    return await hass.services.async_call(DOMAIN, "set_period", {"tramos": tramos}, blocking=True, return_response=True)


async def test_set_period_guarda_los_tramos_declarados(hass: HomeAssistant) -> None:
    """`set_period` acepta la lista y deja `dias` = suma de los tramos."""
    coordinator = await _setup(hass)
    period = await _set_tramos(hass, [{"month": m, "dias": d} for m, _mes, d in TRAMOS_6_26])
    assert period["tramos"] == [
        {"month": "2026-08", "dias": 11.0},
        {"month": "2026-09", "dias": 30.0},
        {"month": "2026-10", "dias": 19.0},
    ]
    assert period["dias"] == 60
    assert coordinator.period._data["tramos"] == period["tramos"]


async def test_set_period_acepta_el_texto_csv(hass: HomeAssistant) -> None:
    """También se puede pegar `YYYY-MM;dias` por línea, como el CSV del CAP."""
    await _setup(hass)
    period = await _set_tramos(hass, "2026-08;11\n2026-09;30\n2026-10;19")
    assert [t["dias"] for t in period["tramos"]] == [11.0, 30.0, 19.0]


async def test_tramos_mal_formados_son_error(hass: HomeAssistant) -> None:
    await _setup(hass)
    with pytest.raises(HomeAssistantError):
        await _set_tramos(hass, ["2026-13;11"])
    with pytest.raises(HomeAssistantError):
        await _set_tramos(hass, ["2026-08"])


async def test_coordinator_resuelve_la_fila_de_cada_mes(hass: HomeAssistant) -> None:
    """Un tramo por CUT, con la fila del suministro (el código cambia de mes)."""
    coordinator = await _setup(hass)
    await _set_tramos(hass, [{"month": m, "dias": d} for m, _mes, d in TRAMOS_6_26])

    tramos = coordinator.tramos()
    assert [t["month"] for t in tramos] == ["2026-08", "2026-09", "2026-10"]
    assert [t["dias"] for t in tramos] == [11.0, 30.0, 19.0]
    assert {t["fuente"] for t in tramos} == {"cut"}
    assert [t["codigo"] for t in tramos] == ["1AG", "1AG", "1AG"]
    # Cada tramo trae su propio cuadro: la cuota de agosto no es la de octubre.
    assert tramos[0]["row"]["cuota"] != tramos[-1]["row"]["cuota"]


async def test_simulate_bill_reproduce_la_factura(hass: HomeAssistant) -> None:
    """El servicio, con los tramos declarados, devuelve la factura 6/26."""
    await _setup(hass)
    await _set_tramos(hass, [{"month": m, "dias": d} for m, _mes, d in TRAMOS_6_26])

    with patch.object(EpeStore, "async_save", new_callable=AsyncMock) as save:
        response = await hass.services.async_call(
            DOMAIN, "simulate_bill", {"kwh": 239}, blocking=True, return_response=True
        )
    assert response["total"] == TOTAL_6_26
    assert response["basico"] == 43573.47
    assert response["cap"] == 2715.50
    assert [b["kwh"] for b in response["bloques"]] == [150.0, 89.0]
    save.assert_not_awaited()  # sigue siendo read-only


async def test_sin_tramos_declarados_usa_el_cut_vigente(hass: HomeAssistant) -> None:
    """Sin tramos, un único tramo con el último CUT y los días del período."""
    coordinator = await _setup(hass)
    tramos = coordinator.tramos()
    assert len(tramos) == 1
    assert tramos[0]["month"] == "2026-10"
    assert tramos[0]["dias"] == 60
    assert tramos[0]["fuente"] == "cut"


async def test_sin_cut_cae_en_la_tarifa_plana(hass: HomeAssistant) -> None:
    """Sin cuadro importado el cálculo sigue andando con `p1`/`p2`/`p3`."""
    coordinator = await _setup(hass)
    await coordinator.cut.async_save({"rows": {}, "months": {}})
    tramos = coordinator.tramos()
    assert len(tramos) == 1
    assert tramos[0]["fuente"] == "tarifa"
    assert tramos[0]["row"]["blocks"][0]["precio"] == coordinator.tariff._data["p1"]


async def test_zona_sin_fila_cae_en_la_tarifa_plana(hass: HomeAssistant) -> None:
    """Si la zona configurada no existe en el cuadro, no se inventa una fila."""
    coordinator = await _setup(hass)
    await hass.services.async_call(DOMAIN, "update_tariff", {"zona": "antartida"}, blocking=True)
    assert coordinator.zona == "antartida"
    assert coordinator.tramos()[0]["fuente"] == "tarifa"


async def test_import_cut_archiva_los_meses(hass: HomeAssistant) -> None:
    """El store guarda hasta cuatro cuadros: un bimestre cruza hasta tres."""
    coordinator = await _setup(hass, months=False)
    assert coordinator._archive_cut(_cut("agosto")).keys() == {"2026-08"}
    await coordinator.cut.async_save({**coordinator.cut._data, "months": {f"2026-{m:02d}": {} for m in range(1, 5)}})
    archivados = coordinator._archive_cut(_cut("noviembre"))
    assert len(archivados) == 4
    assert "2026-11" in archivados
    assert "2026-01" not in archivados  # el más viejo se descarta

"""P10: checks puros. Requiere homeassistant para importar el componente; si no, skip."""

from __future__ import annotations

import pytest

pytest.importorskip("homeassistant")

from custom_components.epe_tarifa import (
    EpeCoordinator,
    _band_value,
    _block_total,
    fancy_total,
    simulate_bill,
)
from custom_components.epe_tarifa.const import BLOCKS, DEFAULT_TARIFF

TARIFF = {
    "cuota_servicio": 100.0,
    "p1": 1.0,
    "p2": 2.0,
    "p3": 3.0,
    "pct_6604": 1.5,
    "pct_7797": 6.0,
    "pct_iva": 21.0,
    "ley12692": 10.0,
    "cap_bands": [{"desde": 0, "hasta": 120, "valor": 5.0}, {"desde": 121, "hasta": 240, "valor": 9.0}],
}


def test_block_total():
    # EPE blocks are BLOCKS/BLOCKS/excedente (const.BLOCKS = 150), not 100/100.
    assert _block_total(100, TARIFF) == 100.0
    assert _block_total(200, TARIFF) == BLOCKS * 1 + (200 - BLOCKS) * 2
    assert _block_total(400, TARIFF) == BLOCKS * 1 + BLOCKS * 2 + (400 - 2 * BLOCKS) * 3


def test_band_value_no_gap_with_float_kwh():  # B8
    bands = [{"desde": 0, "hasta": 120, "valor": 1.0}, {"desde": 121, "hasta": 240, "valor": 2.0}]
    assert _band_value(120.4, bands) == 1.0
    assert _band_value(240.4, bands) == 2.0


def test_fancy_total_recipe():
    out = fancy_total(0, TARIFF, 1.0)
    assert out["basico"] == 100.0
    assert out["cap"] == 5.0
    assert out["total"] > out["basico"]


def test_parse_cap_bands_csv():
    bands = EpeCoordinator._parse_cap_bands_csv("0;120;540,39\n121;240;1339,59")
    assert bands[0]["desde"] == 0.0
    assert bands[0]["valor"] == 540.39
    assert bands[1]["hasta"] == 240.0


def test_bill_dias_from_dates():  # P8
    # _bill_dias counts both endpoints: 2026-06-22..2026-08-21 is 60 days apart,
    # 61 days inclusive. Unknown dates fall back to 60.
    assert EpeCoordinator._bill_dias({"start": "2026-06-22", "end": "2026-08-21"}) == 61.0
    assert EpeCoordinator._bill_dias({}) == 60.0


def test_state_float_safe():  # B9
    class S:
        def __init__(self, s):
            self.state = s

    assert EpeCoordinator._state_float(None) == 0.0
    assert EpeCoordinator._state_float(S("unknown")) == 0.0
    assert EpeCoordinator._state_float(S("")) == 0.0
    assert EpeCoordinator._state_float(S("x")) == 0.0
    assert EpeCoordinator._state_float(S("1.5")) == 1.5


def test_simulate_bill_matches_fancy_total():  # Fase 4
    kwh, meses = 420.0, 2.0
    sim = simulate_bill(kwh, DEFAULT_TARIFF, meses)
    ref = fancy_total(kwh, DEFAULT_TARIFF, meses)
    assert sim["basico"] == ref["basico"]
    assert sim["cap"] == ref["cap"]
    assert sim["leyes"] == ref["impuestos"]
    assert sim["iva"] == ref["iva"]
    assert sim["ley12692"] == ref["ley12692"]
    assert sim["total"] == ref["total"]
    assert sim["blended"] == round(ref["total"] / kwh, 2)
    assert sim["bloque"] == "P3"

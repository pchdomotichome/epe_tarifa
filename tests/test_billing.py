"""Fase 8b: el cálculo con las filas del CUT, contra una factura real.

ORÁCULO — factura 6/26 del suministro (zona templada cálida, residencial
urbano **con subsidio**), período 21/08/2026 → 20/10/2026, 239 kWh. La propia
factura declara el prorrateo entre cuadros tarifarios ("Cuadro Tarifario
Anterior / Intermedio / Actual"): **11 días de agosto, 30 de septiembre y 19 de
octubre**. Los precios salen de los CUT reales de esos tres meses, que están en
``tests/fixtures`` como texto (información pública de la EPE).

El total de la factura es **59.739,28** y el modelo lo reproduce **al centavo**,
igual que cada componente (cuota, básico, CAP, leyes, IVA y ley 12692). El
criterio de aceptación pedía ≤0,2 % de tolerancia; se asertan los valores
exactos y además se deja la comprobación de la tolerancia, que es la que
protege si EPE redondea distinto en algún renglón.

Este módulo es puro: no necesita Home Assistant.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from custom_components.epe_tarifa import billing
from custom_components.epe_tarifa.cut import parse_cut_text, select_row

FIXTURES = Path(__file__).parent / "fixtures"

# (mes del CUT, fixture, días que declara la factura)
TRAMOS_6_26 = (("2026-08", "agosto", 11), ("2026-09", "septiembre", 30), ("2026-10", "octubre", 19))
KWH_6_26 = 239
TOLERANCIA = 0.002  # 0,2 %

# Renglones de la factura 6/26 (ARS).
FACTURA_6_26 = {
    "cuota": 7659.78,
    "basico": 43573.47,
    "ley6604": 653.60,
    "ley7797": 2614.41,
    "cap": 2715.50,
    "iva": 9720.68,
    "ley12692": 461.62,
    "total": 59739.28,
}


def cut(mes: str) -> dict:
    return parse_cut_text((FIXTURES / f"cut_{mes}_2026_layout.txt").read_text(encoding="utf-8"))


def fila(doc: dict, *, subsidio: bool = True) -> dict:
    """Fila residencial urbana del suministro (sin subsidio no hay zona)."""
    zona = "templadas calidas" if subsidio else None
    row = select_row(doc, zona=zona, subsidio=subsidio, caracteristica="urbano")
    assert row is not None
    return row


@pytest.fixture(scope="module")
def tramos() -> list[dict]:
    """Los tres tramos de CUT del período facturado."""
    out = []
    for month, mes, dias in TRAMOS_6_26:
        doc = cut(mes)
        out.append(billing.tramo_from_cut(doc, fila(doc), dias, month))
    return out


# ------------------------------------------------------------------- oráculo


def test_oraculo_total(tramos: list[dict]) -> None:
    """El total de la factura 6/26, al centavo (y dentro del 0,2 % pedido)."""
    total = billing.fancy_total(KWH_6_26, tramos)["total"]
    assert abs(total - FACTURA_6_26["total"]) <= FACTURA_6_26["total"] * TOLERANCIA
    assert total == FACTURA_6_26["total"]


@pytest.mark.parametrize("concepto", sorted(FACTURA_6_26))
def test_oraculo_componentes(tramos: list[dict], concepto: str) -> None:
    """Cada renglón de la factura, exacto: cuota, básico, CAP, leyes, IVA, 12692."""
    assert billing.fancy_total(KWH_6_26, tramos)[concepto] == FACTURA_6_26[concepto]


def test_oraculo_bloques(tramos: list[dict]) -> None:
    """Los dos renglones de energía: 150 kWh @ 141,7681 y 89 kWh @ 164,5896.

    El precio medio del bloque mezcla los tres CUT: cada kWh paga el precio del
    cuadro vigente el día en que se consumió.
    """
    bloques = billing.fancy_total(KWH_6_26, tramos)["bloques"]
    assert [(b["kwh"], b["importe"]) for b in bloques] == [(150.0, 21265.22), (89.0, 14648.47)]
    assert bloques[0]["precio"] == 141.7681
    assert bloques[1]["precio"] == pytest.approx(164.5896, abs=0.0002)


def test_reparto_por_dias(tramos: list[dict]) -> None:
    """239 kWh en 11/30/19 días → 43/120/76 (acumulado truncado, resto al final)."""
    assert billing.split_kwh(KWH_6_26, tramos) == [43, 120, 76]
    assert sum(billing.split_kwh(KWH_6_26, tramos)) == KWH_6_26


def test_cuota_prorrateada(tramos: list[dict]) -> None:
    """Cuota de servicio = la de cada CUT por sus días (3.829,89 × 2 en la factura)."""
    assert billing.fancy_total(0, tramos)["cuota"] == FACTURA_6_26["cuota"]


def test_cap_sale_del_ultimo_cut(tramos: list[dict]) -> None:
    """El CAP es la banda del consumo bimestral del CUT más nuevo, por 2 meses."""
    banda = billing.band_value(KWH_6_26, tramos[-1]["cap_bands"])
    assert banda == 1357.74789
    assert round(banda * 2, 2) == FACTURA_6_26["cap"]
    # La banda de octubre no es la de agosto: tomar el CUT equivocado se nota.
    assert billing.band_value(KWH_6_26, tramos[0]["cap_bands"]) != banda


def test_iva_sobre_basico_mas_cap(tramos: list[dict]) -> None:
    out = billing.fancy_total(KWH_6_26, tramos)
    assert out["iva"] == round((out["basico"] + out["cap"]) * 0.21, 2)
    assert out["total"] == round(
        out["basico"] + out["ley6604"] + out["ley7797"] + out["cap"] + out["iva"] + out["ley12692"], 2
    )


# -------------------------------------------------------- bloques del período


def test_bloques_del_periodo(tramos: list[dict]) -> None:
    """Topes mensuales 75/150/300 prorrateados → 150/300/600 (sin recorte)."""
    escalones = billing.period_blocks(tramos, KWH_6_26 / 2)
    assert [e["hasta"] for e in escalones] == [150.0, 300.0, 600.0, None]
    # 600 = 300 kWh/mes × 11/30 (agosto) + 300 × 30/30 + 300 × 19/30.
    assert escalones[2]["hasta"] == 300 * 11 / 30 + 300 + 300 * 19 / 30


def test_excedente_paga_el_bloque_del_cuadro() -> None:
    """Arriba del primer bloque se paga el precio del escalón, no el excedente.

    El CUT publica la tabla CON SUBSIDIO con cuatro escalones (75/150/300/más):
    pasar el primer bloque no salta al precio del excedente, sigue el escalón
    que corresponde. Antes se recortaba en el "bloque base" y se cobraba el
    último precio (440,80713) desde el kWh 301 — 21 % de sobreprecio a 420 kWh.
    """
    docs = [cut("septiembre"), cut("octubre")]
    tramos = [billing.tramo_from_cut(doc, fila(doc), 30, m) for doc, m in zip(docs, ("2026-09", "2026-10"))]
    escalones = billing.period_blocks(tramos, 200)
    assert [e["hasta"] for e in escalones] == [150.0, 300.0, 600.0, None]

    tercero = fila(docs[-1])["blocks"][2]["precio"]
    assert tercero == 261.40335
    assert billing.marginal_price(400, tramos) == tercero

    bloques = billing.fancy_total(400, tramos)["bloques"]
    assert [b["kwh"] for b in bloques] == [150.0, 150.0, 100.0]
    assert bloques[-1]["precio"] == round(tercero, 4)


def test_simulacion_420kwh_no_usa_el_precio_del_excedente() -> None:
    """420 kWh (210/mes) caen en el tercer escalón del cuadro, no en el cuarto."""
    doc = cut("octubre")
    tramos = [billing.tramo_from_cut(doc, fila(doc), 60, "2026-10")]
    ref = billing.fancy_total(420, tramos)
    assert [b["kwh"] for b in ref["bloques"]] == [150.0, 150.0, 120.0]
    assert ref["bloques"][-1]["precio"] == round(261.40335, 4)
    # El total se calcula con los componentes sin redondear: puede diferir en 1 centavo.
    suma = ref["basico"] + ref["leyes"] + ref["cap"] + ref["iva"] + ref["ley12692"]
    assert abs(ref["total"] - suma) <= 0.02


def test_sin_subsidio_usa_los_cuatro_bloques() -> None:
    """Sin subsidio no hay bloque base: los topes son los del cuadro (×2)."""
    doc = cut("octubre")
    tramos = [billing.tramo_from_cut(doc, fila(doc, subsidio=False), 60, "2026-10")]
    assert [e["hasta"] for e in billing.period_blocks(tramos, 200)] == [150.0, 300.0, 600.0, None]


def test_un_solo_cut_es_el_caso_simple() -> None:
    """Con un único CUT el modelo es la tabla del mes prorrateada por 2 meses."""
    doc = cut("octubre")
    row = fila(doc)
    tramos = [billing.tramo_from_cut(doc, row, 60, "2026-10")]
    out = billing.fancy_total(200, tramos)
    esperado = row["cuota"] * 2 + 150 * row["blocks"][0]["precio"] + 50 * row["blocks"][1]["precio"]
    assert out["basico"] == round(esperado, 2)


def test_fila_por_tramo_de_consumo_mensual() -> None:
    """Arriba de 350 kWh/mes la fila cambia de precios (otro tramo del CUT)."""
    doc = cut("octubre")
    row = fila(doc)
    assert billing.row_blocks(row, 100)[0]["precio"] == 142.23411
    assert billing.row_blocks(row, 400)[0]["precio"] == 270.98873


# ---------------------------------------------------------------- simulación


def test_simulate_bill_desglose(tramos: list[dict]) -> None:
    sim = billing.simulate_bill(KWH_6_26, tramos)
    ref = billing.fancy_total(KWH_6_26, tramos)
    assert sim["total"] == ref["total"] == FACTURA_6_26["total"]
    assert sim["leyes"] == ref["leyes"]
    assert sim["blended"] == round(ref["total"] / KWH_6_26, 2)
    assert sim["bloque"] == "P2"  # el consumo cierra en el segundo bloque


def test_marginal_price(tramos: list[dict]) -> None:
    """El próximo kWh de la factura 6/26 cuesta el precio del bloque 2 de octubre."""
    assert billing.marginal_price(KWH_6_26, tramos) == 165.15433


# ------------------------------------------------------ tarifa plana (legacy)


def test_tramos_from_tariff_sin_cut() -> None:
    """Sin CUT importado se calcula con `p1`/`p2`/`p3` y los mismos bloques."""
    tariff = {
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
    tramos = billing.tramos_from_tariff(tariff, 2.0)
    assert billing.dias_total(tramos) == 60
    out = billing.fancy_total(400, tramos)
    # 150 @ p1 + 150 @ p2 + 100 @ p3 + cuota × 2
    assert out["basico"] == 100.0 * 2 + 150 * 1.0 + 150 * 2.0 + 100 * 3.0
    assert out["cap"] == 0.0  # 400 kWh queda fuera de las bandas declaradas
    assert out["ley12692"] == 20.0
    assert out["iva"] == round(out["basico"] * 0.21, 2)


def test_band_value_sin_huecos() -> None:
    bands = [{"desde": 0, "hasta": 120, "valor": 1.0}, {"desde": 121, "hasta": 240, "valor": 2.0}]
    assert billing.band_value(120.4, bands) == 1.0
    assert billing.band_value(240.4, bands) == 2.0
    assert billing.band_value(300, bands) == 0.0


def test_periodo_vacio_no_revienta() -> None:
    assert billing.fancy_total(100, [])["total"] == 0.0
    assert billing.split_kwh(100, []) == []
    assert billing.period_blocks([], 0) == []
    assert billing.marginal_price(100, []) == 0.0

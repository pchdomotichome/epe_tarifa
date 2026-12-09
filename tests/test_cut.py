"""Fase 8a: parser del Cuadro Tarifario Único (CUT).

Python puro: no importa Home Assistant, así que corre en cualquier entorno.
El CUT es **sintético** (``CUT_PAGES``/``build_pdf`` en ``conftest.py``): la
forma replica la del PDF real (filas con y sin subsidio, zonas, jubilados,
bandas de CAP e impuestos) pero los números son inventados.
"""

from __future__ import annotations

import pytest
from conftest import CUT_HASH_OCTUBRE, CUT_HASH_SEPTIEMBRE, build_cut_page

from custom_components.epe_tarifa.cut import (
    DEFAULT_BLOCK_LIMITS,
    cut_summary,
    latest_cut,
    parse_cut_list,
    parse_cut_pdf,
    parse_cut_text,
    parse_tarifa_codigo,
    select_row,
)

CODIGOS = ["1AA", "1AE", "1AF", "1AG", "1BA", "1CA", "1DA", "1EA", "1NA", "1OA", "1PA"]


def test_parse_cut_text_month_and_rows(cut_text: str) -> None:
    """Mes de vigencia, las 11 filas y la estructura de cada una."""
    parsed = parse_cut_text(cut_text)

    assert parsed["month"] == "2026-10"
    assert parsed["vigencia"] == "2026-10-01"
    assert sorted(parsed["rows"]) == CODIGOS
    assert parsed["block_limits"] == [75, 150, 300, None]
    assert parsed["errors"] == []

    urbano = parsed["rows"]["1AA"]
    assert urbano["cuota"] == 3829.89
    assert urbano["subsidio"] is False
    assert urbano["blocks"] == [
        {"hasta_kwh": 75, "precio": 240.6421},
        {"hasta_kwh": 150, "precio": 262.3344},
        {"hasta_kwh": 300, "precio": 289.1122},
        {"hasta_kwh": None, "precio": 312.7788},
    ]


def test_parse_cut_text_subsidized_rows_keep_both_tramos(cut_text: str) -> None:
    """Las filas con subsidio traen zona y los dos tramos de consumo."""
    rows = parse_cut_text(cut_text)["rows"]

    templada = rows["1AG"]
    assert templada["subsidio"] is True
    # La zona se guarda normalizada (minúsculas y sin acentos): es la clave
    # con la que select_row encuentra la fila cuando cambia el código.
    assert templada["zona"] == "templadas calidas"
    assert templada["cuota"] == 3829.89
    # El nivel superior es el primer tramo (hasta 350 kWh/mes).
    assert (templada["desde_kwh_mes"], templada["hasta_kwh_mes"]) == (0, 350)
    assert [block["precio"] for block in templada["blocks"]] == [110.1111, 120.2222, 130.3333, 312.7788]

    assert len(templada["tramos"]) == 2
    hasta_350, mayor_350 = templada["tramos"]
    assert (hasta_350["desde_kwh_mes"], hasta_350["hasta_kwh_mes"]) == (0, 350)
    assert (mayor_350["desde_kwh_mes"], mayor_350["hasta_kwh_mes"]) == (350, None)
    assert [block["precio"] for block in mayor_350["blocks"]] == [140.4444, 150.5555, 160.6666, 312.7788]

    assert rows["1AE"]["zona"] == "muy calidas"
    assert rows["1AF"]["zona"] == "calidas"
    assert rows["1AA"]["zona"] is None


def test_parse_cut_text_jubilados_and_cap_and_taxes(cut_text: str) -> None:
    """Jubilados, las 10 bandas de CAP (bimestral) y los impuestos."""
    parsed = parse_cut_text(cut_text)

    jubilado = parsed["rows"]["1DA"]
    assert jubilado["grupo"] == "jubilados"
    assert jubilado["subsidio"] is False
    assert jubilado["cuota"] == 1914.94
    assert jubilado["hasta_kwh_mes"] == 120
    assert jubilado["blocks"] == [{"hasta_kwh": None, "precio": 95.1234}]

    bands = parsed["cap_bands"]
    assert len(bands) == 10
    assert bands[0] == {"desde": 0, "hasta": 120, "valor": 540.39}
    assert bands[1] == {"desde": 121, "hasta": 240, "valor": 1339.59}
    assert bands[3] == {"desde": 301, "hasta": 450, "valor": 8944.22}
    assert bands[-1] == {"desde": 5001, "hasta": 999999, "valor": 27544.12}

    assert parsed["taxes"] == {
        "pct_iva": 21.0,
        "pct_iva_27": 27.0,
        "ley12692": 230.81,
        "pct_6604": 1.5,
        "pct_7797": 6.0,
    }


def test_parse_cut_pdf_bytes_matches_text(cut_pdf: bytes, cut_text: str) -> None:
    """La ruta real (bytes → pdfminer → parser) da lo mismo que el texto."""
    pytest.importorskip("pdfminer.high_level")

    parsed = parse_cut_pdf(cut_pdf)

    assert parsed["errors"] == []
    assert parsed["month"] == "2026-10"
    assert sorted(parsed["rows"]) == CODIGOS
    assert len(parsed["cap_bands"]) == 10
    assert parsed["taxes"]["ley12692"] == 230.81
    assert parsed["rows"]["1AG"]["blocks"] == parse_cut_text(cut_text)["rows"]["1AG"]["blocks"]
    assert parsed["chars"] > 500


@pytest.mark.parametrize(
    "data",
    [b"", b"no soy un pdf", b"%PDF-1.4 roto", bytes(range(256))],
)
def test_parse_cut_pdf_never_raises(data: bytes) -> None:
    """Entradas basura: resultado vacío y motivo en errors, nunca excepción."""
    parsed = parse_cut_pdf(data)

    assert parsed["rows"] == {}
    assert parsed["cap_bands"] == []
    assert parsed["month"] is None
    assert parsed["taxes"] == dict.fromkeys(("pct_iva", "pct_iva_27", "ley12692", "pct_6604", "pct_7797"))
    assert parsed["errors"]


def test_parse_cut_text_partial_is_tolerant() -> None:
    """Un CUT recortado devuelve lo que hay y None en lo que falta."""
    parsed = parse_cut_text("1AA Residencial urbano 3.829,89 240,6421\nIMPUESTOS\nLey 6604 1,5%\n")

    assert parsed["month"] is None
    assert parsed["cap_bands"] == []
    assert parsed["taxes"]["pct_6604"] == 1.5
    assert parsed["taxes"]["pct_iva"] is None
    assert parsed["taxes"]["ley12692"] is None
    assert parsed["block_limits"] == list(DEFAULT_BLOCK_LIMITS)
    fila = parsed["rows"]["1AA"]
    assert fila["cuota"] == 3829.89
    assert fila["blocks"] == [{"hasta_kwh": None, "precio": 240.6421}]
    assert fila["zona"] is None
    assert parsed["errors"] == []


@pytest.mark.parametrize(
    ("codigo", "esperado"),
    [
        ("1AG0 CS", {"fila": "1AG", "tramo": 0, "segmento": "CS"}),
        ("1AG2 SS", {"fila": "1AG", "tramo": 2, "segmento": "SS"}),
        ("1aa0n1", {"fila": "1AA", "tramo": 0, "segmento": "N1"}),
        ("1AA", {"fila": "1AA", "tramo": None, "segmento": None}),
        ("basura", {"fila": None, "tramo": None, "segmento": None}),
        ("", {"fila": None, "tramo": None, "segmento": None}),
    ],
)
def test_parse_tarifa_codigo(codigo: str, esperado: dict) -> None:
    """El código de la factura se parte en fila + tramo + segmento."""
    assert parse_tarifa_codigo(codigo) == esperado


def test_select_row_busca_por_seccion(cut_text: str) -> None:
    """select_row encuentra la fila por zona/subsidio aunque cambie el código."""
    parsed = parse_cut_text(cut_text)

    assert select_row(parsed, codigo="1ag")["codigo"] == "1AG"
    assert select_row(parsed, zona="templadas cálidas", subsidio=True)["codigo"] == "1AG"
    # "cálidas" es subcadena de "muy cálidas": gana la coincidencia exacta.
    assert select_row(parsed, zona="calidas", subsidio=True)["codigo"] == "1AF"
    assert select_row(parsed, subsidio=False, caracteristica="rural nocturno")["codigo"] == "1CA"
    assert select_row(parsed, grupo="jubilados", caracteristica="urbano")["codigo"] == "1DA"


def test_select_row_sin_coincidencias_devuelve_none(cut_text: str) -> None:
    """Lo que no está devuelve None, no explota."""
    parsed = parse_cut_text(cut_text)

    assert select_row(parsed, codigo="9ZZ") is None
    assert select_row(parsed, zona="patagonia") is None
    assert select_row(parsed, grupo="electrodependiente") is None
    assert select_row({}, zona="templadas cálidas") is None


def test_cut_summary(cut_text: str) -> None:
    """El resumen lleva mes, cantidad de filas y de bandas (respuesta del servicio)."""
    summary = cut_summary(parse_cut_text(cut_text))

    assert summary["month"] == "2026-10"
    assert summary["rows"] == 11
    assert summary["codigos"] == CODIGOS
    assert summary["cap_bands"] == 10
    assert summary["cap_rangos"][0] == "0-120"
    assert summary["cap_rangos"][-1] == "5001-999999"
    assert summary["taxes"]["pct_iva"] == 21.0
    assert summary["errors"] == []


# ------------------------------------------------- listado publicado (Fase 9)


def test_parse_cut_list_solo_residenciales(cut_page: str) -> None:
    """Los dos residenciales, con mes y fileHash; el no residencial se ignora."""
    items = parse_cut_list(cut_page)

    assert [item["month"] for item in items] == ["2026-10", "2026-09"]
    assert [item["file_name"] for item in items] == [
        "CUT_Residencial_Octubre_2026.pdf",
        "CUT_Residencial_Septiembre_2026.pdf",
    ]
    assert [item["file_hash"] for item in items] == [CUT_HASH_OCTUBRE, CUT_HASH_SEPTIEMBRE]
    assert items[0]["title"] == "Cuadro Tarifario Octubre 2026"
    assert all("No_Residencial" not in item["file_name"] for item in items)


def test_parse_cut_list_incluye_no_residenciales_si_se_pide(cut_page: str) -> None:
    """El filtro es una opción: el parser sabe leer los tres archivos."""
    todos = parse_cut_list(cut_page, solo_residenciales=False)

    assert len(todos) == 3
    assert todos[-1]["file_name"] == "CUT_No_Residencial_Octubre_2026.pdf"


def test_latest_cut_elige_el_mes_mas_nuevo(cut_page: str) -> None:
    """La página publica el mes actual y el anterior: gana el actual."""
    elegido = latest_cut(parse_cut_list(cut_page))

    assert elegido["month"] == "2026-10"
    assert elegido["file_hash"] == CUT_HASH_OCTUBRE
    # El orden de la página no decide: con septiembre primero, gana octubre igual.
    items = parse_cut_list(cut_page)
    assert latest_cut(list(reversed(items)))["month"] == "2026-10"


def test_parse_cut_list_descarta_basura() -> None:
    """Sin fileHash utilizable no hay item (ese valor arma una URL)."""
    page = build_cut_page([("1", "Cuadro Tarifario Mayo 2026", "CUT_Residencial_Mayo_2026.pdf", "../../etc/passwd")])

    assert parse_cut_list(page) == []


def test_parse_cut_list_sin_mes_legible() -> None:
    """Un archivo sin mes queda en la lista pero no lo elige latest_cut."""
    page = build_cut_page([("1", "Cuadro Tarifario", "CUT_Residencial_sin_fecha.pdf", "aaaa-bbbb-cccc")])
    items = parse_cut_list(page)

    assert items[0]["month"] is None
    assert latest_cut(items) is None


def test_parse_cut_list_tolera_html_vacio_o_raro() -> None:
    """Nunca lanza excepciones: lo que no se entiende es una lista vacía."""
    assert parse_cut_list("") == []
    assert parse_cut_list("<html><body>sin nada</body></html>") == []
    assert parse_cut_list(None) == []
    assert latest_cut([]) is None


def test_parse_cut_list_toma_el_mes_del_titulo() -> None:
    """Si el nombre del archivo no trae el mes, lo busca en el título."""
    page = build_cut_page([("1", "Cuadro Tarifario Noviembre 2026", "CUT_Residencial_vigente.pdf", "abcd-1234-efgh")])

    assert parse_cut_list(page)[0]["month"] == "2026-11"


def test_cut_pendiente() -> None:
    """El binary sensor se enciende sólo con un mes publicado más nuevo."""
    from custom_components.epe_tarifa.cut import cut_pendiente

    assert cut_pendiente({}) is False
    assert cut_pendiente({"month": "2026-11"}) is False
    assert cut_pendiente({"month": "2026-11", "available_month": "2026-11"}) is False
    assert cut_pendiente({"month": "2026-10", "available_month": "2026-11"}) is True
    assert cut_pendiente({"month": None, "available_month": "2026-11"}) is True

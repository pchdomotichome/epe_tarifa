"""Fase 8a: el parser del CUT contra el texto de los PDFs reales de la EPE.

Los fixtures de ``tests/fixtures`` son el texto (``extract_cut_text``) de los
Cuadros Tarifarios Únicos que la EPE publica en su sitio: información
pública, sin datos de ninguna cuenta. Los PDFs no se versionan (ver el README
de esa carpeta).

Se validan **octubre y noviembre de 2026** porque entre un mes y el otro
cambian los códigos de fila (``1AE/1AF/1AG`` → ``1AB/1AC/1AD``), la cantidad
de bloques de cada tramo y el corte entre tramos (350 → 300/200 kWh/mes):
sirven para comprobar que el parser lee la tabla y no un código fijo.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from custom_components.epe_tarifa.cut import parse_cut_text, select_row

FIXTURES = Path(__file__).parent / "fixtures"
MESES = ("agosto", "septiembre", "octubre", "noviembre")


def cut(mes: str) -> dict:
    """CUT real de ``mes`` ya parseado."""
    return parse_cut_text((FIXTURES / f"cut_{mes}_2026_layout.txt").read_text(encoding="utf-8"))


def precios(tramo: dict) -> list[float]:
    return [block["precio"] for block in tramo["blocks"]]


@pytest.fixture(scope="module")
def octubre() -> dict:
    return cut("octubre")


@pytest.fixture(scope="module")
def noviembre() -> dict:
    return cut("noviembre")


@pytest.mark.parametrize("mes", MESES)
def test_cut_real_estructura(mes: str) -> None:
    """Los cuatro CUT publicados tienen la misma estructura de 5 páginas."""
    parsed = cut(mes)

    assert parsed["errors"] == []
    assert parsed["month"] == f"2026-{MESES.index(mes) + 8:02d}"
    assert parsed["vigencia"] == f"{parsed['month']}-01"
    # 15 filas sin subsidio + 13 por cada una de las tres zonas con subsidio.
    assert len(parsed["rows"]) == 54
    assert len(parsed["cap_bands"]) == 10
    assert parsed["block_limits"] == [75, 150, 300, None]
    assert parsed["taxes"] == {
        "pct_iva": 21.0,
        "pct_iva_27": 27.0,
        "ley12692": 230.81,
        "pct_6604": 1.5,
        "pct_7797": 6.0,
    }
    assert {row["pagina"] for row in parsed["rows"].values()} == {1, 2, 3, 4}
    assert {row["zona"] for row in parsed["rows"].values()} == {
        None,
        "muy calidas",
        "calidas",
        "templadas calidas",
    }


@pytest.mark.parametrize(
    ("mes", "codigo", "cuota", "bloques"),
    [
        ("octubre", "1AA", 3944.25564, [247.64470, 270.56492, 366.81394, 440.80713]),
        ("noviembre", "1AA", 4088.68426, [252.53381, 276.29331, 376.06673, 452.76936]),
    ],
)
def test_cut_real_fila_sin_subsidio(mes: str, codigo: str, cuota: float, bloques: list[float]) -> None:
    """Fila residencial urbana sin subsidio: cuota de servicio y 4 bloques."""
    fila = select_row(cut(mes), subsidio=False, caracteristica="urbano")

    assert fila is not None
    assert fila["codigo"] == codigo
    assert fila["pagina"] == 1
    assert fila["zona"] is None
    assert fila["grupo"] is None
    assert fila["descripcion"] == "Residencial hasta 20 kW"
    assert fila["cuota"] == cuota
    assert fila["blocks"] == [
        {"hasta_kwh": 75, "precio": bloques[0]},
        {"hasta_kwh": 150, "precio": bloques[1]},
        {"hasta_kwh": 300, "precio": bloques[2]},
        {"hasta_kwh": None, "precio": bloques[3]},
    ]
    assert len(fila["tramos"]) == 1


def test_cut_real_octubre_templadas_calidas(octubre: dict) -> None:
    """Octubre: zona templada cálida con subsidio, corte en 350 kWh/mes."""
    fila = select_row(octubre, zona="templadas calidas", subsidio=True, caracteristica="urbano")

    assert fila is not None
    assert fila["codigo"] == "1AG"
    assert fila["pagina"] == 4
    assert fila["subsidio"] is True
    assert fila["cuota"] == 3944.25564

    hasta_350, mayor_350 = fila["tramos"]
    assert (hasta_350["desde_kwh_mes"], hasta_350["hasta_kwh_mes"]) == (0, 350)
    assert hasta_350["cuota"] == 3944.25564
    assert precios(hasta_350) == [142.23411, 165.15433, 261.40335, 440.80713]
    assert [block["hasta_kwh"] for block in hasta_350["blocks"]] == [75, 150, 300, None]

    assert (mayor_350["desde_kwh_mes"], mayor_350["hasta_kwh_mes"]) == (350, None)
    assert mayor_350["cuota"] == 3944.25564
    assert precios(mayor_350) == [270.98873, 440.80713]
    assert [block["hasta_kwh"] for block in mayor_350["blocks"]] == [350, None]


def test_cut_real_noviembre_templadas_calidas(noviembre: dict) -> None:
    """Noviembre: otro código, otro corte (200 kWh/mes) y 3 bloques por tramo."""
    fila = select_row(noviembre, zona="templadas calidas", subsidio=True, caracteristica="urbano")

    assert fila is not None
    assert fila["codigo"] == "1AD"
    assert fila["pagina"] == 4
    assert fila["cuota"] == 4088.68426

    hasta_200, mayor_200 = fila["tramos"]
    assert (hasta_200["desde_kwh_mes"], hasta_200["hasta_kwh_mes"]) == (0, 200)
    assert precios(hasta_200) == [146.61859, 170.37809, 270.15151]
    assert [block["hasta_kwh"] for block in hasta_200["blocks"]] == [75, 150, None]

    assert (mayor_200["desde_kwh_mes"], mayor_200["hasta_kwh_mes"]) == (200, None)
    assert precios(mayor_200) == [186.41163, 376.06673, 452.76936]
    assert [block["hasta_kwh"] for block in mayor_200["blocks"]] == [200, 300, None]


def test_cut_real_el_codigo_cambia_pero_la_seccion_no(octubre: dict, noviembre: dict) -> None:
    """La misma sección da códigos distintos en octubre y en noviembre."""
    buscar = {"subsidio": True, "caracteristica": "urbano"}
    zonas = ("muy calidas", "calidas", "templadas calidas")

    assert [select_row(octubre, zona=zona, **buscar)["codigo"] for zona in zonas] == ["1AE", "1AF", "1AG"]
    assert [select_row(noviembre, zona=zona, **buscar)["codigo"] for zona in zonas] == ["1AB", "1AC", "1AD"]
    # Y los códigos de octubre no existen en noviembre.
    assert "1AG" not in noviembre["rows"]
    assert "1AD" not in octubre["rows"]


@pytest.mark.parametrize(
    ("mes", "codigo", "cuota", "bloques"),
    [
        ("octubre", "1BA", 5521.95790, [267.06601, 306.57296, 453.32428, 498.86093]),
        ("noviembre", "1BA", 5724.15796, [272.66628, 313.61987, 465.74485, 512.94894]),
    ],
)
def test_cut_real_fila_rural(mes: str, codigo: str, cuota: float, bloques: list[float]) -> None:
    """Rural sin subsidio: comparte el encabezado pero tiene su propia fila."""
    fila = select_row(cut(mes), subsidio=False, caracteristica="rural")

    assert fila["codigo"] == codigo
    assert fila["cuota"] == cuota
    assert precios(fila["tramos"][0]) == bloques


@pytest.mark.parametrize(
    ("mes", "codigo", "cuota", "bloques"),
    [
        ("octubre", "1DA", 3944.25564, [170.37069, 190.38331]),
        ("noviembre", "1DA", 4088.68426, [172.43022, 193.17566]),
    ],
)
def test_cut_real_jubilados(mes: str, codigo: str, cuota: float, bloques: list[float]) -> None:
    """Jubilados: dos bloques y tope propio de 120 kWh/mes."""
    fila = select_row(cut(mes), subsidio=False, grupo="jubilados", caracteristica="urbano")

    assert fila["codigo"] == codigo
    assert fila["cuota"] == cuota
    assert (fila["desde_kwh_mes"], fila["hasta_kwh_mes"]) == (0, 120)
    assert precios(fila["tramos"][0]) == bloques


def test_cut_real_octubre_rural_nocturno_sin_cuota(octubre: dict) -> None:
    """Rural nocturno no tiene cuota de servicio: 0, no None."""
    fila = select_row(octubre, subsidio=False, caracteristica="rural - nocturno")

    assert fila["codigo"] == "1CA"
    assert fila["cuota"] == 0.0
    assert precios(fila["tramos"][0]) == [208.80206, 228.55553, 301.93119, 324.69952]


def test_cut_real_octubre_tarifa_social(octubre: dict) -> None:
    """Tarifa Social 1 (dos tramos) y Tarifa Social 2 (importe fijo)."""
    social_1 = select_row(
        octubre, subsidio=False, grupo="tarifa social", caracteristica="urbano", descripcion="Provincial 1"
    )
    assert social_1["codigo"] == "1FA"
    assert social_1["cuota"] == 3944.25564
    assert precios(social_1["tramos"][0]) == [160.24876, 174.54347, 215.42086, 295.67262]
    assert precios(social_1["tramos"][1]) == [206.30332, 295.67262, 440.80713]

    social_2 = select_row(
        octubre, subsidio=False, grupo="tarifa social", caracteristica="urbano", descripcion="Provincial 2"
    )
    assert social_2["codigo"] == "1HA"
    assert social_2["cuota"] == 31065.06914
    assert precios(social_2["tramos"][0]) == [0.0]


def test_cut_real_octubre_uso_colectivo_y_electrodependiente(octubre: dict) -> None:
    """Uso colectivo tiene bloques propios (150/300/500) y electrodependiente, todo en 0."""
    colectivo = select_row(octubre, subsidio=False, grupo="uso colectivo")
    assert colectivo["codigo"] == "1QA"
    assert colectivo["cuota"] == 3944.25564
    assert [block["hasta_kwh"] for block in colectivo["blocks"]] == [150, 300, 500, None]
    assert precios(colectivo["tramos"][0]) == [247.64470, 270.56492, 366.81394, 440.80713]

    electro = select_row(octubre, subsidio=False, grupo="electrodependiente", caracteristica="urbano")
    assert electro["codigo"] == "1YA"
    assert electro["cuota"] == 0.0
    assert precios(electro["tramos"][0]) == [0.0, 0.0, 0.0, 0.0]


@pytest.mark.parametrize(
    ("mes", "valores"),
    [
        (
            "octubre",
            [
                547.71516,
                1357.74789,
                5547.26837,
                9065.45381,
                13590.43347,
                18400.95542,
                22766.15558,
                27366.91844,
                56407.28940,
                80581.84272,
            ],
        ),
        (
            "noviembre",
            [
                571.59956,
                1416.95568,
                5789.17010,
                9460.77433,
                14183.07642,
                19203.37255,
                23758.92757,
                28560.31756,
                58867.06250,
                84095.80433,
            ],
        ),
    ],
)
def test_cut_real_cap(mes: str, valores: list[float]) -> None:
    """Las 10 bandas de CAP salen con el primer número de la fila.

    En el PDF la columna de impuestos comparte renglón con la tabla de CAP,
    así que la fila trae más números que el valor de la banda.
    """
    bands = cut(mes)["cap_bands"]

    assert [band["valor"] for band in bands] == valores
    assert bands[0] == {"desde": 0, "hasta": 120, "valor": valores[0]}
    assert bands[1] == {"desde": 121, "hasta": 240, "valor": valores[1]}
    assert bands[-1] == {"desde": 5001, "hasta": 999999, "valor": valores[-1]}


@pytest.mark.parametrize("mes", MESES)
def test_cut_real_todas_las_filas_tienen_cuota_y_bloques(mes: str) -> None:
    """Ninguna fila queda vacía: todas traen cuota y al menos un bloque."""
    parsed = cut(mes)

    sin_cuota = [codigo for codigo, row in parsed["rows"].items() if row["cuota"] is None]
    sin_bloques = [codigo for codigo, row in parsed["rows"].items() if not row["blocks"]]
    sin_tramos = [codigo for codigo, row in parsed["rows"].items() if not row["tramos"]]

    assert sin_cuota == []
    assert sin_tramos == []
    # Tarifa Social 2 es un importe fijo: en noviembre la fila es sólo la cuota.
    assert all(parsed["rows"][codigo]["grupo"] == "tarifa social" for codigo in sin_bloques)

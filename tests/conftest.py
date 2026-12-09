"""Surface pytest failures as GitHub Actions annotations (plus shared fixtures).

The Actions log bodies cannot be fetched through the API from this
environment (the blob storage host is unreachable), so without these
annotations a failing pytest job would be completely opaque: every
collection/setup/call failure becomes a ::error annotation on the check
run instead.

Fase 8a: también vive acá el **CUT sintético** (texto + PDF generado al vuelo)
que usan los tests del parser y del servicio de importación. Es inventado: la
forma replica la del cuadro tarifario real (filas, zonas, bandas de CAP,
impuestos) pero ningún número sale de una factura del usuario.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

# GitHub cuts annotation messages at ~4096 chars: keep the head of the failure.
_MAX = 3800

# Log record prefixes (logging default "ERROR:" and caplog's "ERROR    ").
_LEVEL = re.compile(r"^(CRITICAL|ERROR|WARNING|INFO|DEBUG)[:\s]")


def _annotate(kind: str, text: str) -> None:
    # Workflow commands are single-line: lead with a newline (pytest's progress
    # characters share the line) and encode the traceback's newlines as %0A.
    body = text[:_MAX].replace("\r\n", "\n").replace("\r", "").replace("\n", "%0A")
    print(f"\n::error::{kind}: {body}", flush=True)


def pytest_collectreport(report: Any) -> None:
    if report.failed:
        _annotate(f"collect {report.nodeid}", str(report.longrepr))


def pytest_exception_interact(node: Any, call: Any, report: Any) -> None:
    if report.outcome != "failed":
        return
    excinfo = getattr(call, "excinfo", None)
    if excinfo is not None:
        repr_body = str(excinfo.getrepr(style="short"))
    else:
        repr_body = str(report.longrepr)
    # Bloques de log ERROR primero: los fallos de setup de HA sólo aparecen
    # ahí (los cuerpos de log de Actions no se pueden descargar) y el resto del
    # capturado (SQL de migración, INFO…) se descarta para no comerse el límite.
    captured_lines: list[str] = []
    for _title, content in report.sections:
        in_error_block = False
        for line in content.splitlines():
            if not line:
                continue
            if match := _LEVEL.match(line):
                in_error_block = match.group(1) in ("CRITICAL", "ERROR")
                if not in_error_block:
                    continue
            if in_error_block:
                captured_lines.append(line)
    body = "\n".join(captured_lines)
    prefix = f"{body}\n--- traceback ---\n" if body else ""
    # El final del repr lleva la excepción real ("E ..."): recortar por el
    # inicio si no entra entero en el límite de la anotación.
    budget = _MAX - len(prefix) - 40
    if budget > 0 and len(repr_body) > budget:
        repr_body = "...(inicio recortado)...\n" + repr_body[-budget:]
    _annotate(f"{node.nodeid} [{report.when}]", f"{prefix}{repr_body}")


def pytest_terminal_summary(terminalreporter: Any, exitstatus: int, config: Any) -> None:
    """Publish the pass/fail counts: green runs have no other readable signal."""
    parts = [
        f"{len(terminalreporter.stats.get(outcome, []))} {outcome}"
        for outcome in ("passed", "failed", "skipped", "error", "xfailed", "xpassed")
        if terminalreporter.stats.get(outcome)
    ]
    body = ", ".join(parts) or "no tests"
    print(f"\n::notice::pytest exit={exitstatus}: {body}", flush=True)


# --------------------------------------------------------------- CUT sintético

CUT_PAGES: list[list[str]] = [
    [
        "EMPRESA PROVINCIAL DE LA ENERGÍA DE SANTA FE",
        "CUADRO TARIFARIO UNICO (CUT)",
        "Vigencia: 01/10/2026 - Octubre 2026",
        "TARIFA 1 - PEQUEÑAS DEMANDAS - USO RESIDENCIAL Y GENERAL",
        "",
        "TARIFA 1 SIN SUBSIDIO",
        "Categoría Cargo fijo $/mes Primeros 75 kWh Siguientes 75 kWh Siguientes 150 kWh Excedente de 300 kWh",
        "1AA Residencial urbano 3.829,89 240,6421 262,3344 289,1122 312,7788",
        "1BA Residencial rural 4.112,33 245,1100 268,0011 295,2233 318,4455",
        "1CA Residencial rural nocturno 4.112,33 198,7766 215,4433 238,1122 255,6677",
        "1NA Oficial nacional 3.829,89 240,6421 262,3344 289,1122 312,7788",
        "1OA Oficial provincial 3.829,89 240,6421 262,3344 289,1122 312,7788",
        "1PA Oficial municipal 3.829,89 240,6421 262,3344 289,1122 312,7788",
    ],
    [
        "TARIFA 1 CON SUBSIDIO (Decreto Nacional 943/2025)",
        "Categoría Cargo fijo $/mes Primeros 75 kWh Siguientes 75 kWh Siguientes 150 kWh Excedente de 300 kWh",
        "ZONAS MUY CÁLIDAS",
        "1AE Residencial hasta 350 kWh/mes 3.829,89 100,1111 110,2222 120,3333 312,7788",
        "1AE Residencial mayor a 350 kWh/mes 3.829,89 130,4444 140,5555 150,6666 312,7788",
        "ZONAS CÁLIDAS",
        "1AF Residencial hasta 350 kWh/mes 3.829,89 105,1111 115,2222 125,3333 312,7788",
        "1AF Residencial mayor a 350 kWh/mes 3.829,89 135,4444 145,5555 155,6666 312,7788",
        "ZONAS TEMPLADAS CÁLIDAS",
        "1AG Residencial hasta 350 kWh/mes 3.829,89 110,1111 120,2222 130,3333 312,7788",
        "1AG Residencial mayor a 350 kWh/mes 3.829,89 140,4444 150,5555 160,6666 312,7788",
    ],
    [
        "JUBILADOS Y PENSIONADOS",
        "1DA Jubilados urbano hasta 120 kWh/mes 1.914,94 95,1234",
        "1EA Jubilados rural hasta 120 kWh/mes 2.056,16 98,5678",
        "TARIFA SOCIAL - Decreto Provincial 449/2011",
        "Bonificación sobre el consumo bimestral según el alcance del decreto.",
    ],
    [
        "NOTAS",
        "Los valores no incluyen impuestos ni la Cuota de Alumbrado Público.",
        "Los bloques se prorratean por días cuando el período abarca dos cuadros.",
    ],
    [
        "CUOTA DE ALUMBRADO PÚBLICO (CAP) - $/mes según consumo bimestral",
        "0 - 120 kWh 540,39",
        "121 - 240 kWh 1.339,59",
        "241 - 300 kWh 5.473,08",
        "301 - 450 kWh 8.944,22",
        "451 - 599 kWh 9.512,77",
        "600 - 999 kWh 11.004,31",
        "1000 - 1400 kWh 13.221,65",
        "1401 - 2800 kWh 17.880,44",
        "2801 - 5000 kWh 22.117,90",
        "5001 y mas kWh 27.544,12",
        "IMPUESTOS Y TASAS",
        "I.V.A. 21% consumidor final / 27% responsable inscripto",
        "Ley 12692 Energías Renovables 230,81 $/mes",
        "Ley 6604 Impuesto provincial 1,5%",
        "Ley 7797 Tasa municipal 6% (con excepciones)",
    ],
]

CUT_TEXT = "\n".join("\n".join(page) + "\n\f" for page in CUT_PAGES)

# `fileHash` de los PDFs publicados (inventados, con la forma de los reales).
CUT_HASH_OCTUBRE = "5acb3ae9-59e6-4c7b-a2b1-cad481ff0f7f"
CUT_HASH_SEPTIEMBRE = "1a2b3c4d-5e6f-7a8b-9c0d-1e2f3a4b5c6d"


def _pdf_escape(line: str) -> str:
    return line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def build_pdf(pages: list[list[str]]) -> bytes:
    """PDF mínimo y válido (Helvetica/WinAnsi) con una línea de texto por renglón.

    Evita depender de un binario de prueba en el repo: el CUT sintético se
    genera en memoria y pdfminer lo lee igual que a un PDF real.
    """
    objects: list[bytes] = []
    page_ids = [4 + 2 * index for index in range(len(pages))]
    content_ids = [5 + 2 * index for index in range(len(pages))]

    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode("ascii"))
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    for index, lines in enumerate(pages):
        objects.append(
            (
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                "/Resources << /Font << /F1 3 0 R >> >> "
                f"/Contents {content_ids[index]} 0 R >>"
            ).encode("ascii")
        )
        body = ["BT", "/F1 9 Tf", "13 TL", "1 0 0 1 36 756 Tm"]
        for line in lines:
            body.append(f"({_pdf_escape(line)}) Tj")
            body.append("T*")
        body.append("ET")
        # WinAnsiEncoding == cp1252: así los acentos sobreviven la extracción.
        stream = "\n".join(body).encode("cp1252", "replace")
        objects.append(b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"\nendstream")

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode("ascii") + obj + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode("ascii")
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode("ascii")
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n".encode("ascii")
    return bytes(out)


@pytest.fixture
def cut_text() -> str:
    """Texto del CUT sintético (sin pasar por el PDF)."""
    return CUT_TEXT


@pytest.fixture
def cut_pdf() -> bytes:
    """CUT sintético de 5 páginas como PDF en memoria."""
    return build_pdf(CUT_PAGES)


# --------------------------------------------------- listado de la página (9)

# La página de la EPE es Astro: serializa las props de cada archivo dentro de
# un atributo HTML, con las comillas escapadas como `&quot;`. Esto reproduce esa
# forma con dos cuadros residenciales (septiembre y octubre) y uno NO
# residencial, que el parser tiene que ignorar.
CUT_PAGE_ITEMS = [
    ("263", "Cuadro Tarifario Octubre 2026", "CUT_Residencial_Octubre_2026.pdf", CUT_HASH_OCTUBRE),
    ("262", "Cuadro Tarifario Septiembre 2026", "CUT_Residencial_Septiembre_2026.pdf", CUT_HASH_SEPTIEMBRE),
    (
        "261",
        "Cuadro Tarifario No Residencial Octubre 2026",
        "CUT_No_Residencial_Octubre_2026.pdf",
        "99999999-8888-7777-6666-555555555555",
    ),
]


def build_cut_page(items: list[tuple[str, str, str, str]] | None = None) -> str:
    """HTML sintético de la página de cuadros tarifarios (props escapadas)."""
    props = ",".join(
        "[0,{"
        f"&quot;id&quot;:[0,&quot;{id_}&quot;],"
        f"&quot;title&quot;:[0,&quot;{title}&quot;],"
        f"&quot;fileName&quot;:[0,&quot;{file_name}&quot;],"
        f"&quot;fileHash&quot;:[0,&quot;{file_hash}&quot;]"
        "}]"
        for id_, title, file_name, file_hash in (CUT_PAGE_ITEMS if items is None else items)
    )
    return (
        "<!DOCTYPE html><html><head><title>Usuarios</title></head><body>"
        "<h1>Cuadros tarifarios</h1>"
        f'<astro-island uid="Z1xk" props="{{&quot;files&quot;:[1,[{props}]]}}"></astro-island>'
        "</body></html>"
    )


@pytest.fixture
def cut_page() -> str:
    """Página sintética con 2 CUT residenciales y 1 no residencial."""
    return build_cut_page()

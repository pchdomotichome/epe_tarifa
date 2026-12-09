"""Parser del Cuadro Tarifario Único (CUT) de la EPE — Fase 8a.

Este módulo **sólo lee** el PDF del CUT y devuelve su contenido estructurado:
no toca la tarifa vigente ni ningún cálculo (eso es la Fase 8b). Es Python
puro (sin imports de Home Assistant) para poder testearse aislado, y la
importación de ``pdfminer.six`` es perezosa, dentro de la función.

El CUT real es una tabla por página y ``extract_text()`` plano no sirve: las
etiquetas salen en un bloque y los números en otro. Por eso la extracción
reconstruye las **filas visuales por página** (agrupa por ``y`` con tolerancia
de 2 pt, ordena por ``x`` y une las celdas con tres espacios), igual que el
parser de facturas. Sobre esas filas:

- un **sub-bloque** de la tabla ("Residencial hasta 20 kW", "Rural",
  "Jubilados y Pensionados", "Tarifa Social…", "Electrodependiente") tiene
  UNA fila numérica que comparten TODOS sus códigos, estén antes o después
  de ella; el sub-bloque termina cuando se repite una característica
  ("Urbano" otra vez) o cuando aparece otro encabezado o título;
- el encabezado dice qué columnas tiene cada tramo ("Cuota de · Primeros
  75 · Siguientes 75 · Siguientes 150 · Excedente de" + otro juego para
  "Mayor a X kWh/mes"), y con eso se parte la fila numérica en tramos. El
  número de columnas cambia por página y por mes, así que se lee: no se
  supone.

**El código de fila no es estable entre meses** (en octubre las zonas con
subsidio son 1AE/1AF/1AG y en noviembre 1AB/1AC/1AD): cada fila se guarda con
su sección (``zona`` + ``subsidio`` + ``grupo`` + ``caracteristica``) y
:func:`select_row` permite buscarla por esos atributos en vez de por código.
``zona`` y las búsquedas van normalizadas (minúsculas y sin acentos).

Forma del resultado de :func:`parse_cut_pdf` / :func:`parse_cut_text`::

    {
      "month": "2026-10", "vigencia": "2026-10-01",
      "rows": {
        "1AG": {
          "codigo": "1AG", "caracteristica": "Urbano",
          "descripcion": "Residencial hasta 20 kW",
          "zona": "templadas calidas", "subsidio": True, "grupo": None,
          "cuota": 3944.25564,                       # tramo 1
          "blocks": [{"hasta_kwh": 75, "precio": 142.23411}, ...],
          "desde_kwh_mes": 0, "hasta_kwh_mes": 350,
          "tramos": [{...}, {...}],                  # "hasta 350" y "mayor a 350"
          "pagina": 4,
        },
      },
      "cap_bands": [{"desde": 0, "hasta": 120, "valor": 547.71516}, ...],
      "taxes": {"pct_iva": 21.0, "pct_iva_27": 27.0, "ley12692": 230.81,
                "pct_6604": 1.5, "pct_7797": 6.0},
      "errors": [], "warnings": [], "chars": 12903,
    }

Convenciones:

- ``hasta_kwh`` de cada bloque es el **tope acumulado mensual** del tramo tal
  como lo imprime el CUT (75 / 150 / 300 y ``None`` para el excedente). El CUT
  es mensual: la conversión a bimestral es del cálculo, no del parser.
- Los valores vienen en formato argentino (``3.944,25564`` → ``3944.25564``).
- Nada de esto lanza excepciones: lo que no se pudo leer vale ``None`` (o
  lista/dict vacío) y el motivo queda en ``errors`` / ``warnings``.
"""

from __future__ import annotations

import io
import logging
import re
import unicodedata
from html import unescape
from collections.abc import Mapping
from typing import Any

_LOGGER = logging.getLogger(__name__)

# Topes acumulados (kWh/mes) cuando el encabezado del PDF no se puede leer.
DEFAULT_BLOCK_LIMITS: tuple[int | None, ...] = (75, 150, 300, None)

# Tolerancia vertical (pt) para considerar que dos celdas son la misma fila.
ROW_TOLERANCE = 2.0

TAX_KEYS = ("pct_iva", "pct_iva_27", "ley12692", "pct_6604", "pct_7797")

# Centinela: la celda del encabezado no es una columna de precio.
_SIN_COLUMNA: Any = object()

_MESES = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}

# Montos y precios: coma decimal y al menos dos decimales (1.357,74789 /
# 230,81). Los enteros sueltos son etiquetas (350 kWh, 2026) y "2,2 kW" —
# potencia contratada, un decimal — tampoco es un valor de la tabla.
_NUMBER = re.compile(r"\d{1,3}(?:\.\d{3})+,\d{2,}|\d+,\d{2,}")
_PERCENT = re.compile(r"(\d{1,3}(?:,\d+)?)\s*%")
_CODE = re.compile(r"\b(1[A-Z]{2})\b")
_DATE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
_ISO_MONTH = re.compile(r"\b(\d{4})-(\d{2})\b")
_CODIGO_FACTURA = re.compile(r"^\s*(1[A-Za-z]{2})\s*(\d)?\s*[-/ ]?\s*([A-Za-z]{1,2}\d?)?\s*$")

# Listado de la página (Astro serializa las props con las comillas escapadas:
# `&quot;fileName&quot;:[0,&quot;CUT_Residencial_Octubre_2026.pdf&quot;]`).
_PROP_FILE_NAME = re.compile(r'"fileName"\s*:\s*\[\s*0\s*,\s*"([^"]+?\.pdf)"', re.IGNORECASE)
_PROP_FILE_HASH = re.compile(r'"fileHash"\s*:\s*\[\s*0\s*,\s*"([^"]+?)"', re.IGNORECASE)
_PROP_TITLE = re.compile(r'"title"\s*:\s*\[\s*0\s*,\s*"([^"]*?)"', re.IGNORECASE)
# `CUT_Residencial_*`, nunca `CUT_No_Residencial_*` (que contiene la palabra).
_ES_RESIDENCIAL = re.compile(r"^cut[\W_]*residencial(?![a-záéíóúñ])", re.IGNORECASE)
_HASH_VALIDO = re.compile(r"^[A-Za-z0-9._-]{4,128}$")
_ANIO = re.compile(r"\b(20\d{2})\b")
# Distancia máxima (caracteres) entre el `fileName` y el `fileHash` del mismo
# archivo: más lejos que eso ya es otro bloque de props.
_DISTANCIA_PROPS = 2000

# Encabezados de tabla: ninguna de estas líneas trae valores de tarifa.
_HEADER_WORDS = (
    "cuota de",
    "$/sum",
    "($/kwh)",
    "tipo de usuario",
    "caracteristica",
    "codigo",
    "tarifario",
    "kwh/mes",
    "kwh/bim",
    "$/mes",
    "cargo fijo",
    "primeros",
    "siguientes",
    "excedente",
)
# Títulos que cierran el sub-bloque en curso.
_SECTION_WORDS = (
    "empresa provincial",
    "cuadro tarifario",
    "consumos registrados",
    "tarifa residencial",
    "tarifa social",
    "tarifa electrodependiente",
    "localidades",
    "alumbrado",
    "impuestos",
    "zonas ",
    "jubilados",
    "sin subsidio",
    "con subsidio",
)
_GRUPOS = (
    ("jubilad", "jubilados"),
    ("tarifa social", "tarifa social"),
    ("electrodependiente", "electrodependiente"),
    ("uso colectivo", "uso colectivo"),
)

_SPLIT_COLUMNS = re.compile(r"(?i)(?=cuota de|primeros|siguientes|proximos|excedente)")
_TRAMO_HASTA = re.compile(r"hasta\s+(\d{1,6})\s*kwh")
_TRAMO_MAYOR = re.compile(r"(?:mayor(?:es)?\s+a|mas\s+de|superior(?:es)?\s+a)\s+(\d{1,6})\s*kwh")
_SOLO_TRAMO = re.compile(r"^(?:hasta|mayor(?:es)?\s+a|mas\s+de)\s+(\d{1,6})$")
_CAP_RANGE = re.compile(r"^(\d{1,6})\s*[-–—]\s*(\d{1,6})\b")
_CAP_OPEN = re.compile(r"^(\d{1,6})\s*(?:[-–—]\s*)?(?:\+|[yo]\s+mas|en\s+adelante|[yo]\s+superior)")


def _sin_acentos(text: str) -> str:
    """Minúsculas sin acentos: todas las búsquedas por palabra clave usan esto."""
    norm = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in norm if not unicodedata.combining(ch)).lower()


def _to_float(raw: str) -> float | None:
    """``"3.944,25564"`` → ``3944.25564``; ``None`` si no es un número del CUT."""
    try:
        return float(raw.replace(".", "").replace(",", "."))
    except (AttributeError, ValueError):
        return None


def _numbers(text: str) -> list[float]:
    values: list[float] = []
    for raw in _NUMBER.findall(text or ""):
        value = _to_float(raw)
        if value is not None:
            values.append(value)
    return values


def _percents(text: str) -> list[float]:
    values: list[float] = []
    for raw in _PERCENT.findall(text or ""):
        value = _to_float(raw) if "," in raw else float(raw)
        if value is not None:
            values.append(value)
    return values


def _clean_lines(text: str) -> list[str]:
    """Líneas no vacías, conservando la separación entre celdas.

    Los espacios dentro de una celda se colapsan, pero la separación de
    columnas (dos o más espacios) se normaliza a tres y se mantiene: en los
    encabezados partidos en varias filas (Tarifa Social 2) es el único dato
    que dice cuántas columnas hay.
    """
    lines: list[str] = []
    for raw in (text or "").replace("\xa0", " ").replace("\f", " ").split("\n"):
        celdas = [" ".join(celda.split()) for celda in re.split(r"\s{2,}", raw.strip())]
        line = "   ".join(celda for celda in celdas if celda)
        if line:
            lines.append(line)
    return lines


def _pages(text: str) -> list[list[str]]:
    """Páginas del CUT (el separador es el salto de página de la extracción)."""
    return [lines for lines in (_clean_lines(page) for page in (text or "").split("\f")) if lines]


# --------------------------------------------------------------- extracción


def extract_cut_text(data: bytes) -> str:
    """Filas visuales del PDF, una por línea y páginas separadas por ``\\f``.

    Agrupa las líneas de texto por coordenada ``y`` **dentro de cada página**
    (tolerancia :data:`ROW_TOLERANCE`), las ordena por ``x`` y une las celdas
    con tres espacios. Devuelve ``""`` si pdfminer no está o el PDF es ilegible.
    """
    text, _error = _extract_text(data)
    return text


def _extract_text(data: bytes) -> tuple[str, str | None]:
    if not data:
        return "", "pdf vacío"
    try:
        from pdfminer.high_level import extract_pages
        from pdfminer.layout import LTTextContainer
    except ImportError as exc:
        return "", f"pdfminer.six no instalado ({exc})"
    try:
        pages: list[str] = []
        for layout in extract_pages(io.BytesIO(data)):
            cells: list[tuple[float, float, str]] = []
            for element in layout:
                if not isinstance(element, LTTextContainer):
                    continue
                for line in element:
                    cell = " ".join(line.get_text().split())
                    if cell:
                        cells.append(((line.y0 + line.y1) / 2.0, line.x0, cell))
            pages.append("\n".join(_visual_rows(cells)))
        return "\n\f\n".join(pages), None
    except Exception as exc:  # pdfminer lanza de todo con PDFs rotos
        _LOGGER.exception("epe_tarifa: pdfminer no pudo leer el PDF del CUT")
        return "", f"pdf ilegible ({type(exc).__name__}: {exc})"


def _visual_rows(cells: list[tuple[float, float, str]]) -> list[str]:
    """Celdas ``(y, x, texto)`` → filas de texto ordenadas de arriba a abajo."""
    rows: list[str] = []
    current: list[tuple[float, str]] = []
    anchor: float | None = None
    for y, x, cell in sorted(cells, key=lambda item: (-item[0], item[1])):
        if anchor is None or abs(y - anchor) <= ROW_TOLERANCE:
            anchor = y if anchor is None else anchor
            current.append((x, cell))
            continue
        rows.append("   ".join(text for _x, text in sorted(current)))
        current = [(x, cell)]
        anchor = y
    if current:
        rows.append("   ".join(text for _x, text in sorted(current)))
    return rows


# --------------------------------------------------------------------- mes


def _parse_month(pages: list[list[str]]) -> tuple[str | None, str | None]:
    """Mes de vigencia (``YYYY-MM``) y la fecha completa si el PDF la trae."""
    fallback: str | None = None
    for line in [line for page in pages for line in page]:
        low = _sin_acentos(line)
        vigencia = any(key in low for key in ("vigencia", "vigente", "a partir del", "registrados desde"))
        if match := _DATE.search(line):
            day, month, year = (int(group) for group in match.groups())
            if 1 <= month <= 12 and 1 <= day <= 31:
                if vigencia:
                    return f"{year:04d}-{month:02d}", f"{year:04d}-{month:02d}-{day:02d}"
                fallback = fallback or f"{year:04d}-{month:02d}"
        for name, number in _MESES.items():
            if name not in low:
                continue
            if year_match := re.search(rf"{name}\s*(?:de\s*)?(\d{{4}})", low):
                value = f"{int(year_match.group(1)):04d}-{number:02d}"
                if vigencia:
                    day_match = re.search(rf"(\d{{1,2}})\s*(?:de\s*)?{name}", low)
                    day = int(day_match.group(1)) if day_match else 1
                    return value, f"{value}-{min(max(day, 1), 31):02d}"
                fallback = fallback or value
        if match := _ISO_MONTH.search(line):
            fallback = fallback or f"{match.group(1)}-{match.group(2)}"
    return fallback, None


# --------------------------------------------------------------- encabezados


def _is_header(line: str) -> bool:
    low = _sin_acentos(line).strip()
    if _SOLO_TRAMO.match(low):  # "Hasta 500" con el "kWh/mes" en la fila de abajo
        return True
    return any(word in low for word in _HEADER_WORDS)


def _is_section(line: str) -> bool:
    low = _sin_acentos(line)
    return any(word in low for word in _SECTION_WORDS)


def _parse_header_block(lines: list[str]) -> list[dict[str, Any]]:
    """Tramos del encabezado: topes acumulados y qué columnas ocupa cada uno.

    ``"Cuota de · Primeros 75 · Siguientes 75 · Siguientes 150 · Excedente de ·
    Cuota de · Primeros 350 · Excedente de"`` → dos tramos de 5 y 3 columnas
    con topes ``[75, 150, 300, None]`` y ``[350, None]``.

    Cada tramo guarda en ``slots`` la posición de sus columnas dentro de la
    fila numérica. Normalmente son consecutivas, pero la Tarifa Social 2
    imprime las dos cuotas juntas y después los dos precios
    (``31.065,06914 · 31.065,06914 · 0,00000 · 0,00000``), así que el orden
    hay que leerlo y no suponerlo.
    """
    ranges = _tramo_ranges(lines, 0)
    tramos = _header_agrupado(lines) or _header_intercalado(lines, len(ranges))
    while len(ranges) < len(tramos):
        ranges.append((None, None))
    for index, tramo in enumerate(tramos):
        tramo["columns"] = len(tramo["slots"])
        tramo["desde_kwh_mes"], tramo["hasta_kwh_mes"] = ranges[index]
    return tramos


def _header_agrupado(lines: list[str]) -> list[dict[str, Any]]:
    """Caso normal: una sola fila del encabezado trae todas las columnas."""
    spec_line = ""
    for line in lines:
        low = _sin_acentos(line)
        if "cuota de" in low and ("primeros" in low or "excedente" in low):
            spec_line = line
            break
    if not spec_line:
        return []

    tramos: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    slot = 0
    for part in _SPLIT_COLUMNS.split(spec_line):
        low = _sin_acentos(part).strip()
        if not low:
            continue
        if low.startswith("cuota de"):
            current = {"limits": [], "cuota": True, "slots": [slot]}
            tramos.append(current)
            slot += 1
            continue
        if current is None:
            current = {"limits": [], "cuota": False, "slots": []}
            tramos.append(current)
        limite = _limite_de_columna(low, current["limits"])
        if limite is _SIN_COLUMNA:
            continue
        current["limits"].append(limite)
        current["slots"].append(slot)
        slot += 1
    return tramos


def _header_intercalado(lines: list[str], count: int) -> list[dict[str, Any]]:
    """Tarifa Social 2: las cuotas en una fila y los títulos de precio en otra.

    Con ``count`` tramos, ``count`` celdas "Cuota de" y un número de títulos
    de precio múltiplo de ``count``, las columnas quedan ``cuota₁ · cuota₂ ·
    precio₁ · precio₂``.
    """
    cuotas = 0
    precios: list[int | None] = []
    for line in lines:
        celdas = [celda.strip() for celda in re.split(r"\s{2,}", _sin_acentos(line)) if celda.strip()]
        if not celdas or not all(
            celda.startswith(("cuota de", "primeros", "siguientes", "proximos", "excedente")) for celda in celdas
        ):
            continue
        for celda in celdas:
            if celda.startswith("cuota de"):
                cuotas += 1
                continue
            limite = _limite_de_columna(celda, precios)
            precios.append(None if limite is _SIN_COLUMNA else limite)
    if count < 1 or cuotas != count or len(precios) < count:
        return []

    por_tramo = len(precios) // count
    tramos: list[dict[str, Any]] = []
    for index in range(count):
        inicio = index * por_tramo
        fin = len(precios) if index == count - 1 else inicio + por_tramo
        tramos.append(
            {
                "limits": precios[inicio:fin],
                "cuota": True,
                "slots": [index, *range(cuotas + inicio, cuotas + fin)],
            }
        )
    return tramos


def _limite_de_columna(low: str, previos: list[int | None]) -> Any:
    """``"siguientes 150"`` → tope acumulado; ``"excedente de"`` → ``None``."""
    if low.startswith("excedente"):
        return None
    if not low.startswith(("primeros", "siguientes", "proximos")):
        return _SIN_COLUMNA
    match = re.search(r"(\d{1,6})", low.replace(".", ""))
    if match is None:
        # "Primeros" con el tamaño impreso en otra fila del encabezado.
        return None
    size = int(match.group(1))
    previous = previos[-1] if previos else None
    return size if low.startswith("primeros") or previous is None else previous + size


def _tramo_ranges(lines: list[str], count: int) -> list[tuple[int | None, int | None]]:
    """``"Hasta 350 kWh/mes   Mayor a 350 kWh/mes"`` → ``[(0, 350), (350, None)]``."""
    ranges: list[tuple[int | None, int | None]] = []
    for line in lines:
        low = _sin_acentos(line).strip()
        if suelto := _SOLO_TRAMO.match(low):
            ranges.append((0, int(suelto.group(1))) if low.startswith("hasta") else (int(suelto.group(1)), None))
            continue
        for match in re.finditer(r"(hasta|mayor(?:es)?\s+a|mas\s+de)\s+(\d{1,6})\s*kwh", low):
            value = int(match.group(2))
            ranges.append((0, value) if match.group(1) == "hasta" else (value, None))
    while len(ranges) < count:
        ranges.append((None, None))
    return ranges[:count] if count else ranges


# ------------------------------------------------------------------- filas


def _codes_in_line(line: str) -> tuple[str, list[tuple[str, str]]]:
    """Prefijo de la línea y los códigos con su característica.

    ``"Jubilados y Pensionados   1DA   Urbano"`` → ``("Jubilados y
    Pensionados", [("1DA", "Urbano")])``.
    """
    matches = list(_CODE.finditer(line))
    if not matches:
        return line.strip(), []
    prefix = " ".join(line[: matches[0].start()].split()).strip(" .:;-—|")
    codes: list[tuple[str, str]] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(line)
        label = line[match.end() : end]
        label = _NUMBER.sub("", label)
        codes.append((match.group(1), " ".join(label.split()).strip(" .:;-—|")))
    return prefix, codes


def _blocks(precios: list[float], limits: list[int | None]) -> list[dict[str, Any]]:
    """Bloques ``{hasta_kwh, precio}``; el último precio siempre queda abierto."""
    blocks: list[dict[str, Any]] = []
    for index, precio in enumerate(precios):
        blocks.append({"hasta_kwh": limits[index] if index < len(limits) else None, "precio": precio})
    if blocks:
        blocks[-1]["hasta_kwh"] = None
    return blocks


def _split_tramos(values: list[float], specs: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str | None]:
    """Parte la fila numérica en tramos según las columnas del encabezado.

    Si las columnas no cuadran con los valores (p. ej. jubilados, que sólo
    usa las primeras columnas de una tabla de cuatro bloques), cae a un único
    tramo ``cuota + precios`` y lo reporta como advertencia.
    """
    specs = specs or [_spec_por_defecto()]
    total = sum(len(spec.get("slots") or ()) for spec in specs)
    if total == len(values) and total:
        tramos = [_tramo(spec, [values[slot] for slot in spec["slots"]]) for spec in specs]
        return tramos, None

    spec = specs[0]
    return [_tramo(spec, values)], f"columnas del encabezado ({total}) ≠ valores de la fila ({len(values)})"


def _spec_por_defecto() -> dict[str, Any]:
    limits = list(DEFAULT_BLOCK_LIMITS)
    return {"limits": limits, "cuota": True, "slots": list(range(len(limits) + 1))}


def _tramo(spec: dict[str, Any], chunk: list[float]) -> dict[str, Any]:
    con_cuota = bool(spec.get("cuota", True))
    return {
        "desde_kwh_mes": spec.get("desde_kwh_mes"),
        "hasta_kwh_mes": spec.get("hasta_kwh_mes"),
        "cuota": chunk[0] if con_cuota and chunk else None,
        "blocks": _blocks(chunk[1:] if con_cuota else list(chunk), list(spec.get("limits") or [])),
    }


def _descripcion(labels: list[str]) -> str | None:
    """Primera etiqueta con texto real del sub-bloque (no un tramo ni un número)."""
    for label in labels:
        low = _sin_acentos(label)
        if len(re.sub(r"[^a-z]", "", low)) < 3:
            continue
        if re.match(r"(hasta|mayor(?:es)?\s+a|mas\s+de)\s+\d", low):
            continue
        return " ".join(label.split())
    return None


def _grupo(texto: str) -> str | None:
    low = _sin_acentos(texto)
    for needle, nombre in _GRUPOS:
        if needle in low:
            return nombre
    return None


def _zona_de_linea(line: str) -> str | None:
    """``"Localidades TEMPLADAS CÁLIDAS - Zonas Bioambientales…"`` → ``"templadas calidas"``.

    La zona se devuelve normalizada (minúsculas, sin acentos) porque es la
    clave estable entre meses: los códigos de fila cambian, la zona no.
    """
    low = _sin_acentos(line)
    if low.startswith("localidades"):
        resto = line.strip()[len("Localidades") :]
        zona = re.split(r"\s+-\s+|\s+zonas?\s+bioambientales", resto.strip(), maxsplit=1)[0]
    elif low.startswith(("zona ", "zonas ")):
        zona = re.sub(r"^zonas?\s+", "", line.strip(), flags=re.IGNORECASE)
    else:
        return None
    zona = _sin_acentos(zona).strip(" .:-—")
    return zona or None


def _subsidio_de_linea(line: str) -> bool | None:
    low = _sin_acentos(line)
    if "sin subsidio" in low:
        return False
    if "con subsidio" in low or "subsidiad" in low or "bonificad" in low:
        return True
    return None


class _Group:
    """Sub-bloque de la tabla: códigos + la fila numérica que comparten."""

    __slots__ = ("codes", "labels", "specs", "values")

    def __init__(self, specs: list[dict[str, Any]]) -> None:
        self.codes: list[tuple[str, str, str]] = []
        self.values: list[float] = []
        self.labels: list[str] = []
        self.specs = specs


def _repetida(group: _Group, caracteristica: str) -> bool:
    buscada = _sin_acentos(caracteristica).strip()
    if not buscada:
        return False
    return any(_sin_acentos(previa).strip() == buscada for _codigo, previa, _prefijo in group.codes)


def _parse_page_rows(lines: list[str], page_number: int, warnings: list[str]) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    zona: str | None = None
    subsidio: bool | None = None
    specs: list[dict[str, Any]] = []
    header_buffer: list[str] = []
    group = _Group(specs)

    def flush(*, hereda: bool = True) -> None:
        """Cierra el sub-bloque. Las etiquetas sueltas (sin código todavía)
        pasan al siguiente, salvo que las corte un título de sección."""
        nonlocal group
        _emit_group(group, rows, zona, subsidio, page_number, warnings)
        heredadas = list(group.labels) if hereda and not group.codes else []
        group = _Group(specs)
        group.labels = heredadas

    for line in lines:
        prefix, codes = _codes_in_line(line)
        values = _numbers(line)
        if not codes and _is_header(line):
            flush()
            header_buffer.append(line)
            continue
        if header_buffer:
            parsed_specs = _parse_header_block(header_buffer)
            header_buffer = []
            if parsed_specs:
                specs = parsed_specs
                group.specs = specs
        if codes and values:
            flush()
            group.codes = [(code, caracteristica, prefix) for code, caracteristica in codes]
            group.values = values
            if prefix:
                group.labels.append(prefix)
            flush()
            continue
        if codes:
            for code, caracteristica in codes:
                # Cada característica ("Urbano", "Rural", …) aparece una sola
                # vez por sub-bloque: si se repite, empezó el siguiente. Es lo
                # que separa Tarifa Social 2 de Tarifa Social 1 en noviembre,
                # donde no hay encabezado en el medio.
                if _repetida(group, caracteristica):
                    flush()
                group.codes.append((code, caracteristica, prefix))
            if prefix:
                group.labels.append(prefix)
            continue
        if values:
            if group.values:
                flush()
            group.values = values
            etiqueta = " ".join(_NUMBER.sub("", line).split()).strip(" .:;-—|$")
            if etiqueta:
                group.labels.append(etiqueta)
            continue
        if _is_section(line):
            # Título de sección: cierra el sub-bloque y puede cambiar el
            # contexto (zona / con o sin subsidio). No es etiqueta de fila.
            flush(hereda=False)
            if (nueva := _zona_de_linea(line)) is not None:
                zona = nueva
            if (marca := _subsidio_de_linea(line)) is not None:
                subsidio = marca
            continue
        group.labels.append(line)

    flush()
    return rows


def _acotar_tramos(tramos: list[dict[str, Any]], etiqueta: str) -> None:
    """Aplica el rango propio del sub-bloque ("Hasta 120 kWh/mes" de jubilados).

    Manda sobre el del encabezado de la página: en las páginas con subsidio
    la tabla dice "Hasta 350 kWh/mes" pero la fila de jubilados sólo llega a
    120 kWh/mes.
    """
    low = _sin_acentos(etiqueta)
    hasta = _TRAMO_HASTA.search(low)
    mayor = _TRAMO_MAYOR.search(low)
    for tramo in tramos:
        if tramo.get("desde_kwh_mes") not in (None, 0):
            continue
        if hasta:
            tope = int(hasta.group(1))
            actual = tramo.get("hasta_kwh_mes")
            if actual is None or tope < actual:
                tramo["desde_kwh_mes"], tramo["hasta_kwh_mes"] = 0, tope
        elif mayor and tramo.get("hasta_kwh_mes") is None:
            tramo["desde_kwh_mes"] = int(mayor.group(1))


def _emit_group(
    group: _Group,
    rows: dict[str, dict[str, Any]],
    zona: str | None,
    subsidio: bool | None,
    page_number: int,
    warnings: list[str],
) -> None:
    if not group.codes:
        return
    caracteristicas = " ".join(caracteristica for _c, caracteristica, _p in group.codes)
    etiqueta = " ".join([*group.labels, caracteristicas])
    grupo = _grupo(etiqueta)
    tramos, aviso = _split_tramos(group.values, group.specs) if group.values else ([], "fila sin valores")
    descripcion = _descripcion(group.labels)

    _acotar_tramos(tramos, etiqueta)

    if aviso:
        warnings.append(f"{'/'.join(codigo for codigo, _c, _p in group.codes)}: {aviso}")
    for codigo, caracteristica, _prefix in group.codes:
        principal = tramos[0] if tramos else {}
        entry: dict[str, Any] = {
            "codigo": codigo,
            "caracteristica": caracteristica or None,
            "descripcion": descripcion,
            "zona": zona,
            "subsidio": bool(subsidio),
            "grupo": grupo,
            "cuota": principal.get("cuota"),
            "blocks": principal.get("blocks", []),
            "desde_kwh_mes": principal.get("desde_kwh_mes"),
            "hasta_kwh_mes": principal.get("hasta_kwh_mes"),
            "pagina": page_number,
        }
        existente = rows.get(codigo)
        if existente is None:
            entry["tramos"] = [dict(tramo) for tramo in tramos]
            rows[codigo] = entry
        else:
            existente["tramos"].extend(dict(tramo) for tramo in tramos)


# ---------------------------------------------------------------------- CAP


def _parse_cap_bands(pages: list[list[str]]) -> list[dict[str, Any]]:
    """Bandas de la Cuota de Alumbrado Público ($/mes por consumo bimestral).

    En el CUT real la tabla de CAP comparte la fila con la columna de
    impuestos (``"121 - 240   1.357,74789   Ley N° 12.692 … 230,81 $/mes"``):
    el valor es **el primer número** de la fila.
    """
    bands: list[dict[str, Any]] = []
    for lines in pages:
        if not any("alumbrado" in _sin_acentos(line) for line in lines):
            continue
        for line in lines:
            low = _sin_acentos(line)
            if match := _CAP_RANGE.match(low):
                desde, hasta = int(match.group(1)), int(match.group(2))
            elif match := _CAP_OPEN.match(low):
                desde, hasta = int(match.group(1)), 999999
            else:
                continue
            values = _numbers(line[match.end() :])
            if not values or desde > hasta:
                continue
            bands.append({"desde": desde, "hasta": hasta, "valor": values[0]})
    return bands


# ----------------------------------------------------------------- impuestos


def _parse_taxes(pages: list[list[str]]) -> dict[str, float | None]:
    taxes: dict[str, float | None] = dict.fromkeys(TAX_KEYS)
    for line in [line for page in pages for line in page]:
        flat = _sin_acentos(line).replace(".", "").replace(" ", "")
        values = _numbers(line)
        percents = _percents(line)
        if "12692" in flat and taxes["ley12692"] is None and values:
            taxes["ley12692"] = values[-1]
        if "6604" in flat and taxes["pct_6604"] is None and percents:
            taxes["pct_6604"] = percents[-1]
        if "7797" in flat and taxes["pct_7797"] is None and percents:
            taxes["pct_7797"] = percents[0]
        if "iva" in flat and percents:
            ordenados = sorted(set(percents))
            if taxes["pct_iva"] is None:
                taxes["pct_iva"] = ordenados[0]
            if taxes["pct_iva_27"] is None and len(ordenados) > 1:
                taxes["pct_iva_27"] = ordenados[-1]
    return taxes


# ------------------------------------------------------------------ públicas


def parse_cut_text(text: str) -> dict[str, Any]:
    """Parsea las filas visuales ya extraídas del CUT. Nunca lanza excepciones."""
    result: dict[str, Any] = {
        "month": None,
        "vigencia": None,
        "rows": {},
        "cap_bands": [],
        "taxes": dict.fromkeys(TAX_KEYS),
        "block_limits": list(DEFAULT_BLOCK_LIMITS),
        "errors": [],
        "warnings": [],
        "chars": len(text or ""),
    }
    pages = _pages(text)
    if not pages:
        result["errors"].append("texto vacío")
        return result

    try:
        result["month"], result["vigencia"] = _parse_month(pages)
    except Exception as exc:  # parser tolerante: el campo queda en None
        _LOGGER.exception("epe_tarifa: no se pudo leer el mes del CUT")
        result["errors"].append(f"month: {type(exc).__name__}: {exc}")

    rows: dict[str, dict[str, Any]] = {}
    for number, lines in enumerate(pages, start=1):
        try:
            rows.update(_parse_page_rows(lines, number, result["warnings"]))
        except Exception as exc:  # idem: una página mala no tumba el resto
            _LOGGER.exception("epe_tarifa: no se pudo leer la página %s del CUT", number)
            result["errors"].append(f"página {number}: {type(exc).__name__}: {exc}")
    result["rows"] = rows
    primera = next((row for row in rows.values() if len(row.get("blocks") or ()) > 1), None)
    if primera:
        result["block_limits"] = [block.get("hasta_kwh") for block in primera["blocks"]]

    for key, parser in (("cap_bands", _parse_cap_bands), ("taxes", _parse_taxes)):
        try:
            result[key] = parser(pages)
        except Exception as exc:
            _LOGGER.exception("epe_tarifa: no se pudo leer %s del CUT", key)
            result["errors"].append(f"{key}: {type(exc).__name__}: {exc}")

    if not rows:
        result["errors"].append("sin filas de tarifa")
    return result


def parse_cut_pdf(data: bytes) -> dict[str, Any]:
    """Parsea el PDF del CUT (bytes). Nunca lanza excepciones."""
    text, error = _extract_text(data)
    result = parse_cut_text(text)
    if error:
        result["errors"].insert(0, error)
    return result


def parse_tarifa_codigo(codigo: str) -> dict[str, Any]:
    """``"1AG0 CS"`` → ``{"fila": "1AG", "tramo": 0, "segmento": "CS"}``.

    El código impreso en la factura es fila + tramo de consumo (0 = hasta
    240 kWh, 2 = mayor) + segmento (``CS``/``SS``, antes ``N1``/``N3``).
    """
    match = _CODIGO_FACTURA.match(str(codigo or ""))
    if match is None:
        return {"fila": None, "tramo": None, "segmento": None}
    tramo = match.group(2)
    segmento = match.group(3)
    return {
        "fila": match.group(1).upper(),
        "tramo": int(tramo) if tramo is not None else None,
        "segmento": segmento.upper() if segmento else None,
    }


def select_row(
    parsed: dict[str, Any],
    *,
    zona: str | None = None,
    subsidio: bool | None = None,
    grupo: str | None | type[Ellipsis] = ...,
    caracteristica: str | None = None,
    descripcion: str | None = None,
    codigo: str | None = None,
) -> dict[str, Any] | None:
    """Busca una fila por sección, no por código (los códigos cambian de mes).

    ``zona``, ``caracteristica`` y ``descripcion`` se comparan sin acentos y
    por contenido (``"urbano"`` encuentra ``"Residencial urbano"``).
    ``grupo`` se compara exacto y por defecto exige ``None`` (el bloque
    residencial principal); pasá ``grupo="jubilados"`` (o el que sea) para
    buscar en otro, o ``grupo=None`` explícito para el principal.

    Ejemplo: la fila residencial urbana con subsidio de la zona templada
    cálida es ``1AG`` en octubre de 2026 y ``1AD`` en noviembre, pero en los
    dos casos sale con::

        select_row(parsed, zona="templadas calidas", subsidio=True,
                   caracteristica="urbano")
    """
    rows: dict[str, dict[str, Any]] = parsed.get("rows") or {}
    if codigo:
        return rows.get(codigo.upper())
    zona_buscada = _sin_acentos(zona) if zona else None
    caracteristica_buscada = _sin_acentos(caracteristica) if caracteristica else None
    descripcion_buscada = _sin_acentos(descripcion) if descripcion else None

    def coincide(row: dict[str, Any], *, exacto: bool) -> bool:
        if subsidio is not None and bool(row.get("subsidio")) is not subsidio:
            return False
        if grupo is not Ellipsis and row.get("grupo") != grupo:
            return False
        if descripcion_buscada and descripcion_buscada not in _sin_acentos(row.get("descripcion") or ""):
            return False
        for buscado, valor in (
            (zona_buscada, row.get("zona")),
            (caracteristica_buscada, row.get("caracteristica")),
        ):
            if not buscado:
                continue
            texto = _sin_acentos(valor or "")
            if (buscado != texto) if exacto else (buscado not in texto):
                return False
        return True

    # Primero el que coincide exacto: "calidas" no debe devolver la fila de
    # "muy calidas" sólo porque una es subcadena de la otra.
    for exacto in (True, False):
        for row in rows.values():
            if coincide(row, exacto=exacto):
                return row
    return None


def _mes_de_texto(texto: str) -> str | None:
    """``"CUT_Residencial_Octubre_2026.pdf"`` → ``"2026-10"`` (None si no se lee)."""
    plano = _sin_acentos(texto).replace("_", " ").replace("-", " ")
    anio = _ANIO.search(plano)
    if not anio:
        return None
    for nombre, numero in _MESES.items():
        if re.search(rf"\b{nombre}\b", plano):
            return f"{anio.group(1)}-{numero:02d}"
    return None


def _mas_cercano(posiciones: list[tuple[int, str]], desde: int) -> str | None:
    """Valor de la prop más cercana a `desde` (primero la que sigue)."""
    siguiente = next(((pos, val) for pos, val in posiciones if pos >= desde), None)
    anterior = next(((pos, val) for pos, val in reversed(posiciones) if pos < desde), None)
    candidatos = [c for c in (siguiente, anterior) if c and abs(c[0] - desde) <= _DISTANCIA_PROPS]
    if not candidatos:
        return None
    return min(candidatos, key=lambda c: abs(c[0] - desde))[1]


def parse_cut_list(html: str, *, solo_residenciales: bool = True) -> list[dict[str, Any]]:
    """Archivos de CUT publicados en la página de la EPE. Nunca lanza excepciones.

    La página es Astro y embebe, por archivo, un bloque de props con las
    comillas escapadas::

        "title":[0,"Cuadro Tarifario Octubre 2026"],
        "fileName":[0,"CUT_Residencial_Octubre_2026.pdf"],
        "fileHash":[0,"5acb3ae9-59e6-4c7b-a2b1-cad481ff0f7f"]

    Devuelve ``[{"month", "file_name", "file_hash", "title"}]`` en el orden en
    que aparecen. Sólo los residenciales (``CUT_Residencial_*``): los
    ``CUT_No_Residencial_*`` se descartan, igual que cualquier archivo cuyo
    ``fileHash`` no sirva para armar la URL de descarga.
    """
    texto = unescape(str(html or ""))
    hashes = [(m.start(), m.group(1).strip()) for m in _PROP_FILE_HASH.finditer(texto)]
    titulos = [(m.start(), m.group(1).strip()) for m in _PROP_TITLE.finditer(texto)]
    items: list[dict[str, Any]] = []
    vistos: set[str] = set()
    for match in _PROP_FILE_NAME.finditer(texto):
        file_name = match.group(1).strip()
        if solo_residenciales and not _ES_RESIDENCIAL.match(file_name):
            continue
        file_hash = _mas_cercano(hashes, match.end())
        if not file_hash or not _HASH_VALIDO.match(file_hash):
            _LOGGER.debug("epe_tarifa: %s sin fileHash utilizable", file_name)
            continue
        if file_hash in vistos:
            continue
        vistos.add(file_hash)
        titulo = _mas_cercano(titulos, match.start())
        items.append(
            {
                "month": _mes_de_texto(file_name) or _mes_de_texto(titulo or ""),
                "file_name": file_name,
                "file_hash": file_hash,
                "title": titulo,
            }
        )
    return items


def latest_cut(items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """El CUT publicado más nuevo (por mes); ``None`` si la lista no sirve.

    La página publica sólo el mes actual y el anterior, así que esto es el
    cuadro vigente. Los archivos sin mes legible se descartan.
    """
    con_mes = [item for item in items or [] if item.get("month")]
    if not con_mes:
        return None
    return max(con_mes, key=lambda item: str(item["month"]))


def cut_summary(parsed: dict[str, Any]) -> dict[str, Any]:
    """Resumen chico del CUT parseado (respuesta del servicio y diagnóstico)."""
    rows = parsed.get("rows") or {}
    bands = parsed.get("cap_bands") or []
    return {
        "month": parsed.get("month"),
        "vigencia": parsed.get("vigencia"),
        "rows": len(rows),
        "codigos": sorted(rows),
        "cap_bands": len(bands),
        "cap_rangos": [f"{band.get('desde')}-{band.get('hasta')}" for band in bands],
        "taxes": dict(parsed.get("taxes") or {}),
        "errors": list(parsed.get("errors") or []),
        "warnings": len(parsed.get("warnings") or []),
        "file_hash": parsed.get("file_hash"),
        "imported": parsed.get("imported"),
    }


def cut_pendiente(cut: Mapping[str, Any]) -> bool:
    """¿Hay un CUT publicado más nuevo que el importado?

    ``available_month`` lo deja la última consulta al listado; ``month`` es el
    cuadro guardado. Sin consulta previa no hay nada pendiente.
    """
    disponible = cut.get("available_month")
    importado = cut.get("month")
    if not disponible:
        return False
    return str(disponible) != str(importado or "")

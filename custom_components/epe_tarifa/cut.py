"""Parser del Cuadro Tarifario Único (CUT) de la EPE — Fase 8a.

Este módulo **sólo lee** el PDF del CUT y devuelve su contenido estructurado:
no toca la tarifa vigente ni ningún cálculo (eso es la Fase 8b). Es Python
puro (sin imports de Home Assistant) para poder testearse aislado, y la
importación de ``pdfminer.six`` es perezosa, dentro de la función.

Forma del resultado de :func:`parse_cut_pdf` / :func:`parse_cut_text`::

    {
      "month": "2026-10",            # mes de vigencia (None si no se pudo leer)
      "vigencia": "2026-10-01",      # fecha de vigencia si el PDF la trae
      "rows": {
        "1AG": {
          "codigo": "1AG",
          "descripcion": "Residencial zona templada cálida hasta 350 kWh/mes",
          "zona": "templadas cálidas",
          "subsidio": True,
          "grupo": None,             # "jubilados" / "tarifa social" cuando aplica
          "cuota": 3829.89,          # cargo fijo $/mes del primer tramo
          "blocks": [{"hasta_kwh": 75, "precio": 120.1234}, ...],
          "desde_kwh_mes": 0,        # tramo de consumo de la fila (si lo hay)
          "hasta_kwh_mes": 350,
          "tramos": [ {...}, {...} ],  # un tramo por repetición del código
        },
      },
      "cap_bands": [{"desde": 0, "hasta": 120, "valor": 540.39}, ...],
      "taxes": {"pct_iva": 21.0, "pct_iva_27": 27.0, "ley12692": 230.81,
                "pct_6604": 1.5, "pct_7797": 6.0},
      "errors": [],                  # qué no se pudo leer (nunca excepciones)
      "chars": 4096,                 # largo del texto extraído del PDF
    }

Convenciones:

- ``hasta_kwh`` de cada bloque es el **tope acumulado mensual** tal como lo
  imprime el CUT (75 / 150 / 300 y ``None`` para el excedente). La conversión a
  bimestral (×2) es responsabilidad del cálculo, no del parser.
- Los valores monetarios vienen en formato argentino (``3.829,89`` →
  ``3829.89``; ``141,7681`` → ``141.7681``).
- Nada de esto lanza excepciones: un campo que no se pudo leer vale ``None``
  (o lista/dict vacío) y el motivo queda anotado en ``errors``.
"""

from __future__ import annotations

import io
import logging
import re
import unicodedata
from typing import Any

_LOGGER = logging.getLogger(__name__)

# Topes acumulados (kWh/mes) de los bloques cuando el encabezado del PDF no se
# puede leer: primeros 75, siguientes 75, siguientes 150 y excedente sin tope.
DEFAULT_BLOCK_LIMITS: tuple[int | None, ...] = (75, 150, 300, None)

# Filas con subsidio por zona del CUT (sirven de respaldo cuando el encabezado
# de sección no se detecta en el texto extraído).
ZONA_POR_CODIGO: dict[str, str] = {
    "1AE": "muy cálidas",
    "1AF": "cálidas",
    "1AG": "templadas cálidas",
}
CODIGOS_CON_SUBSIDIO: frozenset[str] = frozenset(ZONA_POR_CODIGO)

TAX_KEYS = ("pct_iva", "pct_iva_27", "ley12692", "pct_6604", "pct_7797")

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

# Montos y precios: sólo números con coma decimal (1.339,59 / 141,7681). Los
# enteros sueltos del PDF son etiquetas (350 kWh, 75 kWh, 2026...), no valores.
_NUMBER = re.compile(r"\d{1,3}(?:\.\d{3})+,\d+|\d+,\d+")
_PERCENT = re.compile(r"(\d{1,3}(?:,\d+)?)\s*%")
_ROW_CODE = re.compile(r"^(1[A-Z]{2})(\d)?\b")
_KWH = re.compile(r"(\d{1,5})\s*kwh", re.IGNORECASE)
_DATE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
_ISO_MONTH = re.compile(r"\b(\d{4})-(\d{2})\b")
_BAND_RANGE = re.compile(r"(\d{1,6})\s*(?:-|–|—|a|al|hasta)\s*(\d{1,6})")
_BAND_OPEN = re.compile(r"(\d{1,6})\s*(?:\+|y\s+mas|o\s+mas|en\s+adelante|y\s+superior)")
_BAND_MORE = re.compile(r"mas\s+de\s+(\d{1,6})")
_TRAMO_HASTA = re.compile(r"hasta\s+(\d{1,5})\s*kwh", re.IGNORECASE)
_TRAMO_MAYOR = re.compile(r"(?:mayor(?:es)?\s+a|mas\s+de|superior(?:es)?\s+a)\s+(\d{1,5})\s*kwh", re.IGNORECASE)
# Encabezado de tramo suelto ("Hasta 350 kWh/mes"): tiene que empezar la línea
# para no confundirse con el encabezado de bloques ("Excedente de 300 kWh").
_TRAMO_HEADING = re.compile(r"^(?:hasta|mayor(?:es)?\s+a|mas\s+de|superior(?:es)?\s+a)\s+\d{1,5}\s*kwh")
_CODIGO_FACTURA = re.compile(r"^\s*(1[A-Za-z]{2})\s*(\d)?\s*[-/ ]?\s*([A-Za-z]{1,2}\d?)?\s*$")

_OPEN_WORDS = ("excedente", "resto", "mas de", "mayor", "superior", "en adelante")
_SPLIT_BLOCK_HEADER = re.compile(
    r"(?=primeros|siguientes|proximos|excedente|resto|hasta|mas de|mayor)",
    re.IGNORECASE,
)

_BAND_STOP = ("impuesto", "tasa", "iva", "ley ", "ley12692", "observacion", "nota")


def _sin_acentos(text: str) -> str:
    """Minúsculas sin acentos: todas las búsquedas por palabra clave usan esto."""
    norm = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in norm if not unicodedata.combining(ch)).lower()


def _to_float(raw: str) -> float | None:
    """``"3.829,89"`` → ``3829.89``; ``None`` si no es un número del CUT."""
    try:
        return float(raw.replace(".", "").replace(",", "."))
    except (AttributeError, ValueError):
        return None


def _decimals(raw: str) -> int:
    return len(raw.split(",")[1]) if "," in raw else 0


def _numbers(text: str) -> list[tuple[float, int]]:
    """Valores del texto como ``(valor, cantidad de decimales)``."""
    out: list[tuple[float, int]] = []
    for raw in _NUMBER.findall(text or ""):
        value = _to_float(raw)
        if value is not None:
            out.append((value, _decimals(raw)))
    return out


def _percents(text: str) -> list[float]:
    out: list[float] = []
    for raw in _PERCENT.findall(text or ""):
        value = _to_float(raw) if "," in raw else float(raw)
        if value is not None:
            out.append(value)
    return out


def _clean_lines(text: str) -> list[str]:
    """Líneas no vacías con los espacios colapsados (pdfminer deja mucho relleno)."""
    lines: list[str] = []
    for raw in (text or "").replace("\xa0", " ").splitlines():
        line = " ".join(raw.split())
        if line:
            lines.append(line)
    return lines


# --------------------------------------------------------------------- mes


def _parse_month(lines: list[str]) -> tuple[str | None, str | None]:
    """Mes de vigencia (``YYYY-MM``) y la fecha completa si el PDF la trae."""
    fallback: str | None = None
    for line in lines:
        low = _sin_acentos(line)
        vigencia_line = any(key in low for key in ("vigencia", "vigente", "a partir del", "rige desde"))
        if match := _DATE.search(line):
            day, month, year = (int(g) for g in match.groups())
            if 1 <= month <= 12 and 1 <= day <= 31:
                iso = f"{year:04d}-{month:02d}-{day:02d}"
                if vigencia_line:
                    return f"{year:04d}-{month:02d}", iso
                fallback = fallback or f"{year:04d}-{month:02d}"
        for name, number in _MESES.items():
            if name not in low:
                continue
            if year_match := re.search(rf"{name}\s*(?:de\s*)?(\d{{4}})", low):
                value = f"{int(year_match.group(1)):04d}-{number:02d}"
                if vigencia_line:
                    day_match = re.search(rf"(\d{{1,2}})\s*(?:de\s*)?{name}", low)
                    day = int(day_match.group(1)) if day_match else 1
                    return value, f"{value}-{min(max(day, 1), 31):02d}"
                fallback = fallback or value
        if match := _ISO_MONTH.search(line):
            fallback = fallback or f"{match.group(1)}-{match.group(2)}"
    return fallback, None


# ------------------------------------------------------------------ bloques


def _limit_from_part(part: str) -> tuple[str, int | None] | None:
    """Tope de un pedazo del encabezado: absoluto, tamaño de bloque o abierto."""
    low = _sin_acentos(part)
    if not low.strip():
        return None
    if any(word in low for word in _OPEN_WORDS):
        return ("open", None)
    if match := re.search(r"(\d{1,5})\s*(?:a|-|–|—)\s*(\d{1,5})\s*kwh", low):
        return ("abs", int(match.group(2)))
    if match := _KWH.search(low):
        value = int(match.group(1))
        return ("abs", value) if "hasta" in low else ("size", value)
    return None


def _parse_block_limits(lines: list[str]) -> list[int | None]:
    """Topes acumulados por bloque leídos del encabezado de la tabla."""
    for line in lines:
        low = _sin_acentos(line)
        if "kwh" not in low or not any(key in low for key in ("primeros", "siguientes", "proximos")):
            continue
        limits: list[int | None] = []
        acumulado = 0
        for part in _SPLIT_BLOCK_HEADER.split(line):
            parsed = _limit_from_part(part)
            if parsed is None:
                continue
            kind, value = parsed
            if kind == "open":
                limits.append(None)
            elif kind == "abs" and value is not None:
                acumulado = value
                limits.append(value)
            elif value is not None:
                acumulado += value
                limits.append(acumulado)
        if len(limits) >= 2:
            return limits
    return list(DEFAULT_BLOCK_LIMITS)


def _blocks(precios: list[float], limits: list[int | None]) -> list[dict[str, Any]]:
    """Bloques ``{hasta_kwh, precio}``; el último precio siempre queda abierto."""
    blocks: list[dict[str, Any]] = []
    for index, precio in enumerate(precios):
        hasta = limits[index] if index < len(limits) else None
        blocks.append({"hasta_kwh": hasta, "precio": precio})
    if blocks:
        blocks[-1]["hasta_kwh"] = None
    return blocks


# -------------------------------------------------------------------- filas


def _tramo(label: str) -> tuple[int | None, int | None]:
    """``"hasta 350 kWh/mes"`` → ``(0, 350)``; ``"mayor a 350 kWh"`` → ``(350, None)``."""
    low = _sin_acentos(label)
    if match := _TRAMO_MAYOR.search(low):
        return int(match.group(1)), None
    if match := _TRAMO_HASTA.search(low):
        return 0, int(match.group(1))
    return None, None


def _zona_de_encabezado(line: str) -> str | None:
    low = _sin_acentos(line)
    if not low.startswith(("zona", "zonas")):
        return None
    zona = re.sub(r"^zonas?\s*", "", line.strip(), flags=re.IGNORECASE)
    zona = zona.strip(" :.-—").lower()
    return zona or None


def _tramo_view(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "desde_kwh_mes": entry.get("desde_kwh_mes"),
        "hasta_kwh_mes": entry.get("hasta_kwh_mes"),
        "cuota": entry.get("cuota"),
        "blocks": entry.get("blocks"),
        "descripcion": entry.get("descripcion"),
    }


def _split_cuota_precios(tokens: list[tuple[float, int]], limits: list[int | None]) -> tuple[float | None, list[float]]:
    """Separa el cargo fijo de los precios por bloque.

    En el CUT los precios llevan 4 decimales (``141,7681``) y el cargo fijo
    dos (``3.829,89``): esa es la señal principal. Si el PDF no respeta los
    decimales se cae a la posición (el primer número es la cuota cuando hay
    más números que bloques).
    """
    precios = [value for value, decimals in tokens if decimals >= 3]
    if precios:
        cuotas = [value for value, decimals in tokens if decimals < 3]
        return (cuotas[0] if cuotas else None), precios
    plain = [value for value, _ in tokens]
    if len(plain) > len(limits):
        return plain[0], plain[1:]
    return None, plain


def _parse_rows(lines: list[str], limits: list[int | None]) -> dict[str, dict[str, Any]]:
    """Filas del CUT indexadas por código (``1AA``, ``1AG``…)."""
    rows: dict[str, dict[str, Any]] = {}
    subsidio_seccion: bool | None = None
    zona_seccion: str | None = None
    grupo_seccion: str | None = None
    tramo_seccion: tuple[int | None, int | None] = (None, None)

    for index, line in enumerate(lines):
        low = _sin_acentos(line)
        match = _ROW_CODE.match(line)
        if match is None:
            if "sin subsidio" in low:
                subsidio_seccion, zona_seccion, grupo_seccion = False, None, None
            elif "con subsidio" in low or "bonificad" in low or "subsidiad" in low:
                subsidio_seccion, zona_seccion, grupo_seccion = True, None, None
            if "jubilad" in low or "tarifa social" in low:
                grupo_seccion = "jubilados" if "jubilad" in low else "tarifa social"
                zona_seccion = None
                if "subsidio" not in low:
                    subsidio_seccion = None
            if zona := _zona_de_encabezado(line):
                zona_seccion = zona
            if _TRAMO_HEADING.match(low):
                tramo_seccion = _tramo(line)
            continue

        codigo = match.group(1).upper()
        rest = line[match.end() :]
        tokens = _numbers(rest)
        # Layout en columnas: los valores de la fila pueden caer en las líneas
        # siguientes, mientras no empiece otra fila ni una sección nueva.
        lookahead = index + 1
        while len(tokens) < 2 and lookahead < len(lines) and lookahead - index <= 3:
            siguiente = lines[lookahead]
            if _ROW_CODE.match(siguiente) or not _NUMBER.search(siguiente):
                break
            if any(stop in _sin_acentos(siguiente) for stop in _BAND_STOP):
                break
            tokens += _numbers(siguiente)
            rest = f"{rest} {siguiente}"
            lookahead += 1

        cuota, precios = _split_cuota_precios(tokens, limits)
        label = _NUMBER.sub("", rest)
        label = " ".join(label.replace("$", " ").split()).strip(" .:;-—|")
        desde, hasta = _tramo(label)
        if desde is None and hasta is None:
            desde, hasta = tramo_seccion
        zona = zona_seccion or ZONA_POR_CODIGO.get(codigo)
        entry: dict[str, Any] = {
            "codigo": codigo,
            "descripcion": label or None,
            "zona": zona,
            "subsidio": bool(subsidio_seccion) or codigo in CODIGOS_CON_SUBSIDIO,
            "grupo": grupo_seccion,
            "cuota": cuota,
            "blocks": _blocks(precios, limits),
            "desde_kwh_mes": desde,
            "hasta_kwh_mes": hasta,
        }
        if codigo in rows:
            rows[codigo]["tramos"].append(_tramo_view(entry))
        else:
            entry["tramos"] = [_tramo_view(entry)]
            rows[codigo] = entry
    return rows


# ---------------------------------------------------------------------- CAP


def _parse_cap_bands(lines: list[str]) -> list[dict[str, Any]]:
    """Bandas de la Cuota de Alumbrado Público ($/mes por consumo bimestral)."""
    start = 0
    for index, line in enumerate(lines):
        low = _sin_acentos(line).replace(".", "")
        if "alumbrado" in low or re.search(r"\bcap\b", low):
            start = index
            break

    bands: list[dict[str, Any]] = []
    for line in lines[start:]:
        low = _sin_acentos(line)
        if bands and any(stop in low for stop in _BAND_STOP):
            break
        values = _numbers(line)
        if not values:
            continue
        valor = values[-1][0]
        if match := _BAND_RANGE.search(low):
            desde, hasta = int(match.group(1)), int(match.group(2))
        elif match := _BAND_OPEN.search(low):
            desde, hasta = int(match.group(1)), 999999
        elif match := _BAND_MORE.search(low):
            desde, hasta = int(match.group(1)) + 1, 999999
        else:
            continue
        if desde > hasta or hasta > 999999:
            continue
        bands.append({"desde": desde, "hasta": hasta, "valor": valor})
    return bands


# ----------------------------------------------------------------- impuestos


def _parse_taxes(lines: list[str]) -> dict[str, float | None]:
    taxes: dict[str, float | None] = dict.fromkeys(TAX_KEYS)
    for line in lines:
        flat = _sin_acentos(line).replace(".", "").replace(" ", "")
        values = _numbers(line)
        percents = _percents(line)
        if "12692" in flat and taxes["ley12692"] is None and values:
            taxes["ley12692"] = values[-1][0]
        if "6604" in flat and taxes["pct_6604"] is None and percents:
            taxes["pct_6604"] = percents[0]
        if "7797" in flat and taxes["pct_7797"] is None and percents:
            taxes["pct_7797"] = percents[0]
        if "iva" in flat and percents:
            ordered = sorted(set(percents))
            if taxes["pct_iva"] is None:
                taxes["pct_iva"] = ordered[0]
            if taxes["pct_iva_27"] is None and len(ordered) > 1:
                taxes["pct_iva_27"] = ordered[-1]
    return taxes


# ------------------------------------------------------------------ públicas


def parse_cut_text(text: str) -> dict[str, Any]:
    """Parsea el texto ya extraído del CUT. Nunca lanza excepciones."""
    result: dict[str, Any] = {
        "month": None,
        "vigencia": None,
        "rows": {},
        "cap_bands": [],
        "taxes": dict.fromkeys(TAX_KEYS),
        "errors": [],
        "chars": len(text or ""),
    }
    lines = _clean_lines(text)
    if not lines:
        result["errors"].append("texto vacío")
        return result

    limits: list[int | None] = list(DEFAULT_BLOCK_LIMITS)
    try:
        limits = _parse_block_limits(lines)
    except Exception as exc:  # parser tolerante: el campo queda en su default
        _LOGGER.exception("epe_tarifa: no se pudieron leer los bloques del CUT")
        result["errors"].append(f"bloques: {type(exc).__name__}: {exc}")
    result["block_limits"] = limits

    for key, parser in (
        ("month", lambda: _parse_month(lines)),
        ("rows", lambda: _parse_rows(lines, limits)),
        ("cap_bands", lambda: _parse_cap_bands(lines)),
        ("taxes", lambda: _parse_taxes(lines)),
    ):
        try:
            value = parser()
        except Exception as exc:  # idem: nunca propagar, anotar y seguir
            _LOGGER.exception("epe_tarifa: no se pudo leer %s del CUT", key)
            result["errors"].append(f"{key}: {type(exc).__name__}: {exc}")
            continue
        if key == "month":
            result["month"], result["vigencia"] = value
        else:
            result[key] = value

    if not result["rows"]:
        result["errors"].append("sin filas de tarifa")
    return result


def parse_cut_pdf(data: bytes) -> dict[str, Any]:
    """Parsea el PDF del CUT (bytes). Nunca lanza excepciones."""
    text, error = _extract_text(data)
    result = parse_cut_text(text)
    if error:
        result["errors"].insert(0, error)
    return result


def _extract_text(data: bytes) -> tuple[str, str | None]:
    """Texto del PDF con pdfminer.six (import perezoso) y el error si falló."""
    if not data:
        return "", "pdf vacío"
    try:
        from pdfminer.high_level import extract_text
    except ImportError as exc:
        return "", f"pdfminer.six no instalado ({exc})"
    try:
        return extract_text(io.BytesIO(data)) or "", None
    except Exception as exc:  # pdfminer lanza de todo con PDFs rotos
        _LOGGER.exception("epe_tarifa: pdfminer no pudo leer el PDF del CUT")
        return "", f"pdf ilegible ({type(exc).__name__}: {exc})"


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
        "file_hash": parsed.get("file_hash"),
        "imported": parsed.get("imported"),
    }

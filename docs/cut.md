# Cuadro Tarifario Único (CUT) — parser (Fase 8a)

Esta nota describe **qué lee** la integración del PDF del CUT de la EPE, **qué guarda**
y **qué todavía no hace**. La Fase 8a es sólo lectura: ni la tarifa vigente ni
`fancy_total()` cambiaron una coma.

## De dónde sale el PDF

La página [epe.santafe.gov.ar/institucional/usuarios](https://epe.santafe.gov.ar/institucional/usuarios)
publica el cuadro mensual (5 páginas) y embebe en el HTML, por archivo, un
`fileName` y un `fileHash`. La descarga es:

```text
GET https://epe.santafe.gov.ar/institucional-api/download/{fileHash}
x-api-key: <clave pública del sitio>
```

El servicio `epe_tarifa.import_cut_from_url` hace exactamente eso con el
`file_hash` que le pases (la clave se puede sobrescribir con `api_key`).

## Qué devuelve el parser

`custom_components/epe_tarifa/cut.py` es Python puro (pdfminer se importa dentro
de la función) y **nunca lanza excepciones**: lo que no se pudo leer queda en
`None` / lista vacía y el motivo se anota en `errors`.

```python
parse_cut_pdf(data: bytes) -> {
  "month": "2026-10",          # mes de vigencia
  "vigencia": "2026-10-01",
  "block_limits": [75, 150, 300, None],
  "rows": {
    "1AG": {
      "codigo": "1AG",
      "descripcion": "Residencial hasta 350 kWh/mes",
      "zona": "templadas cálidas",
      "subsidio": True,
      "grupo": None,                    # "jubilados" / "tarifa social"
      "cuota": 3829.89,                 # cargo fijo $/mes
      "blocks": [{"hasta_kwh": 75, "precio": 110.1111}, ...],
      "desde_kwh_mes": 0, "hasta_kwh_mes": 350,
      "tramos": [ {...}, {...} ],       # "hasta 350" y "mayor a 350"
    },
  },
  "cap_bands": [{"desde": 0, "hasta": 120, "valor": 540.39}, ...],
  "taxes": {"pct_iva": 21.0, "pct_iva_27": 27.0, "ley12692": 230.81,
            "pct_6604": 1.5, "pct_7797": 6.0},
  "errors": [], "chars": 4096,
}
```

Convenciones importantes:

- **`hasta_kwh` es el tope acumulado _mensual_** tal como lo imprime el CUT
  (75 / 150 / 300 y `None` para el excedente). El CUT es mensual; la conversión a
  bimestral (×2 → 150 / 300 / 600) es del cálculo, no del parser.
- Los **4 bloques** salen del encabezado de la tabla ("Primeros 75 kWh",
  "Siguientes 75 kWh", "Siguientes 150 kWh", "Excedente de 300 kWh"). Si el
  encabezado no se puede leer se usa `DEFAULT_BLOCK_LIMITS = (75, 150, 300, None)`.
- Las **filas con subsidio por zona** (`1AE` muy cálidas, `1AF` cálidas, `1AG`
  templadas cálidas) aparecen dos veces en el PDF ("hasta 350 kWh/mes" y "mayor a
  350 kWh/mes"): el parser las junta en una fila con dos entradas en `tramos`, y
  el nivel superior repite el primer tramo.
- Las **bandas de CAP** son valores `$/mes` indexados por consumo **bimestral**
  (0-120, 121-240, 241-300, 301-450, 451-599, 600-999, 1000-1400, 1401-2800,
  2801-5000, 5001+). Salen con la misma forma `{desde, hasta, valor}` que usa la
  tarifa vigente, con `hasta: 999999` para la banda abierta.
- Separación cuota/precios: en el CUT los precios llevan **4 decimales**
  (`141,7681`) y el cargo fijo **dos** (`3.829,89`); esa es la señal principal, y
  si el PDF no la respeta se cae a la posición.
- `parse_tarifa_codigo("1AG0 CS")` → `{"fila": "1AG", "tramo": 0, "segmento": "CS"}`
  (fila + tramo de consumo + segmento `CS`/`SS`, antes `N1`/`N3`).

## Dónde queda lo importado

- Store propio **`.storage/epe_tarifa.cut`** (no toca `epe_tarifa.tariff`).
- Respuesta del servicio (`return_response`): mes, cantidad de filas, códigos,
  cantidad y rangos de bandas de CAP, impuestos y `errors`.
- Diagnóstico en `sensor.epe_tarifa_datos`: `cut_month`, `cut_rows`,
  `cut_codigos`, `cut_cap_bands`, `cut_imported`, `cut_file_hash`.
- Descarga de diagnóstico (`diagnostics.py`): el mismo resumen, sin la tabla.

## Qué NO hace la Fase 8a

- **No cambia ningún cálculo.** `fancy_total()` sigue con la tabla fija de 3
  bloques (150/150/∞) y el CAP de la tarifa vigente.
- No elige fila por `tarifa_codigo`, no aplica la bonificación del
  Decreto 943/2025 al bloque base, no prorratea por días entre dos CUTs.
- No programa descargas automáticas: la importación es manual (servicio).

## Fase 8b (siguiente)

1. Elegir la fila del CUT por `tarifa_codigo` (opción de configuración) o, si no
   hay, por el consumo del período.
2. Pasar a **4 bloques bimestrales** (150 / 300 / 600 / excedente).
3. Fila con subsidio: bonificación **sólo sobre el bloque base del período**
   (300 kWh/mes en ene, feb, may, jun, jul, ago y dic; 150 kWh/mes en mar, abr,
   sep, oct y nov, Decreto 943/2025 art. 6) y el excedente a precio pleno.
4. Prorrateo por días y por kWh cuando el bimestre cruza hasta tres CUTs.
5. Validación contra una factura real emitida (oráculo), con los CUT de los meses
   que cubre el período.

## Tests

`tests/test_cut.py` (parser, sin Home Assistant) y `tests/test_cut_service.py`
(servicio con `aioclient_mock`) usan un **CUT sintético** generado en
`tests/conftest.py`: un PDF de 5 páginas armado en memoria que replica la forma
del real (filas con y sin subsidio, zonas, jubilados, bandas de CAP e impuestos)
con números inventados — no hay datos de facturas reales en el repo.

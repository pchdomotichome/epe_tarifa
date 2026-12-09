# Cuadro Tarifario Único (CUT) — descubrimiento y parser

Esta nota describe **cómo se encuentra** el cuadro publicado, **qué lee** la
integración de ese PDF, **qué guarda** y **qué todavía no hace**. El parser es
sólo lectura; el **cálculo** que usa estas filas está en
[docs/calculo.md](calculo.md).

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

## Cómo se descubre el `fileHash` (Fase 9)

La página es [Astro](https://astro.build/) y serializa las props de cada archivo
dentro de un atributo HTML, con las comillas escapadas como `&quot;`:

```text
"id":[0,"263"],"title":[0,"Cuadro Tarifario Octubre 2026"],
"fileName":[0,"CUT_Residencial_Octubre_2026.pdf"],
"fileHash":[0,"5acb3ae9-59e6-4c7b-a2b1-cad481ff0f7f"]
```

`parse_cut_list(html)` desescapa el HTML, busca cada `fileName` que termine en
`.pdf` y lo empareja con el `fileHash` **más cercano** (ventana de 2000
caracteres, prefiriendo el que viene después, que es el orden del sitio) y con
el `title` más cercano hacia atrás. De ahí sale una lista de
`{month, file_name, file_hash, title}`:

- **Sólo residenciales**: el nombre tiene que empezar con `CUT_Residencial_…`.
  Los `CUT_No_Residencial_*` se descartan (`solo_residenciales=False` los
  incluye, para diagnóstico).
- El **mes** sale del nombre del archivo (`Octubre_2026` → `2026-10`) y, si ahí
  no hay fecha, del título. Si no se entiende queda `month: None` y ese archivo
  nunca se elige.
- Un `fileHash` que no sea `[A-Za-z0-9._-]{4,128}` se descarta: ese valor arma
  una URL.
- La función **no lanza excepciones**: HTML vacío, roto o cambiado → lista
  vacía.

`latest_cut(items)` devuelve el de `month` más alto (la EPE publica sólo el mes
actual y el anterior), sin depender del orden de la página.

El servicio **`epe_tarifa.import_cut_latest`** une las dos puntas: baja la
página, elige el más reciente, y lo descarga y guarda con el mismo camino que
`import_cut_from_url`. Es **idempotente** — si ese mes ya está guardado con ese
mismo `fileHash` responde `imported: false` y no descarga el PDF:

```yaml
service: epe_tarifa.import_cut_latest
# opcionales:
#   check: true    -> sólo mira qué hay publicado (no descarga ni guarda)
#   force: true    -> importa aunque ese mes ya esté
#   api_key: "..." -> sobrescribe la x-api-key pública
```

```yaml
# respuesta
imported: true
month: "2026-10"
file_name: CUT_Residencial_Octubre_2026.pdf
file_hash: 5acb3ae9-59e6-4c7b-a2b1-cad481ff0f7f
title: Cuadro Tarifario Octubre 2026
available: ["2026-10", "2026-09"]
stored_month: "2026-10"
cut: {month: "2026-10", rows: 11, ...}   # sólo cuando importó
```

Cada llamada (incluso con `check: true`) deja en `sensor.epe_tarifa_datos` el
atributo **`cut_available_month`** — el mes más nuevo publicado — y
`cut_available_checked` con la marca de tiempo. Comparándolo con `cut_month` se
ve si hay un cuadro nuevo **sin importarlo**:

```yaml
# avisar cuando la EPE publica un CUT que todavía no está importado
template:
  - binary_sensor:
      - name: "CUT nuevo disponible"
        state: >-
          {{ state_attr('sensor.epe_tarifa_datos', 'cut_available_month')
             not in [none, state_attr('sensor.epe_tarifa_datos', 'cut_month')] }}
```

Si la página no responde queda el Repair `cut_page_failed`; si responde pero no
se reconoce ningún residencial, `cut_list_empty` (y el servicio falla con un
error claro, sin tocar lo guardado).

## Cómo se lee el PDF

El CUT es una **tabla por página** y `extract_text()` plano no sirve: pdfminer
devuelve las etiquetas en un bloque y los números en otro, así que la fila
"1AG · Urbano · 3.944,25564 · 142,23411 · …" se pierde.

`extract_cut_text()` reconstruye las **filas visuales de cada página**: toma las
líneas de texto con sus coordenadas, las agrupa por `y` (tolerancia de 2 pt),
las ordena por `x` y une las celdas con tres espacios; las páginas quedan
separadas por `\f`. Hay que agrupar **por página**, porque las cinco se
superponen en las mismas coordenadas. La extracción de octubre de 2026 se
verificó contra el PDF original: reproduce el fixture línea por línea.

Sobre esas filas, el parser arma **sub-bloques**: "Residencial hasta 20 kW",
"Rural", "Jubilados y Pensionados", "Tarifa Social 1 y 2", "Uso colectivo",
"Electrodependiente". Un sub-bloque tiene **una sola fila numérica que comparten
todos sus códigos**, estén impresos arriba o abajo de ella (en octubre,
`1AA`/`1NA` están arriba y `1OA`/`1PA` abajo de la misma fila de precios). El
sub-bloque se cierra cuando aparece otro encabezado, otro título de sección o se
repite una característica ("Urbano" otra vez ⇒ empezó el siguiente).

Los **tramos** y sus bloques salen del encabezado de esa página ("Cuota de ·
Primeros 75 · Siguientes 75 · Siguientes 150 · Excedente de" + el juego de
"Mayor a 350 kWh/mes"): cuántas columnas hay y qué tope tiene cada una **se lee,
no se supone**, porque cambia por página y por mes (octubre corta en 350 kWh/mes
con 4+2 precios, noviembre en 300 o 200 con 4+3 o 3+3).

## Qué devuelve el parser

`custom_components/epe_tarifa/cut.py` es Python puro (pdfminer se importa dentro
de la función) y **nunca lanza excepciones**: lo que no se pudo leer queda en
`None` / lista vacía y el motivo se anota en `errors` o `warnings`.

```python
parse_cut_pdf(data: bytes) -> {
  "month": "2026-10",          # mes de vigencia
  "vigencia": "2026-10-01",
  "block_limits": [75, 150, 300, None],
  "rows": {
    "1AG": {
      "codigo": "1AG",
      "caracteristica": "Urbano",       # Rural / Rural - Nocturno / Oficial…
      "descripcion": "Residencial hasta 20 kW",
      "zona": "templadas calidas",      # normalizada, sin acentos
      "subsidio": True,
      "grupo": None,                    # jubilados / tarifa social / …
      "cuota": 3944.25564,              # cuota de servicio $/mes (tramo 1)
      "blocks": [{"hasta_kwh": 75, "precio": 142.23411}, ...],
      "desde_kwh_mes": 0, "hasta_kwh_mes": 350,
      "tramos": [ {...}, {...} ],       # "hasta 350" y "mayor a 350"
      "pagina": 4,
    },
  },
  "cap_bands": [{"desde": 0, "hasta": 120, "valor": 547.71516}, ...],
  "taxes": {"pct_iva": 21.0, "pct_iva_27": 27.0, "ley12692": 230.81,
            "pct_6604": 1.5, "pct_7797": 6.0},
  "errors": [], "warnings": [], "chars": 12903,
}
```

Convenciones importantes:

- **`hasta_kwh` es el tope acumulado _mensual_** tal como lo imprime el CUT
  (75 / 150 / 300 y `None` para el excedente). El CUT es mensual; la conversión a
  bimestral (×2 → 150 / 300 / 600) es del cálculo, no del parser.
- Los **4 bloques** salen del encabezado de la tabla ("Primeros 75 kWh",
  "Siguientes 75 kWh", "Siguientes 150 kWh", "Excedente de 300 kWh"). Si el
  encabezado no se puede leer se usa `DEFAULT_BLOCK_LIMITS = (75, 150, 300, None)`.
- Las **filas con subsidio por zona** traen los dos tramos de la misma fila
  ("hasta 350 kWh/mes" y "mayor a 350 kWh/mes") en `tramos`; el nivel superior
  (`cuota`, `blocks`, `desde/hasta_kwh_mes`) repite el primer tramo.
- **El código de fila cambia todos los meses.** En octubre de 2026 las zonas con
  subsidio son `1AE`/`1AF`/`1AG` y en noviembre `1AB`/`1AC`/`1AD`, en el mismo
  orden (muy cálidas, cálidas, templadas cálidas). Por eso cada fila guarda su
  sección y hay que buscarla con `select_row()`, no por código:

  ```python
  select_row(parsed, zona="templadas calidas", subsidio=True, caracteristica="urbano")
  # octubre → 1AG, noviembre → 1AD
  ```

  Acepta `zona`, `subsidio`, `grupo` (por defecto `None`, el bloque residencial
  principal), `caracteristica`, `descripcion` y `codigo`. Compara sin acentos y
  prioriza la coincidencia exacta ("cálidas" no devuelve "muy cálidas").
- Las **bandas de CAP** son valores `$/mes` indexados por consumo **bimestral**
  (0-120, 121-240, 241-300, 301-450, 451-599, 600-999, 1000-1400, 1401-2800,
  2801-5000, 5001+). Salen con la misma forma `{desde, hasta, valor}` que usa la
  tarifa vigente, con `hasta: 999999` para la banda abierta.
- La **cuota de servicio** es la primera columna de cada tramo ("Cuota de
  Servicio $/sum. Mes"); el resto son precios `$/kWh`. Cuando la fila trae menos
  valores que el encabezado (jubilados usa sólo los dos primeros bloques) se
  completa con las primeras columnas y queda una advertencia en `warnings`.
- Las **bandas de CAP comparten renglón con la columna de impuestos** en la
  página 5, así que de cada fila se toma el **primer** número.
- `parse_tarifa_codigo("1AG0 CS")` → `{"fila": "1AG", "tramo": 0, "segmento": "CS"}`
  (fila + tramo de consumo + segmento `CS`/`SS`, antes `N1`/`N3`).

## Dónde queda lo importado

- Store propio **`.storage/epe_tarifa.cut`** (no toca `epe_tarifa.tariff`).
- Respuesta del servicio (`return_response`): mes, cantidad de filas, códigos,
  cantidad y rangos de bandas de CAP, impuestos y `errors`.
- Diagnóstico en `sensor.epe_tarifa_datos`: `cut_month`, `cut_rows`,
  `cut_codigos`, `cut_cap_bands`, `cut_imported`, `cut_file_hash`,
  `cut_available_month` y `cut_available_checked`.
- Lo **publicado** (lo que vio la última consulta a la página) queda en el mismo
  store bajo `available`, `available_month` y `available_checked`, y se conserva
  al guardar un cuadro nuevo.
- Descarga de diagnóstico (`diagnostics.py`): el mismo resumen, sin la tabla.

## Qué hace la Fase 8b con estas filas

El cálculo de la factura ya usa las filas del CUT: cada período se describe
como una lista de **tramos** (mes del cuadro + días declarados por la factura),
los bloques mensuales se prorratean por esos días, la bonificación del
Decreto 943/2025 se aplica sólo sobre el bloque base y el CAP sale del último
cuadro del período. El modelo, las reglas y el oráculo (factura 6/26
reproducida al centavo) están en **[docs/calculo.md](calculo.md)**.

Lo que sigue sin hacer el parser:

- No elige la fila por `tarifa_codigo` (`1AG0 CS`): `parse_tarifa_codigo()` lo
  interpreta, pero el suministro se configura con zona + subsidio +
  característica (`update_tariff`).
- No programa descargas automáticas: `import_cut_latest` hay que dispararlo
  (una automatización mensual alcanza, el servicio es idempotente). El store
  conserva los últimos cuatro meses (`months`), que es lo que necesita un
  bimestre que cruza hasta tres cuadros.
- No lee la tarifa social (Decreto provincial 449/2011) ni usa el IVA del 27 %.

## Tests

- `tests/test_cut.py` y `tests/test_cut_service.py` usan un **CUT sintético**
  generado en `tests/conftest.py`: un PDF de 5 páginas armado en memoria, con
  números inventados, que cubre la ruta completa bytes → pdfminer → parser.
- El descubrimiento se prueba contra una **página sintética** (`build_cut_page()`
  en `conftest.py`, con las props escapadas como el sitio real): dos cuadros
  residenciales y uno no residencial que tiene que ignorarse. Los tests del
  servicio cubren además la idempotencia, `check`, `force`, la página caída y el
  listado irreconocible.
- `tests/test_cut_real.py` corre sobre el **texto de los CUT reales** de agosto,
  septiembre, octubre y noviembre de 2026 (`tests/fixtures/*.txt`, información
  pública de la EPE) y valida valores concretos: cuotas, precios de cada bloque,
  topes de cada tramo, las 10 bandas de CAP y los impuestos. Octubre y noviembre
  están para que un cambio de códigos o de cantidad de columnas rompa el test.
- Los PDFs **no se versionan** (≈550 kB cada uno): ver `tests/fixtures/README.md`
  para regenerar un fixture con `extract_cut_text()`.

# Changelog

Todos los cambios notables de este proyecto. Formato basado en [Keep a Changelog](https://keepachangelog.com/es/1.1.0/); las versiones siguen el `manifest.json` y cada entrada indica el rango de commits que la compone (verificado con `git log <rango>`).

## [0.1.49] - 2026-12-09 — Fase 10: el componente partido en módulos

**Rango (contenido):** ver el PR de la fase (sin tocar `manifest.json`: el bump lo hace el mantenedor).

### Cambiado

- `__init__.py` pasa de **1618 a 89 líneas**: queda sólo como *entry point* de Home Assistant (`async_setup_entry`, `async_unload_entry`, `async_migrate_entry`, `PLATFORMS` y los reexports). El resto se movió a cuatro módulos nuevos: `coordinator.py` (700), `services.py` (662), `cut_actions.py` (277) y `storage.py` (31).
- `EpeCoordinator` se compone con dos mixins —`EpeCutActions` (el camino del CUT) y `EpeServices` (el resto de los `svc_*`)— declarados **antes** de `DataUpdateCoordinator` para que el MRO resuelva primero los métodos propios. Los mixins no heredan de nada y sólo importan tipos bajo `TYPE_CHECKING`, así que no hay ciclos de import.
- El registro de servicios sale de `async_setup_entry` a `async_register_services()` / `async_unregister_services()` en `services.py`, con los mismos 12 nombres y los mismos esquemas `voluptuous`.
- CI: el job de lint instala ruff **desde `requirements_test.txt`** en vez de `pip install ruff` sin pin, para que la versión de CI y la local no se separen.

### Agregado

- **[docs/arquitectura.md](docs/arquitectura.md)**: mapa de módulos, grafo de dependencias, tabla de qué función vive en cada archivo y cómo funciona la composición con mixins. README suma la sección "Cómo está organizado el código".
- `tools/ast_equivalencia.py`: compara el **AST de cada función** entre dos revisiones y falla si un cuerpo o una firma cambian. Es la prueba de que esta fase fue un movimiento de código.

### Sin cambios

- Comportamiento: no se tocó ni un cuerpo de función. Verificado con la herramienta de arriba — **61 funciones con AST idéntico** (58 en otro archivo) y sólo dos cuerpos distintos, `async_setup_entry` y `async_unload_entry`, por el bloque de registro que se movió; para esos dos se comparan las sentencias movidas una por una.
- Cálculos (`billing.py`, `cut.py`), entidades (`unique_id`, `entity_id`, `state_class`), servicios (nombres, esquemas y respuestas) y los 113 tests, que pasan sin tocar nada más que imports.

## [0.1.47] - 2026-12-06 — Fase 9: el CUT se busca solo

**Rango (contenido):** ver el PR de la fase (sin tocar `manifest.json`: el bump lo hace el mantenedor).

### Agregado

- **`epe_tarifa.import_cut_latest`**: lee la página de la EPE, elige el cuadro residencial más reciente y lo importa. Cierra el último paso manual — ya no hay que copiar el `fileHash` del HTML. Es **idempotente**: si ese mes ya está guardado con el mismo archivo devuelve `{"imported": false}` sin descargar el PDF, así que se puede disparar con una automatización mensual. Acepta `check` (sólo consultar lo publicado), `force` (reimportar igual) y `api_key`.
- `cut.parse_cut_list(html)`: entiende cómo Astro serializa las props de cada archivo en la página (comillas escapadas como `&quot;`) y devuelve `{month, file_name, file_hash, title}` por cuadro. Sólo residenciales (`CUT_Residencial_*`); los `CUT_No_Residencial_*` se ignoran. El mes sale del nombre del archivo o del título (`Octubre_2026` → `2026-10`), los `fileHash` que no sirven para armar una URL se descartan y un HTML vacío o cambiado devuelve una lista vacía en vez de una excepción.
- `cut.latest_cut(items)`: el cuadro de mes más alto, sin depender del orden de la página (la EPE publica sólo el mes actual y el anterior).
- Atributo **`cut_available_month`** en `sensor.epe_tarifa_datos` (más `cut_available_checked`): el mes más nuevo **publicado**, que comparado con `cut_month` muestra si hay un cuadro nuevo **sin importarlo**. El store `epe_tarifa.cut` guarda el listado completo en `available` y lo conserva al importar.
- Repairs nuevos: `cut_page_failed` (la página no respondió) y `cut_list_empty` (respondió pero no se reconoció ningún `CUT_Residencial_*`, probablemente cambió el HTML).
- Tests: el listado se prueba contra una **página sintética** con las props escapadas como el sitio real (`build_cut_page()` en `tests/conftest.py`) — dos residenciales y uno no residencial que tiene que ignorarse — y el servicio cubre la importación, la idempotencia (no vuelve a bajar el PDF), `check`, `force`, la página caída y el listado irreconocible.
- Documentación: `docs/cut.md` suma "Cómo se descubre el `fileHash`" con el formato de la página, la respuesta del servicio y una plantilla para avisar que hay un CUT nuevo; README actualizado.

### Cambiado

- `import_cut_from_url` y `import_cut_latest` comparten el camino de descarga, parseo y guardado (`_import_cut`), así que los dos archivan por mes y actualizan los mismos diagnósticos. La firma y la respuesta de `import_cut_from_url` no cambian.

### Sin cambios

- Cálculos y entidades: la Fase 9 no toca el modelo de factura ni agrega sensores.

## [0.1.45] - 2026-12-06 — Fase 8b: la factura se calcula con el CUT

**Rango (contenido):** ver el PR de la fase (sin tocar `manifest.json`: el bump lo hace el mantenedor).

### Agregado

- `custom_components/epe_tarifa/billing.py`: el modelo de cálculo, en un módulo **puro** (sin Home Assistant, como `cut.py`). Un período es una lista de **tramos** — el cuadro tarifario de cada mes con los **días que declara la factura** ("Cuadro Tarifario Anterior / Intermedio / Actual") — y de ahí salen cuota, energía, CAP, leyes, IVA y ley 12692. Expone `fancy_total()`, `simulate_bill()`, `period_blocks()`, `split_kwh()`, `marginal_price()`, `band_value()`, `bloque_base_mes()`, `tramo_from_cut()` y `tramos_from_tariff()`.
- **Bloques del período**: los topes del CUT son mensuales (75/150/300 kWh) y se prorratean por los días de cada tramo → 150/300/600 en un bimestre completo. Se llenan en orden cronológico: cada kWh paga el precio del cuadro vigente el día en que se consumió, así que el precio de un bloque en la factura es el promedio de los cuadros que cruzó.
- **Bloque base (Decreto 943/2025)**: con subsidio, la bonificación llega sólo hasta el bloque base del período (300 kWh/mes en ene, feb, may, jun, jul, ago y dic; 150 kWh/mes en mar, abr, sep, oct y nov, prorrateado por días) y el excedente paga el precio pleno, que es el último bloque de la fila.
- **Reparto del consumo por días**: acumulado y truncado a entero, con el resto al último tramo (239 kWh en 11/30/19 días → 43/120/76), que es como reparte EPE.
- `period.tramos`: `set_period` acepta `tramos` como lista de `{month, dias}` o como texto `YYYY-MM;dias` por línea, y si no se pasa `dias` toma la suma de los tramos. El coordinator resuelve la fila de cada mes con `select_row(zona, subsidio, caracteristica)` sobre el store del CUT — nunca por código, que cambia todos los meses.
- `update_tariff` acepta `zona`, `subsidio` y `caracteristica`: es la definición del suministro, lo que decide qué fila del CUT se usa (por defecto zona templada cálida, con subsidio, urbano).
- El store `epe_tarifa.cut` archiva los **últimos cuatro cuadros** en `months`: un bimestre cruza hasta tres.
- Diagnóstico en `sensor.epe_tarifa_datos`: `cut_tramos` (mes, días, código y fuente de cada tramo), `cut_months`, `cut_zona`, `cut_subsidio` y `detalle_proyectado` (el desglose completo de la proyección).
- **Oráculo** en `tests/test_billing.py` (25 casos, sin Home Assistant): la factura 6/26 real (239 kWh, 21/08–20/10/2026, con los CUT de agosto, septiembre y octubre de `tests/fixtures`) se reproduce **al centavo** — cuota 7.659,78 · básico 43.573,47 (150 kWh @ 141,7681 + 89 @ 164,5896) · ley 6604 653,60 · ley 7797 2.614,41 · CAP 2.715,50 · IVA 9.720,68 · ley 12692 461,62 · **total 59.739,28**. El criterio pedido era ≤ 0,2 % de tolerancia; el test asserta además la tolerancia para dejar documentado el margen por redondeos de EPE.
- `tests/test_tramos.py` (9 casos con el fixture `hass`): `set_period` con tramos (lista y texto), errores de formato, la resolución de una fila por mes desde el store, `simulate_bill` devolviendo la factura 6/26 completa, los dos fallbacks (sin CUT y con una zona inexistente) y el archivo por meses.
- Documentación: **[docs/calculo.md](docs/calculo.md)** con las seis reglas, la tabla del oráculo y la API del módulo; README con la sección "Cálculo de la factura"; `docs/cut.md` actualizado.

### Cambiado

- `fancy_total(kwh, tramos)` y `simulate_bill(kwh, tramos)` reciben los **tramos del período** en lugar de `(tariff, meses)`, y devuelven también `cuota`, `energia`, `ley6604`, `ley7797`, `dias` y el detalle por bloque (`bloques`). Se siguen importando desde `custom_components.epe_tarifa`.
- `simulate_bill`, la proyección de `_compute()`, `register_bill` e `import_history_csv` usan el modelo nuevo. El servicio `simulate_bill` mantiene su firma (`kwh`).
- Los sensores "kWh máximo por día banda 1/2" toman los topes de los bloques del período (los del CUT prorrateados) en vez de la constante `BLOCKS`; el marginal puro es el precio del bloque donde cae la proyección, no `p3` fijo.
- Sin CUT importado todo sigue funcionando con la tarifa plana `p1`/`p2`/`p3`: `tramos_from_tariff()` la convierte en un tramo con los bloques mensuales 75/150/300, equivalente a la tabla anterior en un bimestre.

### Quitado

- `_block_total()` y `_band_value()` de `__init__.py`: el cálculo vive en `billing.py` (`band_value()` es el reemplazo directo).

### Sin cambios (a propósito)

- Ninguna entidad tocada: cero cambios de `state_class`, `unique_id` o `entity_id`; `manifest.json` y los workflows, sin tocar.

## [0.1.44] - 2026-12-06 — Fase 8a: lectura del Cuadro Tarifario Único

**Rango (contenido):** ver el PR de la fase (sin tocar `manifest.json`: el bump lo hace el mantenedor).

### Agregado

- `custom_components/epe_tarifa/cut.py`: parser del CUT de la EPE (Python puro, `pdfminer.six` importado dentro de la función y **sin excepciones**: campo ilegible → `None` + motivo en `errors`/`warnings`). Devuelve `{month, vigencia, block_limits, rows, cap_bands, taxes, errors, warnings}`; cada fila trae `cuota`, `blocks` (`hasta_kwh` acumulado mensual, `precio`), `zona`, `subsidio`, `grupo`, `caracteristica`, `descripcion`, `pagina` y los `tramos` de las filas con subsidio ("hasta 350 kWh/mes" y "mayor a 350"). También `parse_tarifa_codigo("1AG0 CS")` → fila + tramo + segmento y `cut_summary()`.
- Extracción por **filas visuales de cada página** (`extract_cut_text()`): pdfminer con coordenadas, agrupando por `y` con 2 pt de tolerancia y ordenando por `x`. El `extract_text()` plano separaba etiquetas de números y no leía nada del CUT real. Verificada contra el PDF de octubre de 2026: reproduce el fixture línea por línea.
- Reconstrucción de la tabla por **sub-bloques**: una fila numérica compartida por todos los códigos del sub-bloque (estén arriba o abajo de ella) y los tramos/bloques leídos del encabezado de esa página, que cambia de un mes a otro (octubre corta en 350 kWh/mes, noviembre en 300 o 200).
- `select_row(parsed, zona=…, subsidio=…, grupo=…, caracteristica=…, descripcion=…, codigo=…)`: busca la fila **por sección**, porque el código no es estable entre meses (octubre `1AE/1AF/1AG`, noviembre `1AB/1AC/1AD`). Compara sin acentos y prioriza la coincidencia exacta.
- Servicio `epe_tarifa.import_cut_from_url` (`file_hash`, `api_key` y `month` opcionales): descarga el PDF de `institucional-api/download/{fileHash}` con la `x-api-key` del sitio, lo parsea en el executor y lo guarda en el store nuevo `.storage/epe_tarifa.cut`. Responde (`return_response`) con mes, cantidad de filas, códigos, bandas de CAP e impuestos. Valida el `file_hash` y que la respuesta sea un PDF; errores de descarga → `HomeAssistantError` + Repairs (`cut_download_failed`, `cut_parse_empty`).
- Diagnóstico: `sensor.epe_tarifa_datos` expone `cut_month`, `cut_rows`, `cut_codigos`, `cut_cap_bands`, `cut_imported` y `cut_file_hash`; la descarga de diagnóstico incluye el mismo resumen.
- Tests: `tests/test_cut.py` (18 casos del parser, sin Home Assistant) y `tests/test_cut_service.py` (4 casos del servicio con `aioclient_mock`), sobre un **CUT sintético** de 5 páginas generado en memoria en `tests/conftest.py` — misma forma que el real, números inventados.
- Tests sobre el **CUT real**: `tests/test_cut_real.py` (22 casos) corre sobre el texto de los cuadros publicados de agosto, septiembre, octubre y noviembre de 2026 (`tests/fixtures/*.txt`, información pública de la EPE; los PDFs no se versionan) y valida valores concretos: cuotas, precios de cada bloque, topes de cada tramo, jubilados, tarifa social, uso colectivo, electrodependiente, las 10 bandas de CAP y los impuestos.
- `pdfminer.six` en `requirements_test.txt` (ya era requisito del `manifest.json`) para que el camino PDF→texto se ejercite en CI.
- Documentación: [docs/cut.md](docs/cut.md) (contrato del parser, convenciones mensual/bimestral y lo que falta) y sección "Cuadro Tarifario Único (CUT)" en el README.

### Cambiado

- `async_unload_entry` ahora también da de baja `import_cut_from_url` y `simulate_bill` (este último quedaba registrado tras descargar la entrada).

### Sin cambios (a propósito)

- **Ningún cálculo**: `fancy_total()`, `_block_total()` y `_band_value()` quedan igual, con la tabla de 3 bloques y el CAP de la tarifa vigente.
- Ninguna entidad tocada: cero cambios de `state_class`, `unique_id` o `entity_id`; `manifest.json` y los workflows, sin tocar.

## [0.1.42] - 2026-12-06 — Fase 7: estadísticas nativas del bimestre

**Rango (contenido):** `bdeb095..e75d389` (+ documentación de esta entrada).

### Agregado

- `custom_components/epe_tarifa/statistics.py`: publicación de dos series **externas** del recorder con `async_add_external_statistics` — `epe_tarifa:consumo_bimestre` (kWh) y `epe_tarifa:costo_bimestre` (ARS). Un punto por factura registrada, en su fecha de cierre a mediodía UTC, con `sum` acumulado; reimport completo idempotente por `start` en cada arranque (sin puntos diarios inventados) y no-op si `recorder` no está configurado.
- Hooks de publicación desde el coordinator: arranque de `async_setup_entry`, `register_bill` e `import_history_csv`.
- `tests/test_statistics.py` con recorder real (fixture `recorder_mock` de pytest-homeassistant): `statistics_during_period` devuelve las dos series con la suma esperada, la reimportación no duplica puntos y `get_metadata` verifica source/unidad/`mean_type`; además cubre los hooks de arranque (store sembrado) y de `register_bill`.
- `tests/conftest.py`: las anotaciones de fallo adjuntan los bloques de log ERROR de HA (con cola recortada dentro del límite de 4096 chars de GitHub), ya que los cuerpos de log de Actions no se pueden descargar.

### Documentación

- README (sección Energy Dashboard): tabla de las dos series publicadas, cómo verlas (Ajustes → Sistema → Estadísticas, tarjeta `statistics-graph`, Energy Dashboard → Dispositivos individuales) y qué NO hace todavía (sin sensor `total_increasing`; sigue #17).
- `docs/estadisticas.md`: sección **"Implementado en 0.1.42"** con las dos series y por qué esta vía no rompe los LTS existentes.

### Cambiado

- Ninguna entidad tocada: cero cambios de `state_class`, `unique_id` o `entity_id`; `_sum_period` y los sensores existentes quedan exactamente igual.

## [0.1.40] - 2026-12-06 — Fase 5: harness de tests real

**Rango (contenido, rama):** `0cfb9c1..80f7cbb` · **Release:** `854dd11` (el release apunta al commit de bump en `main`, que incluye el merge del PR).

### Agregado

- `pytest-homeassistant==2026.12.*` en `requirements_test.txt`: la pareja de `homeassistant==2026.12.*` (el paquete `pytest-homeassistant-custom-component` no tiene release para 2026.12 y su README lo declara roto; sucesor documentado en HA core).
- Config de pytest exigida por ese paquete en `pyproject.toml` (`asyncio_mode = auto`, `asyncio_default_fixture_loop_scope`, `addopts = -p no:respx`).
- Tests con el fixture `hass` real: config_flow (crear entrada, abort `already_configured`, OptionsFlow), `simulate_bill` como servicio con `return_response` sin escrituras en los stores, number (`native_value` desde `period.trifasica_dia` y llamada a `set_period`) y `_sum_period` (estadísticas preferidas sobre historial + fallback al historial completo de 66 días cuando no hay estadísticas).
- `native_unit_of_measurement = "kWh"` en el number `trifasica_dia` (`318ef2a`).
- `tests/conftest.py`: anotaciones `::error` (fallos de collect/setup/call) y `::notice` (conteo de tests) para poder diagnosticar CI sin leer logs crudos.

### Cambiado

- Eliminado el hack `_bare_hass()` de `tests/test_source_sensor_options.py` (MagicMock + `frame.async_setup` + `loop_thread_id`): los tests usan el fixture `hass` del paquete.
- Ruff desbloqueado en `__init__.py`, `config_flow.py` y `sensor.py`: sacadas las tres exclusiones de `extend-exclude` (quedó sólo `*.md`), `from .const import *` reemplazado por los 34 imports explícitos usados, `ruff check --fix` + `ruff format` (line-length 120), fixes manuales (TRY401) y eliminación de dos `noqa` muertos — sin agregar `noqa` nuevos (`1810789`).

### Documentación

- `docs/estadisticas.md`: propuesta de `state_class` para los 28 sensores, con la advertencia de que `_sum_period` lee las estadísticas de los sensores fuente (cero cambios aplicados) (`a4cf584`).

## [0.1.39] - 2026-12-06 — Fase 4: simulate_bill, number y diagnostics

**Rango:** `aff8a59..89ea25e` (contenido: `8af50b9`, `0cfb9c1`; merge `cc3130b` del PR #24; bump `89ea25e`).

### Agregado

- Servicio `epe_tarifa.simulate_bill` con `return_response`: devuelve `basico`, `cap`, `leyes`, `iva`, `ley12692`, `total`, `blended` y `bloque` con la tarifa vigente, sin persistir nada.
- Number `trifasica_dia` (configuración) para editar a mano la estimación trifásica diaria; escribe vía el servicio `set_period`.
- `diagnostics.py`: descarga de diagnóstico de la integración (todavía sin ejercitar en runtime).

### Documentación

- README: sección de `simulate_bill` y de sensores fuente configurables (`0cfb9c1`).

## [0.1.38] - 2026-12-06 — Fase 3: sensores fuente configurables

**Rango:** `90e279d..aff8a59` (contenido: `41e69a9`, `63a174d`, `8ccfebe`, `32d5e2e`; merge `5db52d2` del PR #23; bump `aff8a59`).

### Agregado

- Sensores fuente configurables: OptionsFlow con selector de sensores `device_class: energy`, entrada que se recarga sola al guardar y todos los cálculos pasan a usar los nuevos sensores.
- Menú de reconfiguración completo y errores tipados en los pasos del flow.
- Tests de los sensores fuente con `hass` (con hacks de `frame` acotados a los tests, eliminados en la Fase 5).
- `docs/Informe_Fase_3.md`: informe de handoff de la fase.

## [0.1.37] - 2026-12-06 — Fase 1 (cierre) + Fase 2: entidades, i18n y recorder

**Rango:** `5c1456e..90e279d` (merge `e6660fd` del PR #22: «Fase 1 (CI, HACS, releases) + Fase 2 (entidades, i18n, recorder)»; bump `90e279d`).

### Arreglado

- `manifest.json` ordenado como exige hassfest; `iot_class` antes de `issue_tracker` (`47ca348`, `01e6ffd`).
- Nombres de device y sensores sin el prefijo «EPE» duplicado (`a3267e3`).
- Atributos `bills`, `ledger` y `savings` fuera del historial del recorder (`31df4f6`).
- `config_flow` aborta con `already_configured` si ya existe una entrada (`f824100`).
- CI: `homeassistant` y `ruff` pineados en `requirements_test.txt` (`c68925a`).

### Agregado

- Iconos de marca locales (`custom_components/epe_tarifa/brand/`,256/512) para la validación de HACS (`590a3a6`).
- Traducciones reales de nombres de entidades (es/en) y strings en inglés que no eran traducciones (`39b9e10`).

### Documentación

- Troubleshooting en el README: entity ids y estadísticas vs `purge_keep_days` (`85daf8a`).
- `docs/INFORME_MEJORAS.md` movido desde la raíz (`d8513ec`).

## [0.1.36] - 2026-12-06 — Fase 1: CI, HACS y releases

**Rango:** `e44c4c7..5c1456e`.

### Agregado

- `docs/INFORME_MEJORAS.md`: análisis profundo y propuesta de mejoras (visual, features, roadmap) (`07278b2`).
- Workflow de CI con cuatro jobs: hassfest, HACS, ruff (check + format) y pytest (`44ab63c`).
- Workflow de release y bump a 0.1.36 (`5c1456e`).

### Arreglado

- `hacs.json` sin claves no soportadas (`domains`, `iot_class`) (`35c292b`).

## [0.1.35] - 2026-12-06

**Rango:** `d55437e..e44c4c7`.

### Cambiado

- Merge de la rama `fix/epe-tarifa-issues`: P2 (coordinador), P5 y fixes de auditoría sobre la base inicial del proyecto (`e44c4c7`).

## [0.1.34] - 2026-12-02

**Rango:** `2e7aead..d55437e`.

### Cambiado

- P2 (#16): `EpeCoordinator` sobre `DataUpdateCoordinator` + entidades `CoordinatorEntity` (`2cc2040`).

### Arreglado

- Bugs verificados y `supports_response` en los servicios (`708210e`, `41a6560`).
- Fixes de revisión: `len(m.groups())`, `proy_raw` truthy (`45fa48f`).

## [0.1.33] - 2026-10-26

**Rango:** `2e7aead`.

### Agregado

- Roll-forward del bimestre: el nuevo período arranca al vencer el cierre estimado, sin congelar la ventana.
- Sensores `kwh_promedio_dia_actual`, `kwh_max_dia_banda1` y `kwh_max_dia_banda2`.

[0.1.42]: https://github.com/pchdomotichome/epe_tarifa/compare/v0.1.40...v0.1.42
[0.1.40]: https://github.com/pchdomotichome/epe_tarifa/compare/v0.1.39...v0.1.40
[0.1.39]: https://github.com/pchdomotichome/epe_tarifa/compare/v0.1.38...v0.1.39
[0.1.38]: https://github.com/pchdomotichome/epe_tarifa/compare/v0.1.37...v0.1.38
[0.1.37]: https://github.com/pchdomotichome/epe_tarifa/compare/v0.1.36...v0.1.37
[0.1.36]: https://github.com/pchdomotichome/epe_tarifa/compare/v0.1.35...v0.1.36
[0.1.35]: https://github.com/pchdomotichome/epe_tarifa/compare/v0.1.34...v0.1.35
[0.1.34]: https://github.com/pchdomotichome/epe_tarifa/compare/v0.1.33...v0.1.34
[0.1.33]: https://github.com/pchdomotichome/epe_tarifa/compare/v0.1.32...v0.1.33

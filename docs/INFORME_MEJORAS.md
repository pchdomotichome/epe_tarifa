# Informe: análisis profundo y propuesta de mejora — **EPE Tarifa y Amortización**

> **Fecha:** 2026-12-06 · **Rama analizada:** `arena/7e627a5e-epe-tarifa` (base `e44c4c7`, v0.1.35)
> **Alcance:** lectura completa del código (`custom_components/epe_tarifa/*`, tests, docs), verificación de la integración contra las fuentes de **Home Assistant core**, **HACS** y el estado real del repositorio en GitHub (releases, issues, workflows).
> **Objetivo:** proponer mejoras y cambios para llevar el proyecto de "integración personal muy completa" a un proyecto **avanzado, profesional y con capa visual de primer nivel**, incluyendo nuevas features que aporten valor real.

---

## 1. Resumen ejecutivo

### 1.1 Qué hay hoy (fortalezas)

El backend es **sorprendentemente maduro para un proyecto personal**:

- **Receta tarifaria EPE implementada al centavo** (`fancy_total`): cuota + bloques 150/150/excedente + Leyes 6604/7797 + CAP por bandas + IVA + Ley 12692, con tests puros.
- **Arquitectura por coordinator** (`DataUpdateCoordinator` + `CoordinatorEntity`), con lock anti-carreras (`_again`/`_lock`), Repairs (`async_create_issue`) para errores recuperables, y servicios con `supports_response=OPTIONAL` (patrón moderno).
- **Doble carril proyección vs. factura real** con cierre automático de bimestres (+60 días con regla de día hábil), fase trifásica estimada, y lectura inteligente de consumo vía **estadísticas de largo plazo** con fallback a historial.
- 28 sensores, 9 servicios, i18n es/en declarado, `services.yaml` completo, `hacs.json`, licencia MIT, README funcional.

### 1.2 El diagnóstico en una frase

> **El motor está a la altura de una integración publicable; le falta toda la capa "profesional": CI, i18n real, UX de configuración, dashboard oficial y presencia visual** — y hay **10 hallazgos críticos verificados** (algunos rompen la instalación en HACS o en instalaciones ajenas a la tuya) que conviene resolver antes de cualquier feature nueva.

### 1.3 Top 10 de acciones rápidas (mayor retorno, menor esfuerzo)

| # | Acción | Por qué |
|---|--------|---------|
| 1 | Corregir `hacs.json` (claves `domains` e `iot_class` **no existen** en el schema de HACS) | La validación de HACS **falla hoy** (`vol.PREVENT_EXTRA`) |
| 2 | Publicar **release** para v0.1.34/v0.1.35 (último release: v0.1.33, 27/10/2026) | Usuarios de HACS pueden recibir una versión anterior a la correcta |
| 3 | Cerrar los **21 issues abiertos** que ya están implementados en el código | Higiene del repo; hoy parecen deuda viva |
| 4 | Arreglar nombres de entidades (prefijo "EPE" duplicado por `has_entity_name`) | Hoy se ven como *"EPE Tarifa y Amortización EPE costo energía día"* |
| 5 | `en.json` **idéntico a `es.json`** + traducciones `entity.*` en `strings.json` | i18n declarada pero inexistente |
| 6 | Mover `bills`/`ledger`/`savings` fuera de los atributos del sensor `status` | Bloat de recorder + atributos ilegibles en UI |
| 7 | Hacer configurables `SENSOR_EPE`/`SENSOR_HOME` (hoy hardcodeados) | Rompe en cualquier instalación con otros entity_ids |
| 8 | Agregar `.github/workflows` (hassfest + HACS action + ruff + pytest) | **No hay ningún CI** (directorio `.github` inexistente) |
| 9 | Guarda de instancia única en el config flow | Una segunda entrada rompe `hass.data[DOMAIN]` |
| 10 | Pack de dashboard Lovelace + capturas en README | Es la "parte visual" que hoy simplemente no existe |

---

## 2. Inventario y arquitectura actual

### 2.1 Archivos

| Archivo | Líneas | Rol | Observación |
|---|---:|---|---|
| `custom_components/epe_tarifa/__init__.py` | 1171 | **God file**: coordinator + stores + servicios + parser CSV + parser PDF + cálculos puros | Principal candidato a refactor |
| `custom_components/epe_tarifa/config_flow.py` | 214 | Creación + menú de reconfiguración (6 operaciones) | Faltan `set_period`, `import_cut_month`; errores genéricos |
| `custom_components/epe_tarifa/sensor.py` | 92 | 28 sensores `CoordinatorEntity` | Nombres/i18n a revisar (§6) |
| `custom_components/epe_tarifa/const.py` | 101 | Constantes, `SENSORS`, defaults | Defaults con fechas duras; `BLOCKS=150` hardcodeado |
| `custom_components/epe_tarifa/services.yaml` | 182 | Definición de servicios | Sin `selector:` modernos; esquema duplicado con Python |
| `custom_components/epe_tarifa/strings.json` | 152 | i18n base | **Sin sección `entity`** → `translation_key` sin efecto |
| `translations/{es,en}.json` | 152 c/u | Traducciones | `en.json` es una **copia byte a byte de `es.json`** |
| `tests/test_epe_tarifa_pure.py` | 67 | 6 tests puros | `importorskip("homeassistant")` → sin HA **no corre nada** |
| `.github/` | — | CI/CD | **No existe** |
| `hacs.json` | 11 | Metadatos HACS | **2 claves inválidas** (§3.1) |

### 2.2 Flujo de datos (hoy)

```
sensor.epe_consumo_diario_total ─┐
sensor.home_consumo_diario_total ─┼─► EpeCoordinator._compute()
                                 │      ├─ recorder: statistics_during_period (sum) → fallback historial
                                 │      ├─ stores .storage/: tariff / period / bills / ledger / savings / dolar
                                 │      ├─ dolarapi.com cada 2h (solo 08:00–16:00, force manual)
                                 │      └─ fancy_total() → 28 valores + attrs
dolarapi.com/v1/dolares/oficial ─┘      │
                                        ├─► 28× EpeSensor (DeviceInfo único)
                                        └─► attrs del sensor `status` (incluye listas COMPLETAS ⚠)
Servicios (9) ──► mutan stores ──► async_recompute() ──► sensores
Config flow (reconfigure) ──► llama a los servicios con blocking=True
```

### 2.3 Deuda de arquitectura (resumen)

1. **`__init__.py` de 1170 líneas** mezcla 6 responsabilidades. Propuesta de desglose en §4.1.
2. **Estado global frágil**: `hass.data[DOMAIN] = coordinator` (sin `entry_id`) + servicios registrados por entrada → solo funciona con exactamente una entrada, pero **nada lo garantiza**.
3. **Esquemas duplicados**: cada servicio está definido en `services.yaml` *y* en un `vol.Schema` en Python, con **deriva real** (ej.: `add_purchase.fecha/producto` son `Required` en el flow pero `Optional` en el servicio).
4. **Defaults con fechas de vencimiento** en `const.py` (`DEFAULT_TARIFF.month = "2026-08"`, `DEFAULT_PERIOD = 2026-06-22…`) → cada release nueva arrastra tarifas/períodos viejos para instalaciones nuevas.

---

## 3. Hallazgos críticos (P0) — todos verificados

### 3.1 `hacs.json` tiene claves que HACS rechaza ❌

```json
"domains": ["epe_tarifa"],   // ← no existe en el schema
"iot_class": "cloud_polling" // ← no existe en el schema
```

Verificado contra `HACS_MANIFEST_JSON_SCHEMA` de `hacs/integration` (`custom_components/hacs/utils/validate.py`), que usa **`vol.PREVENT_EXTRA`** y solo admite:
`name` (requerido), `content_in_root`, `country`, `filename`, `hacs`, `hide_default_branch`, `homeassistant`, `persistent_directory`, `render_readme`, `zip_release`.

**Impacto:** el validador `hacsjson` de HACS **falla** al validar el repo → el repositorio puede quedar marcado como inválido.
**Acción:** eliminar las dos claves (el `iot_class` correcto vive en `manifest.json`, donde ya está bien).

### 3.2 Releases desalineados con el código ❌

| | |
|---|---|
| Último **release** publicado | **v0.1.33** (2026-10-27) |
| Último **tag** en el repo | **v0.1.35** (apunta a `e44c4c7`) |
| `manifest.json` | `0.1.35` |
| Releases para v0.1.34 / v0.1.35 | **No existen** |

**Impacto:** HACS distribuye por releases; los usuarios pueden quedarse en v0.1.33 mientras el manifest ya es 0.1.35 → desactualización silenciosa y confusión en issues.
**Acción:** publicar release por tag (idealmente con GitHub Action *tag → release* automático + CHANGELOG).

### 3.3 No existe ningún CI ❌

No hay `.github` en el repo remoto (verificado: HTTP 404). Nada valida:
- **hassfest** (validación oficial de HA),
- **HACS action** (fallaría hoy por §3.1),
- **ruff / mypy**,
- **pytest** (que además hoy **no puede correr sin Home Assistant instalado**, por el `importorskip`).

**Acción:** workflows mínimos (§8.1).

### 3.4 Entity IDs de entrada hardcodeados ❌

```python
# const.py:7-8
SENSOR_EPE = "sensor.epe_consumo_diario_total"
SENSOR_HOME = "sensor.home_consumo_diario_total"
```

**Impacto:** la integración solo funciona si el usuario renombra exactamente sus sensores a esos IDs. Es el **único requisito oculto crítico** de instalación y no está ni en el config flow ni en troubleshooting del README.
**Acción (además de documentarlo):** selector de entidades en la instalación + `OptionsFlow` (§5.5).

### 3.5 Sin guarda de instancia única ❌

`config_flow.async_step_user` crea una entrada sin `self._async_abort_entries_match({})`, y `__init__.py:1021` hace `hass.data[DOMAIN] = coordinator`. Si alguien agrega una segunda entrada:

- pisa el coordinator de la primera en `hass.data`,
- re-registra los servicios,
- al descargar la primera entrada, `hass.data.pop(DOMAIN)` y **borra los servicios** mientras la segunda sigue "cargada".

**Acción:** abortar en `async_step_user` si ya existe una entrada (patrón estándar) *o* keyuear por `entry.entry_id` y registrar servicios una sola vez.

### 3.6 Atributos gigantes en el sensor `status` ❌

```python
# __init__.py:497-499
attrs["bills"]   = self.bills._data.get("list", [])    # todas las facturas
attrs["ledger"]  = self.ledger._data.get("list", [])   # todas las compras
attrs["savings"] = self.savings._data.get("list", [])  # todos los ahorros
```

**Impacto:** (a) el **recorder** persiste esos atributos en cada cambio de estado → bloat de base de datos; (b) en la UI el desplegable de atributos es ilegible; (c) exponer rutas/precios completos en un atributo no es ideal.
**Acción:**
- excluirlos del recorder vía `_unrecorded_attributes` en la entidad,
- mover el detalle a **`diagnostics.py`** (descarga desde *Dispositivos → Descargar diagnósticos*),
- y/o exponerlos solo como **respuesta de servicio** (`supports_response` ya está listo para eso).

### 3.7 Nombres de entidades duplicados visualmente ❌

`sensor.py` combina tres cosas:

```python
_attr_has_entity_name = True          # ← el nombre completo = device + entity
_attr_name = "EPE costo energía día"  # ← ya empieza con "EPE"
# device: name="EPE Tarifa y Amortización"
```

Con `has_entity_name=True`, HA compone `friendly_name = "EPE Tarifa y Amortización" + " " + "EPE costo energía día"` (verificado en `entity_registry._async_get_full_entity_name`). Resultado en UI:

> **"EPE Tarifa y Amortización EPE costo energía día"** — 28 veces, con "EPE" repetido.

**Acción:** ver §6.1 (nombres cortos + traducciones + prefijo una sola vez).

### 3.8 i18n declarada pero inexistente ❌

- `translations/en.json` es **idéntico byte a byte** a `es.json` (todo en español).
- `strings.json` **no tiene sección `entity:`**, pese a que cada sensor declara `_attr_translation_key = key` → la clave de traducción nunca resuelve y se usa el nombre hardcodeado.
- Los títulos/abort del config flow sí están traducidos (bien), pero `services.yaml` no tiene traducciones de campos (`services.*.fields` en `strings.json`).

**Acción:** §6.2.

### 3.9 21 issues abiertos cuyos fixes ya están en el código ❌

Los issues #1–#21 (`B1…B10`, `P1…P11`) corresponden a la auditoría que **ya se mergeó en v0.1.35** (el mensaje del merge lo dice explícitamente). Verifiqué que los fixes están implementados: `DataUpdateCoordinator` (#16), Repairs (#21), `supports_response` (#15), `_state_float` (#14), `_band_value` con floor (#13), fallback de `period` (#12), guardia de desvío (#11), orden de ledger (#10), docs (#9), `available` (#8), `device_info`/`translation_key` (#7), `_again` (#6), recompute del dólar (#5), reconstrucción de CSV (#3/#4), `import re` (#1), etc.

**Impacto:** 21 issues abiertos leen como "deuda sin resolver" a cualquier contribuidor o usuario.
**Acción:** cerrarlos con comentario "released in v0.1.35" (o usar *closing keywords* en el squash futuro).

### 3.10 UX de operaciones con fricción alta ⚠️

- **`remove_purchase` por índice numérico** (`config_flow.py:137`): el usuario debe mirar un atributo y calcular `0-based`. → `SelectSelector` con los productos del ledger.
- **Path del CSV con fecha concreta como default** (`config_flow.py:211`): `www/epe/epe_historico_260921.csv` — un default que caduca. → sin default o selector de archivo.
- **`except Exception` en todos los pasos del flow** (`config_flow.py:115,133,150,207`): pierden el mensaje real (`HomeAssistantError("kwh_meter requerido…")`) y muestran siempre *"Error al ejecutar la operación"*. → capturar `HomeAssistantError` y volcar `str(exc)` en `errors`.
- **`set_period` no está en el menú de reconfiguración** (`MENU_OPTIONS`), a pesar de ser servicio documentado → **no se puede fijar el período desde la UI**. Ídem `import_cut_month` y `add_saved_period`.

---

## 4. Calidad de código y arquitectura (P1)

### 4.1 Descomponer `__init__.py` (1171 líneas)

Propuesta de estructura:

```
custom_components/epe_tarifa/
├── __init__.py        # solo setup/unload + registro de servicios (~150 líneas)
├── coordinator.py     # EpeCoordinator: compute, window, sums, notify, repairs
├── billing.py         # puros: _block_total, _band_value, fancy_total (ya casi son puros ✓)
├── parsing.py         # _parse_history_csv, _parse_cut_pdf, _parse_cap_bands_csv
├── storage.py         # EpeStore + constantes de stores
├── services.py        # esquemas vol ÚNICA fuente de verdad (generar docs desde aquí)
├── sensor.py
├── config_flow.py
├── const.py
└── (futuros) button.py / binary_sensor.py / number.py / calendar.py / diagnostics.py
```

**Ganancias:** tests unitarios sin tocar HA (los cálculos ya son puros), revisiones más fáciles, y `from .const import *` (línea 27) deja de ser necesario.

### 4.2 Higiene de código concreta

| Problema | Evidencia | Acción |
|---|---|---|
| Wildcard import | `__init__.py:27 from .const import *` | imports explícitos / `__all__` |
| `except Exception` en config flow | `config_flow.py:115…` | `except HomeAssistantError as exc` + mensaje |
| Repairs vía `call_soon_threadsafe` | `__init__.py:165` | llamar directo si ya se está en el event loop |
| Tipos incompletos | `EpeSensor(coordinator, …)` sin anotar | `coordinator: EpeCoordinator` + `from __future__` ya está ✓ |
| `pdfminer.six` obligatorio en `manifest.requirements` | `manifest.json` | **migrar a `pypdf`** (más liviano, sin `cryptography`) o documentar peso; además es dependencia instalada aunque nunca se use el PDF |
| `BLOCKS = 150` hardcodeado | `const.py:13` | mover a la tarifa (`b1`, `b2`): si EPE cambia el corte de bloques, hoy hay que hacer release |
| Defaults fechados | `const.py:17-46` | shipping "vacío" + prompt de configuración en el primer arranque |
| Path traversal blando | `hass.config.path(path)` acepta `../` | normalizar y exigir que quede bajo `/config` (servicio admin, riesgo bajo, pero es 3 líneas) |
| Sin `async_remove_entry` | — | borrar/respaldar stores al eliminar la entrada |
| Sin `diagnostics.py` | — | añadir (patrón estándar de HA para soporte) |
| Ventana del dólar 08–16 hardcodeada | `__init__.py:174` | opción de configuración |
| Solo dólar *oficial* | `const.py:10` | §7.4 (blue/mep/cripto) |

### 4.3 Tests: estado y plan

Hoy: **6 tests puros**, y `pytest.importorskip("homeassistant")` hace que **sin HA instalado todo se saltee en silencio** — es decir, el CI (cuando exista) podría estar en verde sin ejecutar un solo test.

Plan mínimo:
1. `requirements_test.txt` + `pytest.ini` (`testpaths = tests`).
2. **`pytest-homeassistant-custom-component`** → tests de `config_flow` (crear entrada, abortar duplicada, errores de servicio), de servicios (respuestas) y del coordinator con sensores mock.
3. Fixtures: un **CSV real** de ejemplo + un **PDF CUT mínimo** generado en el test → cubrir `_parse_history_csv` (alias de columnas, decimal con coma, fechas `dd/mm/aaaa`) y `_parse_cut_pdf` (regex de P3, bandas CAP).
4. Cobertura objetivo razonable: `billing.py` >90%, coordinator >60%.

### 4.4 Servicios: una sola fuente de verdad

Hoy los esquemas viven duplicados (`services.yaml` ↔ `vol.Schema` en `__init__.py`) y ya divergieron. Recomendación práctica:
- definir el esquema **en Python** (fuente de verdad),
- en `services.yaml` agregar **`selector:`** por campo (HA los usa para renderizar pickers modernos en la UI de servicios) manteniendo name/description,
- añadir en `strings.json` la sección `services.<svc>.fields.*` para i18n de los campos.

---

## 5. UX de configuración y servicios (P1)

### 5.1 Instalación: preguntar lo importante

Hoy `async_step_user` muestra un formulario **vacío** y crea la entrada con defaults. Propuesta:

1. **Paso 1 — Sensores fuente:** `EntitySelector` (filtro `domain: sensor`, `device_class: energy`) para *consumo EPE* y *consumo hogar* (+ explicación del esquema típico con inversor Sim6000ES).
2. **Paso 2 — Opciones iniciales:** tipo de dólar, si activa importación CSV, etc.
3. Crear entrada con `title` descriptivo (ej. `"EPE Tarifa · desde 2026-06"`).

### 5.2 Menú de reconfiguración completo

Agregar a `MENU_OPTIONS`: **`set_period`**, **`import_cut_month`**, **`add_saved_period`**. Hoy las tres solo se pueden invocar desde Developer Tools → Services.

### 5.3 Formularios largos: secciones o wizard

`register_bill` tiene **12 campos** en una pantalla. Con HA moderno se puede:
- `SectionSelector` (secciones colapsables: *Período · Medidor · Desglose de la factura*), o
- wizard de 2 pasos (período+medidor → importes).

### 5.4 Importar archivos sin escribir rutas

`FileUploadSelector` en el config flow para **CSV y PDF** (HA entrega los bytes y la integración los escribe en `.storage/` o `/config/www/epe/`). Elimina el 100% de los errores de path y el default caducado del §3.10.

### 5.5 `OptionsFlow` (nuevo)

| Opción | Tipo | Default |
|---|---|---|
| Sensor consumo EPE | `EntitySelector` | actual hardcode |
| Sensor consumo hogar | `EntitySelector` | actual hardcode |
| Tipo de dólar (oficial/blue/mep/cripto) | `SelectSelector` | oficial |
| Ventana de actualización del dólar | texto `HH-HH` | 08-16 |
| Alerta: umbral % de desvío | `NumberSelector` | 10 |
| Alerta: días antes del cierre | `NumberSelector` | 3 |

> Esto resuelve de raíz el hallazgo P0 §3.4 y habilita las alertas de §7.2.

### 5.6 `trifasica_dia` no es editable

`period["trifasica_dia"]` solo se escribe dentro de `register_bill` (`__init__.py:640`); `set_period` no lo acepta y no hay entidad para ello. El usuario **no puede corregir a mano la estimación trifásica** (que es exactamente el tipo de dato que requiere ajuste humano). → añadir al servicio `set_period` **y** (mejor) un `number` entity (§7.3).

---

## 6. Parte visual

Esta es, junto con el CI, la mayor brecha entre el proyecto actual y uno "profesional".

### 6.1 Entidades: nombres, iconos, meta

**Problema actual** (§3.7): prefijo "EPE" duplicado en los 28 sensores.

**Propuesta de nomenclatura** (patrón HA con `has_entity_name=True`):

- Device: `EPE Tarifa` (nombre corto) — o "EPE · Energía y Amortización".
- Entidades: **sin** el prefijo "EPE": `Costo energía día`, `Ahorro acumulado`, `Amortización recuperada`…
- Nombre completo resultante en UI: *"EPE Tarifa · Costo energía día"* — una sola vez el prefijo.

**Otros ajustes visuales de entidades:**

| Tema | Hoy | Propuesta |
|---|---|---|
| Precisión | `round()` en `native_value` | `suggested_display_precision` (el usuario puede cambiar decimales sin que el integrador redondee) |
| Activación por defecto | 28 sensores **todos activos** → spam en el selector de entidades | `entity_registry_enabled_default=False` en secundarios: `kwh_max_dia_banda1/2`, `ledger_count`, `kwh_promedio_dia_actual`, `kwh_red_dia_estimado`, `marginal_puro`… (dejar ~12 principales) |
| Sensores "gauge" con `state_class: total` | `total_proyectado_periodo`, `total_factura_periodo` | revisar: son *valores de estado*, no acumulados → hoy ensucian las estadísticas de largo plazo (LTS) con `sum` irreales; o marcar `state_class: measurement` (sin device_class monetario) o aceptar LTS solo de los acumulados reales |
| Energy Dashboard | `kwh_red_periodo_actual` es `total` | pasar a **`total_increasing`** (+ `last_reset` = inicio de período) para que sea elegible como *consumo de red* en el **Energy Dashboard** de HA (§7.1) |
| Iconografía | 28 icons MDI correctos pero heterogéneos | guía por grupo: ⚡ energía (`transmission-tower`), 💲 dinero (`cash`, `hand-coin`, `solar-panel`), 📅 tiempo (`calendar-clock`), 📊 cálculo (`calculator`, `compare`); usar `mdi:lightning-bolt` para lo principal y reservar `outline` para diagnósticos |
| DeviceInfo | `manufacturer="EPE"`, `model="epe_tarifa"` | agregar `sw_version` (versión de la integración), `suggested_area="Energía"`, y `via_device` si algún día hay sub-dispositivos |
| Estado `status` | diagnostic ✓ | mantener, pero con atributos livianos (§3.6) |

### 6.2 i18n real (es/en)

1. `strings.json` con la sección completa de entidades:

```json
"entity": {
  "sensor": {
    "costo_epe_dia": { "name": "Costo energía día" },
    "amortizacion_pct": { "name": "Amortización recuperada" },
    "dolar_oficial": { "name": "Dólar oficial (venta)" }
  }
}
```

2. `en.json` traducido **de verdad** (hoy es copia de `es.json`).
3. `state`/`state_attributes` traducidos donde aplique (ej. atributo `tariff_month`).
4. `services.<svc>.fields.*` en `strings.json` para i18n del panel de servicios.
5. Validación en CI: script que verifique que `es.json` y `en.json` tienen las **mismas claves** (evita regresión a copias).

### 6.3 Marca e identidad

- **Icono de marca:** PR a [`home-assistant/brands`](https://github.com/home-assistant/brands) → `custom_integrations/epe_tarifa/` (icono 128×128). Sin eso, la integración se ve como el puzzle genérico en *Ajustes → Dispositivos y servicios*.
- **Logo propio** para README y release notes (un solo asset, PNG/SVG).
- **Topics del repo** (hoy: ninguno): `home-assistant`, `hacs`, `solar`, `energy`, `argentina`, `epe`.
- Badges en README: HACS ✓ · HA ≥2025.5 · release · build · license.

### 6.4 🎨 Dashboard Lovelace oficial (la pieza central)

Hoy **no existe ningún artefacto visual del proyecto**: ni dashboard, ni capturas, ni plantillas de automatización. Propongo publicar un **pack de dashboard** en el repo:

```
dashboard/
├── epe_tarifa_resumen.yaml        # pestaña principal
├── epe_tarifa_amortizacion.yaml   # pestaña ROI
├── epe_tarifa_alertas.yaml        # pestaña topes/alertas
└── capturas/                      # screenshots para README
```

**Pestaña 1 — Resumen (la que verías a diario):**

| Tarjeta | Entidad / datos | Tipo |
|---|---|---|
| Gauge **Amortización** (0–100 %, verde/ámbar/rojo) | `amortizacion_pct` | `gauge` |
| Gauge **Desvío** proyectado vs real | `desvio_pct` | `gauge` |
| Stat ×4: ahorro USD, inversión USD, meses restantes, blended | sensores | `statistics-graph` / `entities` |
| **Barra apilada diaria**: consumo EPE vs ahorro (ARS) | `costo_epe_dia` + `costo_ahorro_dia` | `history-graph` (o ApexCharts) |
| **Desglose de la última factura** | `attrs.detalle_ultima` (`{concepto, monto}`) | `flex-table` / `apexcharts-bar` (el código ya lo prepara para esto) |
| **Estado del período** (días restantes, cierre efectivo/pendiente, banda actual) | `attrs.cierre_*`, `dias_restantes_periodo` | `markdown` |
| Dólar oficial + actualización | `dolar_oficial` | `entities` con `secondary_info: last-updated` |

*Ejemplo (tarjeta de estado del período):*

```yaml
type: markdown
title: Período en curso
content: >
  **Inicio:** {{ state_attr('sensor.epe_tarifa_status','periodo_actual_inicio') }}
  **Cierre:** {{ state_attr('sensor.epe_tarifa_status','periodo_actual_cierre') }}
  **Faltan:** {{ state_attr('sensor.epe_tarifa_status','dias_restantes_periodo') }} días
  {% if state_attr('sensor.epe_tarifa_status','factura_pendiente') %}
  ⚠️ Hay un bimestre cerrado **sin factura registrada** (cierre estimado:
  {{ state_attr('sensor.epe_tarifa_status','cierre_pendiente') }})
  {% endif %}
```

**Pestaña 2 — Amortización / ROI:**

- **Timeline** `ahorro_acumulado_usd` vs `inversion_total_usd` (ApexCharts o `history-graph` con dos series) → el cruce es el momento de "pago recuperado".
- Proyección: `meses_restantes` + fecha estimada de recuperación (ver §7.6).
- Ledger de compras como `flex-table` (fecha · producto · ARS · USD).
- Valorización del ahorro **oficial vs blue** si se añade la serie de §7.4.

**Pestaña 3 — Topes y alertas:**

- Tarjetas "kWh diarios máximos para no pasar de banda" (`kwh_max_dia_banda1/2`) con semáforo contra el consumo real del día.
- `binary_sensor` de factura pendiente (§7.3) como **badge** en el header.
- Mini-gráfico de **marginal fiscal vs blended** para decidir cuándo conviene consumir de red.

**Detalles de estilo profesional:**
- layout `type: sections` (HA 2025) o grid 4 columnas; consistencia de colores por dominio (dinero = amarillo/verde, energía = naranja, alertas = rojo).
- `badges` en la cabecera con los 3-4 sensores clave.
- Documentar en README: *"Importar dashboard en 30 segundos"* (copiar YAML a `config/lovelace/` o pegar en *Editar dashboard → Importar*).

### 6.5 README y presencia visual

| Hoy | Propuesta |
|---|---|
| Sin capturas | 3 screenshots: dashboard, config flow, panel de sensores (+ GIF de instalación HACS) |
| Sin badges | HACS · HA version · release · CI · license |
| Sin tabla de entidades | tabla generada desde `SENSORS` (nombre, unidad, device_class, uso) |
| Sin changelog | `CHANGELOG.md` (Keep a Changelog) + releases con notas |
| Sin sección troubleshooting | entity IDs requeridos (§3.4), recorder/`purge_keep_days`, dólar fuera de ventana, PDF no parseable |
| Sin guía de automatizaciones | §7.2 (blueprints) |

---

## 7. Nuevas features propuestas

Priorizadas por **valor/esfuerzo**. Las tres primeras son las que más cambian la percepción del producto.

### 7.1 ⭐ Compatibilidad con el **Energy Dashboard** de HA — valor: alto · esfuerzo: bajo

HA puede mostrar *consumo de red* y *costo* si el sensor cumple `device_class: energy` + `state_class: total_increasing`. Propongo:

- `kwh_red_periodo_actual` → `total_increasing` con `last_reset` = inicio de período (ya calculado en `_compute`),
- sensor nuevo `sensor.epe_energia_red_acumulada` (acumulado monotónico con reset por período) pensado *específicamente* para el Energy Dashboard,
- documentar en README el paso: *Ajustes → Energía → Red → añadir sensor*.

**Resultado:** gráficos oficiales de HA de consumo/costo con la tarifa EPE, sin trucos.

### 7.2 ⭐ Pack de alertas y blueprints — valor: alto · esfuerzo: medio

Publicar en `blueprints/` automatizaciones importables con un click:

1. **"No pasar al bloque 2/3"**: dispara cuando `kwh_red_dia_estimado > kwh_max_dia_banda1` → notificación *"Vas a entrar al bloque 2; te cuesta $X/kWh más"*.
2. **"Factura pendiente"**: cuando `attrs.factura_pendiente = true` durante N días.
3. **"Desvío de factura"**: `desvio_pct > umbral` → *"La factura vino X% arriba de lo proyectado"*.
4. **"Cierre de bimestre"**: T-3 días → recordatorio con proyección total.
5. **"Dólar alto"**: umbral de dólar para decisiones de compra en USD.

Implementación: `binary_sensor`/`button` nuevos (§7.3) + los blueprints; sin depender de que el usuario escriba templates.

### 7.3 Plataformas nuevas (botones, binarios, número, calendario) — valor: medio-alto · esfuerzo: bajo-medio

| Plataforma | Entidad | Acción |
|---|---|---|
| `button` | `Actualizar dólar` · `Recalcular` · `Registrar factura` (abre flow) | hoy solo servicios escondidos |
| `binary_sensor` | `Factura pendiente` · `Período cerrado sin facturar` | base para alertas/badges |
| `number` | `kWh trifásicos/día (estimado)` | corrige a mano la estimación (§5.6) |
| `calendar` | `Períodos de facturación` | se ve en el calendario de HA; colores por estado (en curso / cerrado / facturado) |
| `select` | `Tipo de dólar` | cambia la cotización usada en USD (§7.4) |

### 7.4 ⭐ Dólar multiplex + serie histórica — valor: alto en AR · esfuerzo: medio

`dolarapi.com` sirve `/v1/dolares/{oficial,blue,mep,cripto,...}`; hoy solo se pide `oficial`.

- **Select de tipo** (§7.3) → todos los sensores USD usan la elegida.
- **Snapshot diario** en un store nuevo (`dolar_history`) al refrescar → serie histórica para gráfico de evolución y para **valorizar el ahorro histórico al dólar del día** (hoy `register_bill` congela el dólar del momento; está bien, pero poder revervaluar es interesante).
- Sensor nuevo **brecha** `(blue − oficial)/oficial %`.
- Gráfico en la pestaña "Amortización": ahorro acumulado en la moneda elegida.

### 7.5 Simulador *what-if* de consumo — valor: medio-alto · esfuerzo: bajo

Nuevo servicio **`simulate_bill`** (`supports_response=OPTIONAL`, ya es el patrón del repo):

```yaml
service: epe_tarifa.simulate_bill
data: { kwh: 420 }
# → { basico, impuestos, cap, iva, ley12692, total, blended, bloque: "P3" }
```

Combina con un `input_number` *"¿Y si consumo X kWh?"* → tarjeta de simulación en el dashboard. Es **reutilizar `fancy_total`**, que ya existe y está testeado: altísimo valor por esfuerzo casi nulo. Además permite alertas tipo *"si sigues así, cerrarás en 480 kWh (bloque 3)"*.

### 7.6 Fecha estimada de amortización — valor: medio · esfuerzo: muy bajo

Además de `meses_restantes`, exponer `fecha_amortizacion` (hoy + meses restantes → `date`), más legible en tarjetas y calendarios.

### 7.7 Diagnósticos y export — valor: medio · esfuerzo: bajo

- `diagnostics.py` con dump de stores (tarifa, período, facturas, ledger, ahorros, dólar) → soporte sin pedir logs.
- Servicio `export_history_csv` (genera CSV desde `bills`/`savings` hacia `/config/www/epe/`) → backup/edición fuera de HA.

### 7.8 Repairs con flujo de reparación — valor: medio · esfuerzo: bajo

Hoy los issues son `is_fixable=False`. Convertir `dolar_unavailable` y `cut_pdf_failed` en **issues arreglables** (botón → reintentar / re-elegir archivo). Es el patrón profesional de HA.

### 7.9 Auto-import del CUT — valor: potencialmente alto · esfuerzo: medio + **investigación**

Si EPE publica los PDF del Cuadro Tarifario en una URL estable, un `update`/`import_cut_month` automático mensual eliminaría el mantenimiento manual de tarifas (el mayor punto de mantenimiento del proyecto hoy). **Requiere investigar** la fuente (no verificable desde este entorno). Alternativa si no hay URL estable: recordatorio programado al cambiar de bimestre vía `calendar`/`button`.

### 7.10 Comparativas y escenarios (futuro)

- **Con FV vs sin FV** ya está implícito (`total_sin_fv`); exponerlo como serie histórica comparada en el dashboard.
- **Tarifa social EPE** (si aplica al usuario): escenario de comparación de receta.
- **Proyección de ahorro anual** y *"punto de equilibrio"* (kWh/día que hace que la cuota se pague sola).

### Matriz valor/esfuerzo

| Feature | Valor | Esfuerzo | Prioridad |
|---|---|---|---|
| Energy Dashboard (7.1) | ★★★ | Bajo | **P1** |
| Blueprints de alertas (7.2) | ★★★ | Medio | **P1** |
| Simulador `simulate_bill` (7.5) | ★★★ | Muy bajo | **P1** |
| Botones/binarios/número/calendario (7.3) | ★★☆ | Bajo-medio | **P1** |
| Dólar multiplex + serie (7.4) | ★★★ (AR) | Medio | **P2** |
| Diagnósticos + export (7.7) | ★★☆ | Bajo | **P2** |
| Repairs arreglables (7.8) | ★★☆ | Bajo | **P2** |
| Auto-import CUT (7.9) | ★★★? | Medio+invest. | **P3** |
| Escenarios futuros (7.10) | ★★☆ | Medio | **P3** |

---

## 8. Infraestructura y ingeniería (P1)

### 8.1 CI mínimo (medio día de trabajo)

```yaml
# .github/workflows/ci.yml (esquema)
jobs:
  hassfest:      # home-assistant/actions/hassfest
  hacs:          # hacs/action@main  (fallaría hoy por §3.1 — buen primer test)
  lint:          # ruff check + ruff format --check
  test:          # pip install -r requirements_test.txt && pytest --cov
```

Opcionales en fase 2: `mypy` (empezar sin `--strict`), script de **paridad es/en** de traducciones, `pre-commit` con ruff.

### 8.2 Release automatizado

- `CHANGELOG.md` Keep-a-Changelog.
- Action `on: push: tags: v*` → crea el **release** de GitHub con las notas (evita repetir el hallazgo §3.2).
- Alinear `manifest.json` `version` ↔ tag ↔ release en el mismo paso (check en CI: comparar tag con manifest).

### 8.3 Proyecto open-source

- Cerrar los 21 issues (§3.9).
- `ISSUE_TEMPLATE/` (bug / feature) + `PULL_REQUEST_TEMPLATE.md`.
- `CONTRIBUTING.md` (cómo correr tests, cómo regenerar defaults) + `SECURITY.md`.
- Topics y descripción del repo (§6.3).

---

## 9. Roadmap priorizado

### Fase 0 — *Fundamentos* (1–2 días) — **bloqueante para publicar bien**

1. `hacs.json`: eliminar `domains` e `iot_class` (§3.1).
2. Publicar releases v0.1.34/v0.1.35 + action tag→release (§3.2, §8.2).
3. Cerrar 21 issues (§3.9).
4. `en.json` real + sección `entity` en `strings.json` + nombres sin doble "EPE" (§3.7, §3.8, §6.1, §6.2).
5. Sacar `bills/ledger/savings` de los atributos + `_unrecorded_attributes` (§3.6).
6. Guarda de instancia única (§3.5).
7. Documentar entity IDs requeridos en README (o directamente hacerlos configurables — Fase 1).

### Fase 1 — *UX de configuración* (3–5 días)

1. Instalación con `EntitySelector` para los 2 sensores fuente + `OptionsFlow` (§5.1, §5.5).
2. Menú completo (`set_period`, `import_cut_month`, `add_saved_period`) (§5.2).
3. Errores reales en el flow + `remove_purchase` por select + sin default de path (§3.10).
4. `FileUploadSelector` para CSV/PDF (§5.4).
5. `trifasica_dia` editable (servicio + `number`) (§5.6, §7.3).

### Fase 2 — *Presencia visual* (1 semana)

1. Pack de dashboard Lovelace + capturas (§6.4).
2. README con badges, screenshots, tabla de entidades, troubleshooting (§6.5).
3. Icono de marca (PR a `home-assistant/brands`) + logo + topics (§6.3).
4. `entity_registry_enabled_default` selectivo + `suggested_display_precision` (§6.1).

### Fase 3 — *Features de alto valor* (1–2 semanas)

1. Energy Dashboard (§7.1) · 2. Blueprints de alertas (§7.2) · 3. Simulador (§7.5) · 4. Botones/binarios/calendario (§7.3) · 5. Dólar multiplex (§7.4).

### Fase 4 — *Madurez de ingeniería* (continua)

1. Refactor de `__init__.py` en módulos (§4.1) + quitar wildcard import.
2. CI completo + `pytest-homeassistant-custom-component` + fixtures CSV/PDF (§4.3, §8.1).
3. `diagnostics.py`, repairs arreglables, `pdfminer→pypdf` (§4.2, §7.7, §7.8).
4. Investigar auto-import del CUT (§7.9).

---

## 10. Anexo

### A. Checklist de "definición de hecho" para cada PR futuro

- [ ] `hassfest` + `hacs/action` en verde (CI)
- [ ] `ruff check` + tests nuevos para el cambio
- [ ] `strings.json` **y** `es.json` **y** `en.json` actualizados (misma estructura de claves)
- [ ] `services.yaml` y el esquema Python coinciden
- [ ] `manifest.json` `version` + tag + `CHANGELOG.md`
- [ ] Sin atributos grandes en entidades (recorder)
- [ ] Sin entity IDs/fechas/paths hardcodeados fuera de `const.py` (y revisar que no caduquen)

### B. Métricas de calidad propuestas

| Métrica | Hoy | Objetivo |
|---|---|---|
| CI | ❌ no existe | hassfest + HACS + lint + tests |
| Issues abiertos | 21 (ya resueltos) | 0 o backlog real |
| Último release vs manifest | v0.1.33 vs 0.1.35 | 1:1 |
| `hacs.json` válido | ❌ | ✓ |
| Tests | 6 (sin HA se saltan) | >40 con HA + fixtures |
| i18n en | copia de es | traducción real |
| Líneas en `__init__.py` | 1171 | <300 (setup) |
| Capturas/dashboard | 0 | 3+ dashboard pack |

### C. Referencias de patrones usados como base

- Validación de `hacs.json`: `hacs/integration` → `custom_components/hacs/utils/validate.py` (`HACS_MANIFEST_JSON_SCHEMA`, `vol.PREVENT_EXTRA`).
- Composición de nombres con `has_entity_name`: `home-assistant/core` → `helpers/entity_registry._async_get_full_entity_name`.
- Releases del repo: `gh release list` → último **v0.1.33** (2026-10-27); tag `v0.1.35` existe sin release asociado.
- Issues abiertos: `gh issue list` → #1…#21 (auditoría B/P ya implementada en el merge `e44c4c7`).

---

*Informe generado a partir de la revisión completa del repositorio. Todos los hallazgos críticos fueron verificados contra el código o contra las fuentes oficiales de HACS/Home Assistant, no son especulativos.*

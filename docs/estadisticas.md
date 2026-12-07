# Propuesta: `state_class` y series de estadísticas a largo plazo

> **Fase 5 — documento de propuesta.** Este archivo no cambia código: ningún
> `state_class`, `device_class`, `unique_id`, `entity_id`, unidad o precisión
> se toca en esta fase. La implementación, si se aprueba, va en la fase de
> estadísticas.

## Cómo decide Home Assistant qué serie graba

El `state_class` del sensor determina qué estadísticas de largo plazo (LTS)
genera el recorder:

| `state_class` | Serie útil | Comportamiento de reinicios |
|---|---|---|
| `measurement` | `mean`, `min`, `max` | No hay `sum`; cada estado se promedia |
| `total` | `sum` (y `mean`) | Los saltos **firmados** modifican `sum`: si el estado baja (reinicio), `sum` baja; la serie larga queda en sierra, no en acumulado |
| `total` + `last_reset` | `sum` con reinicio explícito | El componente informa el reinicio y el recorder reancla la base: `sum` sigue siendo un acumulado coherente entre reinicios |
| `total_increasing` | `sum` monótono | El recorder detecta reinicios por caída y sigue acumulando |
| `None` | Sin estadísticas | — |

Restricción fija: **`device_class: monetary` sólo admite `state_class: total`**
(una métrica monetaria no puede declararse `measurement`). Los sensores con
`device_class: None` no tienen esa atadura.

En esta integración hay **28 sensores**: 13 con `total`, 14 con `measurement`
y 1 con `state_class: None` (`status`). **Ninguno es `total_increasing`.**

## Los 28 sensores

Las claves son las de `const.SENSORS` (el `entity_id` se deriva del nombre de
la entidad dentro del dispositivo `EPE Tarifa`).

| # | sensor (clave) | state_class actual | device_class | ¿Es realmente acumulativo? | Opción recomendada (fase de estadísticas) |
|---|---|---|---|---|---|
| 1 | `kwh_red_periodo_anterior` | total | energy | No: valor **del período cerrado** (paso por bimestre) | `total` + `last_reset` al abrir cada período |
| 2 | `kwh_red_periodo_actual` | total | energy | Sólo **dentro** del período; reinicia en cada apertura | `total` + `last_reset` al abrir cada período |
| 3 | `kwh_home_periodo` | total | energy | Sólo dentro del período; reinicia | `total` + `last_reset` al abrir cada período |
| 4 | `kwh_trifasica_periodo` | total | energy | Sólo dentro del período; reinicia | `total` + `last_reset` al abrir cada período |
| 5 | `kwh_trifasica_dia` | measurement | — | No: estimación diaria puntual | Mantener `measurement` |
| 6 | `kwh_red_dia_estimado` | measurement | — | No: estimación/proyección del día | Mantener `measurement` |
| 7 | `kwh_promedio_dia_actual` | measurement | — | No: promedio en curso | Mantener `measurement` |
| 8 | `kwh_max_dia_banda1` | measurement | — | No: umbral de banda | Mantener `measurement` |
| 9 | `kwh_max_dia_banda2` | measurement | — | No: umbral de banda | Mantener `measurement` |
| 10 | `costo_epe_dia` | total | monetary | No: **costo del día**, reinicia cada día | `total` + `last_reset` diario |
| 11 | `costo_ahorro_dia` | total | monetary | No: costo del día, reinicia | `total` + `last_reset` diario |
| 12 | `costo_consumo_dia` | total | monetary | No: costo del día, reinicia | `total` + `last_reset` diario |
| 13 | `blended` | measurement | — | No: precio ponderado (ARS/kWh) | Mantener `measurement` |
| 14 | `total_proyectado_periodo` | total | monetary | **No: es una proyección** que se reajusta en cada cálculo | Mantener `total` (único válido para `monetary`); no interpretar su `sum`. Si la serie importa, valorar un sensor nuevo `measurement` con `device_class: None` justificadamente |
| 15 | `kwh_red_proyectado` | measurement | — | No: proyección del período | Mantener `measurement` |
| 16 | `total_factura_periodo` | total | monetary | **No: es el total de la última factura** (paso por bimestre) | Mantener `total` (restricción `monetary`); no interpretar su `sum` como histórico |
| 17 | `desvio_pct` | measurement | — | No: porcentaje | Mantener `measurement` |
| 18 | `marginal_puro` | measurement | — | No: precio marginal | Mantener `measurement` |
| 19 | `marginal_fiscal` | measurement | — | No: precio marginal | Mantener `measurement` |
| 20 | `kwh_factura_meter` | total | energy | No: kWh **facturados de la última factura** (paso) | `total` + `last_reset` al emitirse cada factura |
| 21 | `dolar_oficial` | measurement | — | No: tipo de cambio | Mantener `measurement` |
| 22 | `inversion_total_usd` | total | monetary | **Sí**, monotónico (sólo suma inversiones) | Mantener `total` |
| 23 | `inversion_total_ars` | total | monetary | Sí, monotónico | Mantener `total` |
| 24 | `ahorro_acumulado_usd` | total | monetary | Sí, monotónico | Mantener `total` |
| 25 | `amortizacion_pct` | measurement | — | No: porcentaje | Mantener `measurement` |
| 26 | `meses_restantes` | measurement | — | No: cuenta regresiva | Mantener `measurement` |
| 27 | `ledger_count` | measurement | — | No: es un **contador** monotónico (`len` del libro) hoy mal clasificado como `measurement` | `total` (o `total_increasing`; sin reinicios, ambos series equivalen) |
| 28 | `status` | None | — | No: estado operativo | Mantener `None` (sin estadísticas) |

## Por qué `total_proyectado_periodo`, `total_factura_periodo` y `costo_*_dia` no son acumulativos

- **`total_proyectado_periodo`** es una **proyección** del total del período:
  no crece con el consumo, se **reemplaza** en cada recálculo (sube y baja).
  Con `state_class: total`, el recorder suma los saltos firmados de esa
  proyección: la serie `sum` de largo plazo termina siendo el ruido de los
  reajustes, no dinero consumido.
- **`total_factura_periodo`** es un **paso por factura**: cambia una vez por
  bimestre y queda constante. Su `sum` sólo refleja la diferencia entre facturas
  consecutivas; nunca representa «cuánto se consumió en total».
- **`costo_epe_dia` / `costo_ahorro_dia` / `costo_consumo_dia`** son costos
  **diarios**: cada día el estado vuelve a arrancar desde (aproximadamente) 0.
  Con `total` sin `last_reset`, cada reinicio **resta** el valor anterior al
  `sum`: la serie larga queda en sierra y su `mean`/`sum` no responden «cuánto
  costó el mes». Además, al ser `monetary`, no pueden migrar a `measurement`.

En los tres grupos, la serie LTS **no es utilizable como acumulado** mientras
no se les declare un reinicio explícito (`last_reset`) o se dejen como
estado puntual (recomendado: conservar `total` por la restricción de
`monetary` y no consumir su `sum`).

## ⚠️ Los sensores fuente NO se pueden tocar a la ligera

`_sum_period()` (`custom_components/epe_tarifa/__init__.py:259`) **lee las
estadísticas** —no los estados en crudo— de los sensores de la integración
fuente:

- `sensor.epe_consumo_diario_total` (`const.SENSOR_EPE`)
- `sensor.home_consumo_diario_total` (`const.SENSOR_HOME`)

Estrategia actual: primero `statistics_during_period` (`sum` del rango, línea
323) y sólo si no hay datos, historial (`_sum_period_hist`, línea 278). De
esas sumas salen el consumo del bimestre, el proyectado, los costos y todo el
ledger.

**Cambiar el `state_class` (o el `device_class`/unidad) de esos dos sensores
en su integración de origen rompe esta integración**, no sólo un gráfico: si
dejan de publicar `sum` por día, `_sum_period` devuelve series incorrectas y
todos los derivados (costos, proyecciones, amortización) se calculan mal. Si
la integración fuente cambia de versión y altera esas clases, hay que
revalidar `_sum_period` antes de actualizar.

## Energy Dashboard

- Entre **nuestros** 28 sensores **no existe ningún `total_increasing`**: los
  contadores de energía (`kwh_*_periodo`, `kwh_factura_meter`) se reinician por
  período/factura y los `costo_*` por día, así que **ninguno sirve tal cual
  como contador de vida útil** del Energy Dashboard.
- Candidato natural: **el sensor existente de la integración fuente**
  (`sensor.epe_consumo_diario_total`, kWh). Si esa integración lo publica como
  `total_increasing`, el Energy Dashboard **ya lo puede usar sin cambios**: HA
  sabe reiniciar `total_increasing` diario. Verificar su `state_class` **en la
  integración fuente** (no está bajo este repositorio) y documentarlo ahí o en
  el README.
- **No crear un sensor duplicado** sólo para el Energy Dashboard: primero
  evaluar si el contador existente (propio o fuente) ya cumple; si se llega a
  crear uno nuevo, debe ir justificado en la fase de estadísticas.
- Recordatorio de la regla de esta fase: **ningún `state_class` se cambia en
  la Fase 5**; este documento es la base para discutir los cambios en la fase
  de estadísticas (que sí los implementaría, incluido `last_reset` para el
  contador bimestral y la restricción `monetary → total`).

## Implementado en 0.1.42

La vía de las **estadísticas externas del recorder** quedó implementada — sin tocar un solo `state_class`:

| `statistic_id` | Unidad | Punto | `sum` |
|---|---|---|---|
| `epe_tarifa:consumo_bimestre` | kWh | una factura (`kwh_meter`) en su fecha de cierre, a mediodía UTC | kWh acumulados del histórico de facturas |
| `epe_tarifa:costo_bimestre` | ARS | una factura (`total_ars`) en su fecha de cierre, a mediodía UTC | ARS acumulados del histórico de facturas |

- **Una serie por factura registrada** (`register_bill`, `import_history_csv` o el histórico ya guardado en los stores). La publicación reimporta el histórico completo en cada arranque: es un upsert por `start`, idempotente, y no inventa puntos diarios.
- **Por qué esta vía no rompe nada**: `async_add_external_statistics` escribe directamente en las tablas de estadísticas del recorder con `source = epe_tarifa`. No es una serie de entidad, así que **no depende del `state_class` de ningún sensor** ni de que los sensores fuente generen estadísticas propias. Los 28 sensores quedan intactos — mismos `state_class`, `unique_id` e `entity_id` — y `_sum_period` sigue leyendo exactamente lo mismo que antes: esta serie es una salida adicional, no un reemplazo del cálculo.
- **Lo que sigue en [#17](https://github.com/pchdomotichome/epe_tarifa/issues/17)**: la vía de entidades — `total_increasing` de consumo de red, `last_reset` para el contador bimestral y la restricción `monetary → total` — no se implementó; el sensor `total_increasing` para el Energy Dashboard sigue sin existir.
- **Código**: `custom_components/epe_tarifa/statistics.py` (guard: sin `recorder` configurado es un no-op). **Hooks**: arranque de la entrada, `register_bill` e `import_history_csv`. **Test con recorder real**: `tests/test_statistics.py` (lee las series con `statistics_during_period` y verifica la metadata con `get_metadata`).

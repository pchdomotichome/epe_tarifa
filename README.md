# EPE Tarifa y Amortización

[![HACS](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-%3E%3D2025.5-blue.svg)](https://www.home-assistant.io/)
[![Release](https://img.shields.io/github/v/release/pchdomotichome/epe_tarifa)](https://github.com/pchdomotichome/epe_tarifa/releases)
[![CI](https://github.com/pchdomotichome/epe_tarifa/actions/workflows/ci.yml/badge.svg)](https://github.com/pchdomotichome/epe_tarifa/actions/workflows/ci.yml)

Integración personalizada para Home Assistant que controla el **costo de la energía eléctrica de EPE (Empresa Provincial de la Energía, Santa Fe, Argentina)** y el **ahorro generado por el sistema solar**, con cálculo de amortización de la inversión en dólares.

> Proyecto personal, no afiliado a EPE. Los valores del cuadro tarifario se actualizan manualmente (o importando el PDF del CUT) y son responsabilidad del usuario.

> **Aviso:** proyecto independiente. No está afiliado a la Empresa Provincial de la Energía de Santa Fe; «EPE» y su logotipo son marcas de su titular y se usan sólo para identificar el servicio que esta integración consulta.

## Características

- **Receta de factura EPE** validada al centavo: cuota de servicio + bloques (150/150/excedente) + impuestos Ley 6604 (1,5%) y Ley 7797 (6%) + Cuota Alumbrado Público (CAP por bandas de kWh) + IVA 21% (sobre Básico+CAP) + Ley 12692.
- **Control diario**: costo de energía consumido, costo ahorrado y costo total hogar, valuados a precio medio (blended) del período, con marginal puro y marginal con impuestos como referencia.
- **Fase trifásica no medida**: el medidor de EPE mide todo; HA solo la parte monofásica. La diferencia (kWh de motores trifásicos) se estima por día y se recalcula al registrar cada factura.
- **Doble carril**: proyección diaria (estimativo) vs. factura real registrada, con sensor de **desvío**.
- **Dólar oficial** automático (dolarapi.com) para convertir el ahorro a USD.
- **Ledger de inversión** (compras en ARS + USD) → **% amortizado** y **meses restantes**.

## Instalación (HACS)

1. HACS → ⋯ → Custom repositories
2. URL: `https://github.com/pchdomotichome/epe_tarifa`
3. Categoría: **Integration** → Add
4. Instalar y reiniciar Home Assistant
5. Agregar la integración: **Ajustes → Dispositivos y servicios → Agregar integración → EPE Tarifa**

## Entidades (29)

28 sensores + 1 number, generados desde `const.SENSORS` y `number.py`. Los `entity_id` son los de una instalación limpia con la interfaz en español (el number depende del idioma de la interfaz; los sensores no — sus nombres vienen de `const.py`). Si en tu instalación existente renombraste entidades, rige lo que hayas configurado.

| # | Nombre visible | Entidad | Unidad | device_class | Qué significa |
|---|---|---|---|---|---|
| 1 | kWh red período anterior | `sensor.epe_tarifa_kwh_red_periodo_anterior` | kWh | energy | Consumo de red del bimestre anterior (factura ya cerrada). |
| 2 | kWh red período actual | `sensor.epe_tarifa_kwh_red_periodo_actual` | kWh | energy | Consumo de red acumulado del bimestre en curso. |
| 3 | kWh hogar período | `sensor.epe_tarifa_kwh_hogar_periodo` | kWh | energy | Consumo total del hogar en el bimestre en curso. |
| 4 | kWh fase trifásica período | `sensor.epe_tarifa_kwh_fase_trifasica_periodo` | kWh | energy | Parte trifásica estimada del bimestre en curso. |
| 5 | kWh trifásica por día (est.) | `sensor.epe_tarifa_kwh_trifasica_por_dia_est` | kWh | — | Estimación diaria de consumo trifásico (editable con el number). |
| 6 | kWh red día (est.) | `sensor.epe_tarifa_kwh_red_dia_est` | kWh | — | Consumo de red estimado del día en curso. |
| 7 | kWh promedio diario período actual | `sensor.epe_tarifa_kwh_promedio_diario_periodo_actual` | kWh | — | Promedio diario de red del bimestre en curso. |
| 8 | kWh máximo diario para banda 1 | `sensor.epe_tarifa_kwh_maximo_diario_para_banda_1` | kWh | — | Máximo diario para cerrar el bimestre sin pasar al bloque 2. |
| 9 | kWh máximo diario para banda 2 | `sensor.epe_tarifa_kwh_maximo_diario_para_banda_2` | kWh | — | Máximo diario para cerrar el bimestre sin pasar al bloque 3. |
| 10 | Costo energía día | `sensor.epe_tarifa_costo_energia_dia` | ARS | monetary | Costo del día de energía EPE, a precio medio del período. |
| 11 | Costo ahorrado día | `sensor.epe_tarifa_costo_ahorrado_dia` | ARS | monetary | Costo ahorrado hoy por el sistema solar. |
| 12 | Costo consumo hogar día | `sensor.epe_tarifa_costo_consumo_hogar_dia` | ARS | monetary | Costo total del hogar hoy (EPE + ahorro). |
| 13 | Precio medio ($/kWh, est.) | `sensor.epe_tarifa_precio_medio_kwh_est` | ARS/kWh | — | Precio medio ponderado del período (ARS/kWh). |
| 14 | Total proyectado período | `sensor.epe_tarifa_total_proyectado_periodo` | ARS | monetary | Total en ARS proyectado para cerrar el bimestre al ritmo actual. |
| 15 | kWh red proyectados período | `sensor.epe_tarifa_kwh_red_proyectados_periodo` | kWh | — | kWh de red proyectados para cerrar el bimestre. |
| 16 | Total última factura | `sensor.epe_tarifa_total_ultima_factura` | ARS | monetary | Total en ARS de la última factura registrada. |
| 17 | Desvío estimado vs real | `sensor.epe_tarifa_desvio_estimado_vs_real` | % | — | Desvío % entre la estimación diaria y la factura real. |
| 18 | Costo marginal kWh (bloque 3) | `sensor.epe_tarifa_costo_marginal_kwh_bloque_3` | ARS/kWh | — | Costo del último kWh del bloque 3, sin impuestos. |
| 19 | Costo marginal kWh con impuestos | `sensor.epe_tarifa_costo_marginal_kwh_con_impuestos` | ARS/kWh | — | Costo del último kWh del bloque 3, con impuestos. |
| 20 | kWh medidor última factura | `sensor.epe_tarifa_kwh_medidor_ultima_factura` | kWh | energy | kWh del medidor según la última factura registrada. |
| 21 | Dólar oficial (venta) | `sensor.epe_tarifa_dolar_oficial_venta` | ARS | — | Dólar oficial venta (dolarapi.com), para el ahorro en USD. |
| 22 | Inversión total | `sensor.epe_tarifa_inversion_total` | USD | monetary | Inversión total del ledger de compras, en USD. |
| 23 | Inversión total (ARS) | `sensor.epe_tarifa_inversion_total_ars` | ARS | monetary | Inversión total del ledger de compras, en ARS. |
| 24 | Ahorro acumulado | `sensor.epe_tarifa_ahorro_acumulado` | USD | monetary | Ahorro acumulado por el sistema solar, en USD. |
| 25 | Amortización recuperada | `sensor.epe_tarifa_amortizacion_recuperada` | % | — | Porcentaje de la inversión ya recuperado con el ahorro. |
| 26 | Meses para amortizar | `sensor.epe_tarifa_meses_para_amortizar` | meses | — | Meses restantes para amortizar la inversión. |
| 27 | Compras registradas | `sensor.epe_tarifa_compras_registradas` | unidades | — | Cantidad de compras registradas en el ledger. |
| 28 | Datos | `sensor.epe_tarifa_datos` | — | — | Diagnóstico: períodos, facturas, ledger y ahorros (atributos). |
| 29 | Trifásica por día | `number.epe_tarifa_trifasica_por_dia` | kWh | — | Estimación diaria trifásica editable (number de configuración). |

El análisis de `state_class` y de las series de estadísticas de largo plazo de estos sensores está en **[docs/estadisticas.md](docs/estadisticas.md)** (propuesta abierta: ningún `state_class` se cambió; las series por bimestre ya se publican por otra vía, ver Energy Dashboard).

## Servicios (11)

| Servicio | Qué hace |
|---|---|
| `epe_tarifa.update_tariff` — Actualizar tarifa | Actualiza el cuadro tarifario vigente (cuota, bloques, impuestos, CAP) y el suministro (`zona`, `subsidio`, `caracteristica`). |
| `epe_tarifa.set_period` — Definir período de facturación | Fija la ventana del bimestre (fechas, días, kWh del medidor y los tramos de CUT). |
| `epe_tarifa.register_bill` — Registrar factura real | Carga la factura emitida por EPE y recalcula trifásica, desvío y ahorro USD. |
| `epe_tarifa.add_purchase` — Registrar compra | Agrega un gasto de inversión al ledger (paneles, inversor, baterías...). |
| `epe_tarifa.add_saved_period` — Registrar período de ahorro | Carga un período histórico de ahorro (kWh y USD) — para seedear desde CSV o facturas previas. |
| `epe_tarifa.remove_purchase` — Eliminar compra | Quita una compra del ledger por índice (0-based). |
| `epe_tarifa.update_dolar_now` — Actualizar dólar ahora | Fuerza un refresco del dólar oficial venta. |
| `epe_tarifa.import_history_csv` — Importar histórico CSV | Importa facturas históricas (CSV ';') y siembra el ahorro acumulado para amortización. |
| `epe_tarifa.import_cut_month` — Importar Cuadro Tarifario | Parsea un PDF del CUT (local) y actualiza la tarifa vigente. |
| `epe_tarifa.import_cut_from_url` — Importar CUT desde la web de la EPE | Descarga el PDF del CUT por su `fileHash`, lo parsea y lo guarda aparte (no toca la tarifa vigente). |
| `epe_tarifa.import_cut_latest` — Importar el último CUT publicado | Busca en la página de la EPE el cuadro residencial más reciente y lo importa si es nuevo (idempotente). |
| `epe_tarifa.simulate_bill` — Simular factura | Calcula el desglose de una factura con los tramos de CUT del período, sin guardar nada. |

### Ejemplos (un YAML por servicio)

`epe_tarifa.update_tariff` — actualiza la tarifa vigente (los campos son opcionales; los que falten quedan como estaban):

```yaml
service: epe_tarifa.update_tariff
data:
  month: "2026-09"
  cuota_servicio: 3560.17
  p1: 231.7594
  p2: 259.4194
  p3: 354.1072
  ley12692: 230.81
  pct_6604: 1.5
  pct_7797: 6.0
  pct_iva: 21.0
  # Suministro: con qué fila del CUT se calcula (ver "Cálculo de la factura").
  zona: templadas calidas
  subsidio: true
  caracteristica: urbano
```

`epe_tarifa.set_period` — define la ventana del bimestre:

```yaml
service: epe_tarifa.set_period
data:
  start: "2026-06-22"
  end: "2026-08-21"
  dias: 60
  kwh_meter: 359
  trifasica_dia: 0
  # Días de cada cuadro tarifario, tal como los declara la factura. Si se pasan
  # tramos y no se pasa `dias`, los días del período son su suma.
  tramos: |-
    2026-06;9
    2026-07;31
    2026-08;20
```

`epe_tarifa.register_bill` — registra la factura real (`start`, `end` y `total_ars` son obligatorios):

```yaml
service: epe_tarifa.register_bill
data:
  start: "2026-06-22"
  end: "2026-08-21"
  kwh_meter: 359
  total_ars: 151494.88
```

`epe_tarifa.add_purchase` — agrega una compra al ledger (`usd` y `ars` son obligatorios):

```yaml
service: epe_tarifa.add_purchase
data:
  fecha: "2024-10-21"
  producto: "Inversor Growatt 6kW"
  usd: 952.02
  ars: 1154248.09
```

`epe_tarifa.add_saved_period` — siembra un período de ahorro (`ahorro_kwh` y `ahorro_usd` son obligatorios):

```yaml
service: epe_tarifa.add_saved_period
data:
  start: "2024-10-25"
  end: "2024-12-20"
  ahorro_kwh: 1200
  ahorro_usd: 90
  nota: "Bimestre 1/25"
```

`epe_tarifa.remove_purchase` — elimina la compra por índice (0-based):

```yaml
service: epe_tarifa.remove_purchase
data:
  index: 0
```

`epe_tarifa.update_dolar_now` — refresca el dólar oficial ahora (sin campos):

```yaml
service: epe_tarifa.update_dolar_now
```

`epe_tarifa.import_history_csv` — importa facturas históricas (ruta relativa a `/config`):

```yaml
service: epe_tarifa.import_history_csv
data:
  path: "www/epe/epe_historico.csv"
```

`epe_tarifa.import_cut_month` — parsea un PDF del CUT (`path` es obligatorio):

```yaml
service: epe_tarifa.import_cut_month
data:
  path: "/config/www/epe/CUT_2026_09.pdf"
  month: "2026-09"
```

`epe_tarifa.import_cut_from_url` — descarga y parsea el CUT publicado por la EPE (`file_hash` es obligatorio; `api_key` y `month` son opcionales). Devuelve un resumen (mes, filas, códigos, bandas de CAP, impuestos) y **no modifica la tarifa vigente**:

```yaml
service: epe_tarifa.import_cut_from_url
data:
  file_hash: "0e1f2a3b-4c5d-6e7f-8a9b-0c1d2e3f4a5b"
```

`epe_tarifa.import_cut_latest` — hace lo mismo pero **buscando solo** el `fileHash`: lee la página de la EPE, se queda con el `CUT_Residencial_*` más reciente y lo importa si es nuevo. No lleva parámetros obligatorios (`check: true` sólo consulta, `force: true` reimporta, `api_key` sobrescribe la clave pública). Devuelve `imported`, `month`, `file_name`, `file_hash`, `available` y, cuando importó, el resumen del cuadro:

```yaml
service: epe_tarifa.import_cut_latest
```

`epe_tarifa.simulate_bill` — devuelve el desglose de una factura sin guardar nada (`kwh` es obligatorio; respuesta con `basico`, `cap`, `leyes`, `iva`, `ley12692`, `total`, `blended`, `bloque`, `cuota`, `energia`, `dias` y `bloques`):

```yaml
service: epe_tarifa.simulate_bill
data:
  kwh: 420
```

## Sensores fuente configurables

La integración lee dos sensores de energía: **consumo EPE (red)** y **consumo del hogar**.
Por defecto son `sensor.epe_consumo_diario_total` y `sensor.home_consumo_diario_total`.
Para cambiarlos: **Ajustes → Dispositivos y entidades → EPE Tarifa → Configurar**, elegí
los sensores en el selector (solo sensores con `device_class: energy`) y guardá; la entrada
se recarga sola y todos los cálculos pasan a usar los nuevos sensores.

## Energy Dashboard

Resumen honesto de lo que dice [docs/estadisticas.md](docs/estadisticas.md):

- **Esta integración hoy no expone un contador `total_increasing` propio.** Sus sensores de energía usan `state_class: total` y se reinician con cada período/factura, y los `costo_*_dia` se reinician cada día: sus series de largo plazo no sirven como contador acumulado del Energy Dashboard.
- **Si querés sumar el consumo de red en el Energy Dashboard**, el camino es usar un contador `total_increasing` en kWh: el candidato natural es el sensor fuente `sensor.epe_consumo_diario_total`, **si su integración de origen lo publica como `total_increasing`** (verificá su `state_class` ahí; Home Assistant sabe reiniciar contadores `total_increasing` diarios). No hace falta — ni conviene — crear un sensor duplicado en esta integración.
- **Los `state_class` de esta integración están abiertos a decisión**: la propuesta completa (qué sensor cambiaría, con qué opción y por qué los `costo_*_dia`/proyecciones no son acumulativos) vive en [docs/estadisticas.md](docs/estadisticas.md) y se discute en el issue [#17](https://github.com/pchdomotichome/epe_tarifa/issues/17). No se cambió ningún `state_class` todavía.

### Series que publica esta integración (≥ 0.1.42)

Además de los sensores, la integración publica dos **estadísticas externas** en el recorder —un punto por factura registrada (`register_bill`, `import_history_csv` o el histórico ya guardado), en la fecha de cierre del bimestre a mediodía UTC. Se reimportan completas en cada arranque (upsert idempotente por `start`), sin puntos diarios inventados:

| `statistic_id` | Unidad | Serie |
|---|---|---|
| `epe_tarifa:consumo_bimestre` | kWh | `sum` de los kWh del medidor de cada bimestre facturado |
| `epe_tarifa:costo_bimestre` | ARS | `sum` del total de cada factura |

**Dónde verlas:**

- *Ajustes → Sistema → Estadísticas*: buscá `epe_tarifa` y aparecen las dos series con su unidad y su fuente (`epe_tarifa`).
- **Gráfico de estadísticas** (`statistics-graph`): en el editor de la tarjeta, el selector de estadísticas incluye las series externas; agregá `epe_tarifa:consumo_bimestre` (la tarjeta acepta directamente el `statistic_id`).
- **Energy Dashboard → Dispositivos individuales**: `epe_tarifa:consumo_bimestre` es una serie `sum` de fuente externa y puede agregarse como consumo de un dispositivo individual.

**Qué NO hace todavía** (sigue en el issue [#17](https://github.com/pchdomotichome/epe_tarifa/issues/17)): no crea ningún sensor `total_increasing` de consumo de red y no cambia `state_class`, `unique_id` ni `entity_id` de ninguna entidad existente — las series publicadas conviven con los sensores actuales sin tocarlos.

## Cuadro Tarifario Único (CUT)

Desde 0.1.44 la integración sabe **leer el PDF del CUT** que publica la EPE y
guardarlo estructurado (filas por código, bloques, zonas, bandas de CAP e
impuestos) en su propio store `.storage/epe_tarifa.cut`:

```yaml
service: epe_tarifa.import_cut_latest   # busca el más reciente y lo importa
```

Desde 0.1.47 no hace falta buscar el `fileHash` a mano: `import_cut_latest` lee
la página, elige el `CUT_Residencial_*` más nuevo (ignora los no residenciales)
y lo descarga. Es **idempotente** — si ese mes ya está guardado responde
`imported: false` sin bajar el PDF —, así que se puede disparar con una
automatización mensual. Para un cuadro puntual sigue estando
`import_cut_from_url` con su `file_hash`.

Después de importar, `sensor.epe_tarifa_datos` muestra `cut_month`, `cut_rows`,
`cut_codigos`, `cut_cap_bands`, `cut_imported` y `cut_file_hash`. El atributo
**`cut_available_month`** (el mes más nuevo publicado, con
`cut_available_checked`) permite ver si hay un CUT nuevo **sin importarlo**:
basta con `import_cut_latest` con `check: true`.

Cada fila se guarda **con su sección** (zona, con/sin subsidio, grupo y
característica) porque **el código cambia todos los meses**: la residencial
urbana con subsidio de la zona templada cálida es `1AG` en octubre de 2026 y
`1AD` en noviembre. Para encontrarla sin depender del código está
`cut.select_row(parsed, zona="templadas calidas", subsidio=True, caracteristica="urbano")`.

El store conserva los **últimos cuatro cuadros** (`months`), que es lo que
necesita un bimestre que cruza hasta tres. El detalle del parser y del formato
devuelto está en **[docs/cut.md](docs/cut.md)**.

## Cálculo de la factura

Desde 0.1.45 la factura se calcula con **las filas del CUT**, no con una tabla
fija. El período se describe como una lista de **tramos** (el cuadro de cada mes
con los días que declara la factura) y el modelo aplica cuota prorrateada,
bloques del CUT prorrateados por días, cada escalón al precio de la fila elegida
(el subsidio ya viene en esa fila) y CAP del último cuadro e IVA sobre básico + CAP:

```yaml
# 1. qué fila del CUT es el suministro (una vez)
service: epe_tarifa.update_tariff
data:
  zona: templadas calidas
  subsidio: true
  caracteristica: urbano
---
# 2. los días de cada cuadro, como los declara la factura
service: epe_tarifa.set_period
data:
  tramos: |-
    2026-08;11
    2026-09;30
    2026-10;19
---
# 3. el desglose
service: epe_tarifa.simulate_bill
data:
  kwh: 239
```

Con los CUT de agosto, septiembre y octubre de 2026 importados, eso devuelve la
factura 6/26 **al centavo**: básico 43.573,47 · CAP 2.715,50 · IVA 9.720,68 ·
**total 59.739,28**. Las reglas, el oráculo completo y la API del módulo están
en **[docs/calculo.md](docs/calculo.md)**.

Sin CUT importado (o si la zona configurada no aparece en el cuadro) el cálculo
usa la tarifa plana `p1`/`p2`/`p3` de `update_tariff`, como antes.
`sensor.epe_tarifa_datos` expone en `cut_tramos` qué fila y qué fuente se usó en
cada tramo, y en `detalle_proyectado` el desglose de la proyección.

## Cómo está organizado el código

Desde 0.1.49 el componente está partido por responsabilidad (antes casi todo
vivía en `__init__.py`):

| Archivo | Qué tiene |
|---|---|
| `__init__.py` | El *entry point* de HA: `async_setup_entry` / `async_unload_entry`. |
| `coordinator.py` | `EpeCoordinator`: stores, consumo del período, dólar, tramos de CUT y el cálculo. |
| `services.py` | Los servicios que no son del CUT y el alta/baja en el bus, con sus esquemas. |
| `cut_actions.py` | Descubrir, descargar, parsear y guardar el Cuadro Tarifario. |
| `storage.py` | `EpeStore`, un documento JSON del `.storage`. |
| `billing.py` · `cut.py` | El modelo de factura y el parser del CUT: **módulos puros**, sin Home Assistant. |

El mapa completo (qué función está dónde y cómo se componen los mixins) está en
**[docs/arquitectura.md](docs/arquitectura.md)**.

## Requisitos

- **Home Assistant ≥ 2025.5** (ver `hacs.json`).
- **`recorder`** activo: el consumo bimestral se calcula desde las estadísticas de largo plazo de los dos sensores fuente, con respaldo en el historial de estados (ver Troubleshooting).
- Los dos sensores fuente de consumo (por defecto `sensor.epe_consumo_diario_total` y `sensor.home_consumo_diario_total`; configurables, ver arriba).
- `pdfminer.six` (solo para `import_cut_month`; se instala automáticamente).

## Troubleshooting

### Los sensores de EPE Tarifa quedan en 0

La integración no adivina entidades: lee dos entity_id fijos (constantes `SENSOR_EPE` / `SENSOR_HOME` en `const.py`):

| Constante | Entity ID requerido |
|---|---|
| `SENSOR_EPE` | `sensor.epe_consumo_diario_total` (consumo de la red/EPE) |
| `SENSOR_HOME` | `sensor.home_consumo_diario_total` (consumo del hogar) |

Si tus entidades se llaman distinto (por ejemplo tras reinstalar el inversor o recrear las entidades), renombrálas en **Ajustes → Dispositivos y entidades** para que coincidan exactamente con la tabla. Mientras no coincidan, los sensores de EPE Tarifa quedan en 0 y todos los cálculos diarios se anulan.

También podés apuntar a otros sensores sin renombrar nada: **Ajustes → Dispositivos y entidades → EPE Tarifa → Configurar** (ver «Sensores fuente configurables»).

### Estadísticas de largo plazo y `purge_keep_days`

El consumo del bimestre se calcula en dos pasos, en este orden:

1. **Estadísticas de largo plazo** (serie `sum`) de los dos sensores de la tabla: retención **permanente** en el recorder, no las borra el purgado. Es la fuente correcta y la que usa la integración siempre que exista.
2. **Historial de estados** como respaldo: solo cubre los últimos `purge_keep_days` días (por defecto **10** en `recorder:`).

Si los dos sensores de consumo **no generan estadísticas de largo plazo** (no aparecen en *Ajustes → Sistema → Diagnóstico → Estadísticas*), un bimestre de 60/61 días supera con creces la retención de 10 días: el historial no llega a cubrir la ventana completa, el consumo queda **subestimado** y la proyección sale artificialmente baja. Soluciones, por orden de preferencia:

- Hacer que los dos sensores generen estadísticas de largo plazo (que tengan `state_class` de energía, p. ej. `total_increasing`), o
- Subir la retención del recorder para cubrir la ventana de facturación completa:

```yaml
recorder:
  purge_keep_days: 65   # bimestre (60/61 días) + margen
```

`purge_keep_days` solo afecta al historial de estados; las estadísticas de largo plazo no se purgan nunca. Verificá en las estadísticas que las series de `sensor.epe_consumo_diario_total` y `sensor.home_consumo_diario_total` tengan datos cubriendo el período completo del bimestre.

## Estado del proyecto

- **Abierto**: [#17 — `state_class` para estimaciones](https://github.com/pchdomotichome/epe_tarifa/issues/17). La propuesta de tratamiento de las28 series está escrita en [docs/estadisticas.md](docs/estadisticas.md) y **ningún `state_class` se cambió**; en 0.1.42 se implementó la vía independiente de estadísticas externas por bimestre (ver Energy Dashboard).
- **En curso**: modelo real de tarifa (fila del CUT + subsidio por bloque). 0.1.44 cierra la etapa de **lectura** del CUT ([docs/cut.md](docs/cut.md)); el cálculo con esas filas queda para la etapa siguiente.
- **Pendiente**: refactor de `custom_components/epe_tarifa/__init__.py` (1200+ líneas); hasta ahora sólo se le aplicó lint.
- **Pendiente de ejercicio en runtime**: `diagnostics.py` (descarga de diagnóstico) se agregó en v0.1.39 pero todavía no se probó contra una instalación en vivo.
- Instalación de ejemplo de tarjetas: [examples/estado-periodo.yaml](examples/estado-periodo.yaml).

## Licencia

MIT

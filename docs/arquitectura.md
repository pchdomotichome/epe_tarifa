# Arquitectura del componente

Mapa de `custom_components/epe_tarifa/`: qué hace cada módulo y dónde buscar
una función. Hasta 0.1.48 casi todo vivía en `__init__.py` (1618 líneas); la
Fase 10 lo partió **moviendo código, sin cambiar comportamiento** — ni un
cuerpo de función se tocó (ver "Cómo se verificó" al final).

## De un vistazo

```text
__init__.py      89   entry point de HA: setup / unload / migrate
coordinator.py  700   EpeCoordinator: estado, cálculo y refresco
services.py     662   mixin EpeServices (svc_*) + alta y baja de servicios
cut_actions.py  277   mixin EpeCutActions: descubrir/bajar/guardar el CUT
storage.py       31   EpeStore: un documento JSON del .storage
billing.py      504   modelo de factura        -- módulo puro, sin HA
cut.py         1022   parser del PDF y del listado -- módulo puro, sin HA
statistics.py    91   series por bimestre para el Energy Dashboard
sensor.py / number.py / binary_sensor.py / diagnostics.py / config_flow.py
```

## Quién depende de quién

```text
__init__.py ──> coordinator.py ──> cut_actions.py ──> cut.py
                     │       └───> services.py ────> billing.py
                     ├──────────> storage.py
                     └──────────> statistics.py
```

Las flechas van en un solo sentido: **ningún módulo importa `__init__.py`**, y
los mixins no importan `coordinator.py` salvo bajo `TYPE_CHECKING` (sólo para
anotar). `billing.py` y `cut.py` no importan Home Assistant, así que se pueden
probar sin el fixture `hass`.

## `EpeCoordinator` se compone con mixins

```python
class EpeCoordinator(EpeCutActions, EpeServices, DataUpdateCoordinator[dict[str, Any]]):
```

Los dos mixins no heredan de nada y no tienen estado propio: sus métodos usan
los atributos que crea `EpeCoordinator.__init__` (`self.hass`, los stores
`tariff`/`period`/`bills`/`ledger`/`savings`/`dolar`/`cut`, `_set_repair()`,
`async_recompute()`, `tramos()`). Van **antes** de `DataUpdateCoordinator` en
la lista de bases para que el MRO resuelva primero los métodos de la
integración:

```text
EpeCoordinator -> EpeCutActions -> EpeServices -> DataUpdateCoordinator -> ...
```

Para el resto del mundo nada cambió: `from custom_components.epe_tarifa import
EpeCoordinator, EpeStore, fancy_total, simulate_bill` sigue funcionando, y
`hass.data[DOMAIN]` sigue siendo el mismo objeto con los mismos métodos.

## Qué hay en cada módulo

### `__init__.py` — entry point (89 líneas)

`async_setup_entry` (crea el coordinator, carga los stores, levanta las
plataformas, engancha el reload por opciones y llama al registro de
servicios), `async_unload_entry` y `async_migrate_entry`. Además reexporta
`EpeCoordinator`, `EpeStore`, `fancy_total` y `simulate_bill`.

### `coordinator.py` — el único objeto con estado

| Bloque | Funciones |
| --- | --- |
| Ciclo de vida | `__init__`, `async_load`, `async_start`, `async_stop`, `_on_interval`, `_on_state_change`, `_notify`, `_set_repair` |
| Dólar | `async_refresh_dolar` |
| Consumo del período | `_sum_period`, `_sum_period_stats`, `_sum_period_hist` |
| Tramos de CUT | `zona`, `subsidio`, `caracteristica`, `_cut_doc`, `_cut_tramo`, `tramos`, `_parse_tramos`, `_window` |
| Cálculo | `async_recompute`, `_compute`, `_state_float`, `publish_bill_statistics` |

### `services.py` — los servicios que no son del CUT

`EpeServices`: `svc_update_tariff`, `svc_set_period`, `svc_simulate_bill`,
`svc_register_bill`, `svc_add_purchase`, `svc_add_saved_period`,
`svc_remove_purchase`, `svc_update_dolar`, `svc_import_history_csv` y los
helpers estáticos `_parse_cap_bands_csv`, `_bill_dias`, `_parse_history_csv`.

A nivel de módulo, `async_register_services(hass, coordinator)` (con el
`_register()` que envuelve cada handler y los 12 esquemas `voluptuous`) y
`async_unregister_services(hass)`. Los nombres y esquemas son los mismos de
`services.yaml`; si agregás un servicio, tocás **estos tres lugares**:
`services.yaml`, las traducciones y este módulo.

### `cut_actions.py` — el camino del CUT

`EpeCutActions`: `svc_import_cut_month` (PDF local) con `_parse_cut_pdf`,
`svc_import_cut_from_url` (por `fileHash`), `svc_import_cut_latest`
(descubrimiento) y los helpers `_discover_cut`, `_download_cut_page`,
`_download_cut`, `_import_cut`, `_save_cut`, `_archive_cut`,
`_cut_ya_importado`. El parseo propiamente dicho está en `cut.py`
(ver [docs/cut.md](cut.md)).

### `storage.py` — persistencia

`EpeStore(hass, "epe_tarifa.<doc>", default)`: envuelve un `Store` de HA,
mantiene la copia en memoria en `_data` y la guarda con `async_save()`.

## Cómo se verificó que es sólo un movimiento

`tools/ast_equivalencia.py` compara el **AST de cada función** entre dos
árboles: indexa las funciones de los dos lados por nombre (normalizando los
nombres de clase que cambian al pasar a mixins) y falla si un cuerpo o una
firma difieren.

```bash
python tools/ast_equivalencia.py <commit-anterior>
```

En la Fase 10 el resultado fue: **61 funciones con AST idéntico**, 21 de ellas
en otro archivo, y sólo dos cuerpos distintos —`async_setup_entry` y
`async_unload_entry`—, porque el bloque de registro y el de baja de servicios
se movieron a `services.py`. Para esos dos la herramienta compara las
sentencias movidas una por una contra las que estaban antes.

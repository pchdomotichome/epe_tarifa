# EPE Tarifa y Amortización

Integración personalizada para Home Assistant que controla el **costo de la energía eléctrica de EPE (Empresa Provincial de la Energía, Santa Fe, Argentina)** y el **ahorro generado por el sistema solar**, con cálculo de amortización de la inversión en dólares.

> Proyecto personal, no afiliado a EPE. Los valores del cuadro tarifario se actualizan manualmente (o importando el PDF del CUT) y son responsabilidad del usuario.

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

## Servicios

| Servicio | Qué hace |
|---|---|
| `epe_tarifa.update_tariff` | Actualiza el cuadro tarifario vigente (cuota, P1/P2/P3, CAP bandas, impuestos %, ley 12692). |
| `epe_tarifa.set_period` | Define el período de facturación (inicio/fin, días, kWh del medidor). |
| `epe_tarifa.register_bill` | Registra la factura real emitida: recalcula trifásica, desvío y ahorro en USD. |
| `epe_tarifa.add_purchase` | Agrega una compra al ledger de inversión (fecha, producto, ARS, USD). |
| `epe_tarifa.update_dolar_now` | Refresca el dólar oficial. |
| `epe_tarifa.import_cut_month` | Parsea un PDF del Cuadro Tarifario local (`/config/www/epe/*.pdf`). Best-effort. |
| `epe_tarifa.simulate_bill` | Simula una factura con la tarifa vigente (solo `kwh`) y devuelve el desglose (`basico`, `cap`, `leyes`, `iva`, `ley12692`, `total`, `blended`, `bloque`). No guarda nada. |

## Sensores principales

- `sensor.epe_costo_epe_dia`, `sensor.epe_costo_ahorro_dia`, `sensor.epe_costo_consumo_dia`
- `sensor.epe_blended` (precio medio ARS/kWh), `sensor.epe_marginal_puro`, `sensor.epe_marginal_fiscal`
- `sensor.epe_total_proyectado_periodo`, `sensor.epe_total_factura_periodo`, `sensor.epe_desvio_pct`
- `sensor.epe_kwh_red_periodo`, `sensor.epe_kwh_trifasica_periodo`, `sensor.epe_kwh_trifasica_dia`
- `sensor.epe_dolar_oficial`, `sensor.epe_inversion_total_usd`, `sensor.epe_ahorro_acumulado_usd`, `sensor.epe_amortizacion_pct`, `sensor.epe_meses_restantes`

## Sensores fuente configurables

La integración lee dos sensores de energía: **consumo EPE (red)** y **consumo del hogar**.
Por defecto son `sensor.epe_consumo_diario_total` y `sensor.home_consumo_diario_total`.
Para cambiarlos: **Ajustes → Dispositivos y entidades → EPE Tarifa → Configurar**, elegí
los sensores en el selector (solo sensores con `device_class: energy`) y guardá; la entrada
se recarga sola y todos los cálculos pasan a usar los nuevos sensores.

Para estimar una factura sin registrar nada, usá el servicio `epe_tarifa.simulate_bill`
con los kWh del bimestre (ver tabla de Servicios).

## Dependencias

- `pdfminer.six` (solo necesaria para `import_cut_month`; se instala automáticamente).
- Requiere `recorder` y los sensores de contadores diarios de EPE/Home (`sensor.epe_consumo_diario_total`, `sensor.home_consumo_diario_total`) — ver esquema típico con inversor híbrido Sim6000ES.

## Troubleshooting

### Los sensores de EPE Tarifa quedan en 0

La integración no adivina entidades: lee dos entity_id fijos (constantes `SENSOR_EPE` / `SENSOR_HOME` en `const.py`):

| Constante | Entity ID requerido |
|---|---|
| `SENSOR_EPE` | `sensor.epe_consumo_diario_total` (consumo de la red/EPE) |
| `SENSOR_HOME` | `sensor.home_consumo_diario_total` (consumo del hogar) |

Si tus entidades se llaman distinto (por ejemplo tras reinstalar el inversor o recrear las entidades), renombrálas en **Ajustes → Dispositivos y entidades** para que coincidan exactamente con la tabla. Mientras no coincidan, los sensores de EPE Tarifa quedan en 0 y todos los cálculos diarios se anulan.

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

## Licencia

MIT
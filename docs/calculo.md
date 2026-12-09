# Cómo se calcula la factura (Fase 8b)

El cálculo vive en **`custom_components/epe_tarifa/billing.py`**: un módulo puro
(sin Home Assistant) que recibe las **filas del Cuadro Tarifario Único** y
devuelve el desglose completo. El parser que produce esas filas está en
[docs/cut.md](cut.md).

## Tramos: la unidad del cálculo

Un bimestre casi nunca cae bajo un único cuadro tarifario. La factura lo dice
en la cara posterior ("Cuadro Tarifario Anterior / Intermedio / Actual") con
los **días que corresponden a cada uno**. Esos días son el dato de entrada: no
se deducen del calendario, se declaran.

```yaml
service: epe_tarifa.set_period
data:
  tramos: |-
    2026-08;11
    2026-09;30
    2026-10;19
```

(También acepta una lista de `{month, dias}`.) El coordinator arma cada tramo
buscando en el store `.storage/epe_tarifa.cut` el cuadro de ese mes y, dentro
de él, la fila del suministro:

```python
select_row(cut_del_mes, zona="templadas calidas", subsidio=True, caracteristica="urbano")
```

Nunca por código: `1AG` existe en octubre de 2026 y desaparece en noviembre
(pasa a ser `1AD`). La zona, el subsidio y la característica del suministro se
configuran con `update_tariff` (`zona`, `subsidio`, `caracteristica`) y quedan
en el store de la tarifa.

Si falta el cuadro de un mes, o la fila no existe para esa zona, el tramo cae a
la **tarifa plana** configurada (`p1`/`p2`/`p3`): el cálculo nunca se queda sin
tabla. `sensor.epe_tarifa_datos` muestra en `cut_tramos` qué se usó en cada
tramo (`fuente: cut` o `fuente: tarifa`).

## Las seis reglas

1. **Cuota de servicio**: la de cada CUT prorrateada por sus días,
   `cuota × dias / 30`.
2. **kWh por tramo**: el consumo se reparte por días, por acumulado y truncado
   a entero; el último tramo se queda con el resto. 239 kWh en 11/30/19 días →
   **43 / 120 / 76**.
3. **Bloques del período**: los topes del CUT son **mensuales** (75/150/300 kWh)
   y se prorratean por los días de cada tramo, así que un bimestre completo da
   **150/300/600**. Los bloques se llenan **en orden cronológico**: cada kWh
   paga el precio del cuadro vigente el día en que se consumió, en el bloque
   donde cae. Por eso el precio que imprime la factura para un bloque es un
   **promedio** de los tres cuadros.
4. **Subsidio**: no recorta bloques. La fila CON SUBSIDIO del CUT ya trae sus
   propios precios por escalón y su propia sub-tabla según el consumo mensual
   (`hasta 350 kWh/mes` y `mayor a 350`, con precios distintos). Pasar el primer
   bloque **no** salta al precio del excedente: se paga el escalón que
   corresponde. El "bloque base" del Decreto 943/2025 está expresado en los
   cortes del propio cuadro (75/150/300 kWh/mes), así que no se modela aparte.
5. **CAP e impuestos** salen del **último** CUT del período. El CAP es la banda
   del consumo *del período* multiplicada por los meses (`dias / 30`).
6. `total = básico + ley 6604 + ley 7797 + CAP + IVA + ley 12692`, con el
   **IVA sobre `básico + CAP`** (las leyes 6604/7797 no entran en la base).

## Oráculo: factura 6/26

Período **21/08/2026 → 20/10/2026**, 239 kWh, zona templada cálida, residencial
urbano con subsidio. Tramos declarados por la factura: 11 días de agosto, 30 de
septiembre y 19 de octubre. El modelo reproduce **cada renglón al centavo**
(`tests/test_billing.py`; el criterio de aceptación era ≤ 0,2 %):

| Renglón | Factura | Modelo |
|---|---:|---:|
| Cuota de servicio (3.829,89 × 2) | 7.659,78 | 7.659,78 |
| Energía bloque 1 — 150 kWh @ 141,7681 | 21.265,22 | 21.265,22 |
| Energía bloque 2 — 89 kWh @ 164,5896 | 14.648,47 | 14.648,47 |
| **Básico** | **43.573,47** | **43.573,47** |
| Ley 6604 (1,5 %) | 653,60 | 653,60 |
| Ley 7797 (6 %) | 2.614,41 | 2.614,41 |
| CAP (1.357,74789 × 2) | 2.715,50 | 2.715,50 |
| IVA (21 % s/ básico + CAP) | 9.720,68 | 9.720,68 |
| Ley 12692 (230,81 × 2) | 461,62 | 461,62 |
| **TOTAL** | **59.739,28** | **59.739,28** |

Cómo se arma el bloque 1 (150 kWh, tope del período): 43 kWh de agosto @
148,39307 + 107 kWh de septiembre @ 139,10579 → promedio **141,7681**. El resto
(13 kWh de septiembre @ 161,28763 + 76 de octubre @ 165,15433) cae en el bloque
2 → promedio **164,5896**. El tercer escalón del período arranca en 600 kWh, así
que un consumo de 239 se queda en los dos primeros y nunca toca el precio del
excedente.

## API del módulo

```python
from custom_components.epe_tarifa import billing

tramos = [billing.tramo_from_cut(cut_de_agosto, fila_de_agosto, dias=11, month="2026-08"), ...]

billing.fancy_total(239, tramos)      # desglose completo + detalle por bloque
billing.simulate_bill(239, tramos)    # respuesta del servicio simulate_bill
billing.period_blocks(tramos, 119.5)  # escalones del período: 150 / 300 / 355 / ∞
billing.split_kwh(239, tramos)        # [43, 120, 76]
billing.marginal_price(239, tramos)   # precio del próximo kWh
billing.tramos_from_tariff(tariff, 2) # tramo único con la tarifa plana (sin CUT)
```

`fancy_total()` devuelve `kwh`, `dias`, `cuota`, `energia`, `basico`, `ley6604`,
`ley7797`, `leyes`, `cap`, `iva`, `ley12692`, `total` y `bloques`
(`{bloque, kwh, precio, importe}` por renglón de energía).

## Lo que el modelo todavía no hace

- No lee el `tarifa_codigo` de la factura (`1AG0 CS`) para elegir la fila: usa
  zona + subsidio + característica. `cut.parse_tarifa_codigo()` ya lo
  interpreta, falta conectarlo a la configuración del suministro.
- No descarga el CUT solo: la importación sigue siendo manual
  (`import_cut_from_url`), y el store conserva los últimos cuatro meses.
- No aplica la tarifa social (Decreto provincial 449/2011) ni el IVA del 27 %
  (responsable inscripto); el `pct_iva_27` se parsea pero no se usa.
- Los días de cada tramo no se deducen de las fechas del período: hay que
  declararlos como los declara la factura.

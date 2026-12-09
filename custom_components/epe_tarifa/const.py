"""Constantes del componente EPE Tarifa."""

from __future__ import annotations

DOMAIN = "epe_tarifa"
VERSION_STORAGE = 1

SENSOR_EPE = "sensor.epe_consumo_diario_total"
SENSOR_HOME = "sensor.home_consumo_diario_total"

# Config entry option keys (OptionsFlow). The defaults above are used when the
# option is absent, so existing installs keep working without migration.
CONF_SENSOR_EPE = "sensor_epe"
CONF_SENSOR_HOME = "sensor_home"

DOLAR_URL = "https://dolarapi.com/v1/dolares/oficial"
DOLAR_STORE = "epe_tarifa.dolar"

# Cuadro Tarifario Único (CUT). La página publica cada PDF con su `fileHash`
# embebido en el HTML y la descarga pide la x-api-key pública del sitio.
CUT_PAGE_URL = "https://epe.santafe.gov.ar/institucional/usuarios"
CUT_DOWNLOAD_URL = "https://epe.santafe.gov.ar/institucional-api/download/{file_hash}"
CUT_API_KEY = "d745e6f4-6dd6-41b8-9a21-859e9bd1284b"
CUT_STORE = "epe_tarifa.cut"

# Cuántos meses de CUT se conservan en el store: un bimestre cruza como mucho
# tres cuadros tarifarios (anterior / intermedio / actual).
CUT_KEEP_MONTHS = 4

# El CUT importado vive aparte de la tarifa vigente. `months` es el archivo por
# mes que usa el cálculo (Fase 8b) cuando el período cruza varios cuadros, y
# `available*` es lo último que se vio publicado en la página (Fase 9).
DEFAULT_CUT = {
    "month": None,
    "vigencia": None,
    "rows": {},
    "cap_bands": [],
    "taxes": {},
    "errors": [],
    "file_hash": None,
    "source": None,
    "imported": None,
    "months": {},
    "available": [],
    "available_month": None,
    "available_checked": None,
}

# Claves del store del CUT que describen lo publicado, no lo importado: hay que
# conservarlas cuando se guarda un cuadro nuevo.
CUT_DISCOVERY_KEYS = ("available", "available_month", "available_checked")

BLOCKS = 150  # tope del primer bloque en un bimestre completo (75 kWh/mes)

# Suministro: qué fila del CUT corresponde. Los códigos cambian de mes (`1AG` en
# octubre, `1AD` en noviembre), así que la fila se resuelve por estos campos.
DEFAULT_ZONA = "templadas calidas"
DEFAULT_SUBSIDIO = True
DEFAULT_CARACTERISTICA = "urbano"

DEFAULT_TARIFF = {
    "month": "2026-08",
    "zona": DEFAULT_ZONA,
    "subsidio": DEFAULT_SUBSIDIO,
    "caracteristica": DEFAULT_CARACTERISTICA,
    "cuota_servicio": 3560.17,
    "p1": 231.7594,
    "p2": 259.4194,
    "p3": 354.1072,
    "pct_6604": 1.5,
    "pct_7797": 6.0,
    "pct_iva": 21.0,
    "ley12692": 230.81,
    "cap_bands": [
        {"desde": 0, "hasta": 120, "valor": 540.39},
        {"desde": 121, "hasta": 240, "valor": 1339.59},
        {"desde": 241, "hasta": 300, "valor": 5473.08},
        {"desde": 301, "hasta": 450, "valor": 8944.22},
        {"desde": 451, "hasta": 999999, "valor": 8944.22},
    ],
}

DEFAULT_PERIOD = {
    "start": "2026-06-22",
    "end": "2026-08-21",
    "dias": 60,
    "kwh_meter": 359,
    "trifasica_dia": 0.0,
    # Tramos de CUT del período: los días que declara la factura ("Cuadro
    # Tarifario Anterior / Intermedio / Actual"). Vacío → se usa el CUT vigente.
    "tramos": [],
}

DEFAULT_DOLAR = {
    "compra": None,
    "venta": None,
    "updated": None,
}

SENSORS = [
    # (key, name, unit, icon, device_class, state_class, precision)
    ("kwh_red_periodo_anterior", "kWh red período anterior", "kWh", "mdi:transmission-tower", "energy", "total", 2),
    ("kwh_red_periodo_actual", "kWh red período actual", "kWh", "mdi:transmission-tower", "energy", "total", 2),
    ("kwh_home_periodo", "kWh hogar período", "kWh", "mdi:home", "energy", "total", 2),
    ("kwh_trifasica_periodo", "kWh fase trifásica período", "kWh", "mdi:engine", "energy", "total", 2),
    ("kwh_trifasica_dia", "kWh trifásica por día (est.)", "kWh", "mdi:engine", None, "measurement", 3),  # P4
    ("kwh_red_dia_estimado", "kWh red día (est.)", "kWh", "mdi:transmission-tower", None, "measurement", 2),  # P4
    (
        "kwh_promedio_dia_actual",
        "kWh promedio diario período actual",
        "kWh",
        "mdi:chart-line",
        None,
        "measurement",
        2,
    ),
    ("kwh_max_dia_banda1", "kWh máximo diario para banda 1", "kWh", "mdi:speedometer", None, "measurement", 2),
    ("kwh_max_dia_banda2", "kWh máximo diario para banda 2", "kWh", "mdi:speedometer", None, "measurement", 2),
    ("costo_epe_dia", "Costo energía día", "ARS", "mdi:cash", "monetary", "total", 0),
    ("costo_ahorro_dia", "Costo ahorrado día", "ARS", "mdi:hand-coin", "monetary", "total", 0),
    ("costo_consumo_dia", "Costo consumo hogar día", "ARS", "mdi:home-lightning-bolt", "monetary", "total", 0),
    ("blended", "Precio medio ($/kWh, est.)", "ARS/kWh", "mdi:cash-multiple", None, "measurement", 2),
    ("total_proyectado_periodo", "Total proyectado período", "ARS", "mdi:calculator", "monetary", "total", 0),
    (
        "kwh_red_proyectado",
        "kWh red proyectados período",
        "kWh",
        "mdi:transmission-tower",
        None,
        "measurement",
        2,
    ),  # P4
    ("total_factura_periodo", "Total última factura", "ARS", "mdi:file-document", "monetary", "total", 0),
    ("desvio_pct", "Desvío estimado vs real", "%", "mdi:compare", None, "measurement", 2),
    ("marginal_puro", "Costo marginal kWh (bloque 3)", "ARS/kWh", "mdi:arrow-collapse-up", None, "measurement", 2),
    (
        "marginal_fiscal",
        "Costo marginal kWh con impuestos",
        "ARS/kWh",
        "mdi:arrow-collapse-up",
        None,
        "measurement",
        2,
    ),
    ("kwh_factura_meter", "kWh medidor última factura", "kWh", "mdi:counter", "energy", "total", 0),
    ("dolar_oficial", "Dólar oficial (venta)", "ARS", "mdi:currency-usd", None, "measurement", 2),
    ("inversion_total_usd", "Inversión total", "USD", "mdi:solar-panel", "monetary", "total", 2),
    ("inversion_total_ars", "Inversión total (ARS)", "ARS", "mdi:solar-panel", "monetary", "total", 0),
    ("ahorro_acumulado_usd", "Ahorro acumulado", "USD", "mdi:hand-coin", "monetary", "total", 2),
    ("amortizacion_pct", "Amortización recuperada", "%", "mdi:percent", None, "measurement", 2),
    ("meses_restantes", "Meses para amortizar", "meses", "mdi:calendar-clock", None, "measurement", 1),
    ("ledger_count", "Compras registradas", "unidades", "mdi:shopping", None, "measurement", 0),
    ("status", "Datos", None, "mdi:information-outline", None, None, 0),
]

CONF_PATH = "path"
CONF_MONTH = "month"
CONF_START = "start"
CONF_END = "end"
CONF_KWH_METER = "kwh_meter"
CONF_TOTAL_ARS = "total_ars"
CONF_FECHA = "fecha"
CONF_PRODUCTO = "producto"
CONF_USD = "usd"
CONF_ARS = "ars"
CONF_CUOTA = "cuota_servicio"
CONF_P1 = "p1"
CONF_P2 = "p2"
CONF_P3 = "p3"
CONF_CAP_BANDS = "cap_bands"
CONF_LEY12692 = "ley12692"
CONF_PCT_6604 = "pct_6604"
CONF_PCT_7797 = "pct_7797"
CONF_PCT_IVA = "pct_iva"
CONF_AHORRO_KWH = "ahorro_kwh"
CONF_AHORRO_USD = "ahorro_usd"
CONF_FILE_HASH = "file_hash"
CONF_API_KEY = "api_key"
CONF_ZONA = "zona"
CONF_SUBSIDIO = "subsidio"
CONF_CARACTERISTICA = "caracteristica"
CONF_TRAMOS = "tramos"

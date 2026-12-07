"""Config flow for the EPE Tarifa integration.

Create: entry with default values.
Reconfigure: menu of operations (add purchase, update tariff, register bill,
remove purchase, import CSV, update dollar, set period, import tariff table,
register savings period) that collect the data and call the coordinator
services. Also hosts the OptionsFlow that picks the source sensors.
"""

from __future__ import annotations

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.selector import (
    DateSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)

from .const import (
    CONF_AHORRO_KWH,
    CONF_AHORRO_USD,
    CONF_ARS,
    CONF_CUOTA,
    CONF_END,
    CONF_FECHA,
    CONF_KWH_METER,
    CONF_LEY12692,
    CONF_MONTH,
    CONF_P1,
    CONF_P2,
    CONF_P3,
    CONF_PATH,
    CONF_PCT_6604,
    CONF_PCT_7797,
    CONF_PCT_IVA,
    CONF_PRODUCTO,
    CONF_SENSOR_EPE,
    CONF_SENSOR_HOME,
    CONF_START,
    CONF_TOTAL_ARS,
    CONF_USD,
    DOMAIN,
    SENSOR_EPE,
    SENSOR_HOME,
)

MENU_OPTIONS = [
    "add_purchase",
    "update_tariff",
    "register_bill",
    "remove_purchase",
    "import_csv",
    "update_dolar",
    "set_period",
    "import_cut_month",
    "add_saved_period",
]


def _num(min_v: float = 0, step: float | None = None):
    """Selector de número en modo caja."""
    kwargs: dict = {"min": min_v}
    if step is not None:
        kwargs["step"] = step
    return NumberSelector(NumberSelectorConfig(mode="box", **kwargs))


class EpeTarifaConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Flujo de EPE Tarifa: crear entrada o menú de operaciones."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        self._async_abort_entries_match()
        if user_input is not None:
            return self.async_create_entry(title="EPE Tarifa", data={})
        return self.async_show_form(step_id="user")

    async def async_step_import(self, user_input=None):
        return await self.async_step_user(user_input)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> EpeTarifaOptionsFlow:
        """Return the options flow (config_entry is wired by HA, not by us)."""
        return EpeTarifaOptionsFlow()

    async def async_step_reconfigure(self, user_input=None):
        """Reconfiguración: menú principal con las operaciones disponibles."""
        return await self.async_step_menu()

    async def async_step_menu(self, user_input=None):
        if user_input is not None:
            option = user_input["next_step"]
            if option == "add_purchase":
                return await self.async_step_add_purchase()
            if option == "update_tariff":
                return await self.async_step_update_tariff()
            if option == "register_bill":
                return await self.async_step_register_bill()
            if option == "remove_purchase":
                return await self.async_step_remove_purchase()
            if option == "import_csv":
                return await self.async_step_import_csv()
            if option == "update_dolar":
                try:
                    await self._call_service("update_dolar_now", {})
                    return self.async_abort(reason="dolar_actualizado")
                except (HomeAssistantError, ValueError):
                    return self.async_abort(reason="error_servicio")
            if option == "set_period":
                return await self.async_step_set_period()
            if option == "import_cut_month":
                return await self.async_step_import_cut_month()
            if option == "add_saved_period":
                return await self.async_step_add_saved_period()
        return self.async_show_menu(step_id="menu", menu_options=MENU_OPTIONS)

    # ------------------------------------------------------------- helpers

    async def _call_service(self, service: str, data: dict) -> None:
        await self.hass.services.async_call(DOMAIN, service, data, blocking=True, context=self._async_current_context())

    # ------------------------------------------------------------ compras

    async def async_step_add_purchase(self, user_input=None):
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            try:
                await self._call_service("add_purchase", user_input)
                return self.async_abort(reason="compra_agregada")
            except (HomeAssistantError, ValueError) as exc:
                errors["base"] = "error_servicio"
                placeholders["error"] = str(exc)
        schema = vol.Schema(
            {
                vol.Required(CONF_FECHA): DateSelector(),
                vol.Required(CONF_PRODUCTO): TextSelector(),
                vol.Required(CONF_USD): _num(),
                vol.Required(CONF_ARS): _num(),
            }
        )
        return self.async_show_form(
            step_id="add_purchase", data_schema=schema, errors=errors, description_placeholders=placeholders or None
        )

    async def async_step_remove_purchase(self, user_input=None):
        coordinator = self.hass.data.get(DOMAIN)
        items = coordinator.ledger._data.get("list", []) if coordinator else []
        if not items:
            return self.async_abort(reason="ledger_vacio")
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            try:
                await self._call_service("remove_purchase", user_input)
                return self.async_abort(reason="compra_eliminada")
            except (HomeAssistantError, ValueError) as exc:
                errors["base"] = "error_servicio"
                placeholders["error"] = str(exc)
        options = [
            {
                "label": (
                    f"{item.get('fecha') or '?'} · {item.get('producto') or '?'} · "
                    f"{item.get('usd') if item.get('usd') is not None else '?'}"
                ),
                "value": str(idx),
            }
            for idx, item in enumerate(items)
        ]
        schema = vol.Schema(
            {
                vol.Required("index"): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                ),
            }
        )
        return self.async_show_form(
            step_id="remove_purchase", data_schema=schema, errors=errors, description_placeholders=placeholders or None
        )

    # ----------------------------------------------------------------- CUT

    async def async_step_update_tariff(self, user_input=None):
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            try:
                await self._call_service("update_tariff", user_input)
                return self.async_abort(reason="cut_actualizado")
            except (HomeAssistantError, ValueError) as exc:
                errors["base"] = "error_servicio"
                placeholders["error"] = str(exc)
        schema = vol.Schema(
            {
                vol.Required(CONF_MONTH): TextSelector(),
                vol.Required(CONF_CUOTA): _num(),
                vol.Required(CONF_P1): _num(),
                vol.Required(CONF_P2): _num(),
                vol.Required(CONF_P3): _num(),
                vol.Required(CONF_PCT_6604): _num(0, step=0.1),
                vol.Required(CONF_PCT_7797): _num(0, step=0.1),
                vol.Required(CONF_PCT_IVA): _num(0, step=0.1),
                vol.Required(CONF_LEY12692): _num(),
                vol.Optional("cap_bands_csv"): TextSelector(TextSelectorConfig(multiline=True)),
            }
        )
        return self.async_show_form(
            step_id="update_tariff", data_schema=schema, errors=errors, description_placeholders=placeholders or None
        )

    # ---------------------------------------------------------- factura

    async def async_step_register_bill(self, user_input=None):
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            try:
                await self._call_service("register_bill", user_input)
                return self.async_abort(reason="factura_registrada")
            except (HomeAssistantError, ValueError) as exc:
                errors["base"] = "error_servicio"
                placeholders["error"] = str(exc)
        schema = vol.Schema(
            {
                vol.Required(CONF_START): DateSelector(),
                vol.Required(CONF_END): DateSelector(),
                vol.Optional(CONF_KWH_METER): _num(),
                vol.Optional("medidor_anterior"): _num(),
                vol.Optional("medidor_actual"): _num(),
                vol.Required(CONF_TOTAL_ARS): _num(),
                vol.Optional("total_sin_fv"): _num(),
                vol.Optional("basico"): _num(),
                vol.Optional("ley6604"): _num(),
                vol.Optional("ley7797"): _num(),
                vol.Optional("cap"): _num(),
                vol.Optional("iva"): _num(),
                vol.Optional("ley12692"): _num(),
            }
        )
        return self.async_show_form(
            step_id="register_bill", data_schema=schema, errors=errors, description_placeholders=placeholders or None
        )

    # -------------------------------------------------------------- CSV

    async def async_step_import_csv(self, user_input=None):
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            try:
                await self._call_service("import_history_csv", user_input)
                return self.async_abort(reason="historico_importado")
            except (HomeAssistantError, ValueError) as exc:
                errors["base"] = "error_servicio"
                placeholders["error"] = str(exc)
        schema = vol.Schema(
            {
                vol.Required(CONF_PATH, default="www/epe/epe_historico_260921.csv"): TextSelector(),
            }
        )
        return self.async_show_form(
            step_id="import_csv", data_schema=schema, errors=errors, description_placeholders=placeholders or None
        )

    # ------------------------------------------------------- período/ahorro/CUT

    async def async_step_set_period(self, user_input=None):
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            try:
                await self._call_service("set_period", user_input)
                return self.async_abort(reason="periodo_actualizado")
            except (HomeAssistantError, ValueError) as exc:
                errors["base"] = "error_servicio"
                placeholders["error"] = str(exc)
        schema = vol.Schema(
            {
                vol.Optional(CONF_START): DateSelector(),
                vol.Optional(CONF_END): DateSelector(),
                vol.Optional("dias"): _num(1, step=1),
                vol.Optional(CONF_KWH_METER): _num(),
                vol.Optional("trifasica_dia"): _num(),
            }
        )
        return self.async_show_form(
            step_id="set_period", data_schema=schema, errors=errors, description_placeholders=placeholders or None
        )

    async def async_step_import_cut_month(self, user_input=None):
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            try:
                await self._call_service("import_cut_month", user_input)
                return self.async_abort(reason="cut_actualizado")
            except (HomeAssistantError, ValueError) as exc:
                errors["base"] = "error_servicio"
                placeholders["error"] = str(exc)
        schema = vol.Schema(
            {
                vol.Required(CONF_PATH): TextSelector(),
                vol.Optional(CONF_MONTH): TextSelector(),
            }
        )
        return self.async_show_form(
            step_id="import_cut_month", data_schema=schema, errors=errors, description_placeholders=placeholders or None
        )

    async def async_step_add_saved_period(self, user_input=None):
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            try:
                await self._call_service("add_saved_period", user_input)
                return self.async_abort(reason="ahorro_registrado")
            except (HomeAssistantError, ValueError) as exc:
                errors["base"] = "error_servicio"
                placeholders["error"] = str(exc)
        schema = vol.Schema(
            {
                vol.Optional("fecha"): DateSelector(),
                vol.Optional(CONF_START): DateSelector(),
                vol.Optional(CONF_END): DateSelector(),
                vol.Required(CONF_AHORRO_KWH): _num(),
                vol.Required(CONF_AHORRO_USD): _num(),
                vol.Optional("dolar"): _num(),
                vol.Optional("nota"): TextSelector(),
            }
        )
        return self.async_show_form(
            step_id="add_saved_period", data_schema=schema, errors=errors, description_placeholders=placeholders or None
        )


class EpeTarifaOptionsFlow(config_entries.OptionsFlow):
    """Pick the source sensors (EPE / home consumption) for the integration."""

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        options = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(CONF_SENSOR_EPE, default=options.get(CONF_SENSOR_EPE, SENSOR_EPE)): EntitySelector(
                    EntitySelectorConfig(domain="sensor", device_class="energy")
                ),
                vol.Required(CONF_SENSOR_HOME, default=options.get(CONF_SENSOR_HOME, SENSOR_HOME)): EntitySelector(
                    EntitySelectorConfig(domain="sensor", device_class="energy")
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)

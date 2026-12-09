"""Fase 5: simulate_bill runs as a response service without touching the stores.

Fase 8b: la respuesta sale del modelo nuevo (`billing.simulate_bill` con los
tramos de CUT del período); sin cuadro importado los tramos son la tarifa plana.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.epe_tarifa import EpeCoordinator, EpeStore, simulate_bill
from custom_components.epe_tarifa.const import DOMAIN


async def test_simulate_bill_service_returns_response_and_writes_nothing(
    hass: HomeAssistant,
) -> None:
    """The service answers with simulate_bill()'s dict and never persists."""
    entry = MockConfigEntry(domain=DOMAIN, data={}, title="EPE Tarifa")
    entry.add_to_hass(hass)

    with patch.object(EpeCoordinator, "async_refresh_dolar", AsyncMock(return_value=True)):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coordinator = hass.data[DOMAIN]

        with patch.object(EpeStore, "async_save", new_callable=AsyncMock) as save:
            response = await hass.services.async_call(
                DOMAIN,
                "simulate_bill",
                {"kwh": 420},
                blocking=True,
                return_response=True,
            )

    assert response == simulate_bill(420, coordinator.tramos())
    assert response["dias"] == coordinator.period._data["dias"] == 60
    assert response["total"] > 0
    save.assert_not_awaited()

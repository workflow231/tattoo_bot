from unittest.mock import AsyncMock
from datetime import date, time

import pytest

from services.admin_appointment_service import AdminAppointmentService


@pytest.mark.anyio
async def test_decision_rechecks_admin_role_before_mutation(monkeypatch) -> None:
    monkeypatch.setenv("ADMIN_IDS", "101")
    change_status = AsyncMock()
    monkeypatch.setattr(
        "services.admin_appointment_service.transition_pending_appointment",
        change_status,
    )

    result = await AdminAppointmentService(session=None).decide_appointment(
        actor_telegram_id=102, appointment_id=1, action="reject"
    )

    assert result.status == "unavailable"
    assert result.client_chat_id is None and result.client_message is None
    change_status.assert_not_awaited()


def test_admin_card_formats_custom_sketch_request() -> None:
    appointment = _appointment(status="pending")
    appointment.request_type = "custom_sketch"

    card_text = AdminAppointmentService(session=None).build_admin_card_text(appointment)

    assert "Эскиз: Мой эскиз — цена договорная" in card_text


def _appointment(status: str):
    return type(
        "AppointmentStub",
        (),
        {
            "id": 1,
            "status": status,
            "user": None,
            "sketch": None,
            "request_type": "catalog_sketch",
            "client_sketch_photo_file_id": None,
            "appointment_date": date(2026, 7, 13),
            "appointment_time": time(12, 0),
            "client_comment": None,
        },
    )()

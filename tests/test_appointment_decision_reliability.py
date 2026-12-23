import asyncio
from datetime import date, time

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from db.models import Appointment, User
from db.session import Base
from services.admin_appointment_service import AdminAppointmentService
from services.appointment_service import AppointmentService

ADMIN = 10
OWNER = 20
FOREIGN = 30


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def _change(session, operation, appointment_id):
    actor, action = operation
    if action == "cancel":
        return await AppointmentService(session).cancel_current_user_appointment(
            actor, appointment_id
        )
    return await AdminAppointmentService(session).decide_appointment(
        actor_telegram_id=actor, appointment_id=appointment_id, action=action
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("first", "second", "winner"),
    [
        ((ADMIN, "confirm"), (ADMIN, "reject"), "confirmed"),
        ((ADMIN, "reject"), (ADMIN, "confirm"), "rejected"),
        ((ADMIN, "confirm"), (OWNER, "cancel"), "confirmed"),
        ((OWNER, "cancel"), (ADMIN, "confirm"), "cancelled"),
    ],
)
async def test_two_independent_decisions_cannot_overwrite(
    tmp_path, monkeypatch, first, second, winner
):
    monkeypatch.setenv("ADMIN_IDS", str(ADMIN))
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'case.sqlite'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as seed:
            user = User(telegram_id=OWNER)
            seed.add(user)
            await seed.flush()
            booking = Appointment(
                user_id=user.id,
                appointment_date=date(2026, 12, 31),
                appointment_time=time(10),
                request_type="no_sketch",
                status="pending",
            )
            seed.add(booking)
            await seed.commit()
            booking_id = booking.id

        release = asyncio.Event()
        async with sessions() as a, sessions() as b:

            async def losing_decision():
                await release.wait()
                return await _change(b, second, booking_id)

            losing = asyncio.create_task(losing_decision())
            first_result = await _change(a, first, booking_id)
            release.set()
            second_result = await asyncio.wait_for(losing, timeout=5)
            assert not a.in_transaction() and not b.in_transaction()
            if first[1] != "cancel":
                assert first_result.status == winner
                assert (
                    first_result.client_chat_id == OWNER and first_result.client_message
                )
            else:
                assert first_result and "отменена" in first_result
            if second[1] != "cancel":
                assert second_result.status == "stale"
                assert (
                    not second_result.client_chat_id
                    and not second_result.client_message
                )
            else:
                assert second_result and "не" in second_result.lower()

        async with sessions() as independent:
            state = await independent.scalar(
                select(Appointment.status).where(Appointment.id == booking_id)
            )
            assert state == winner
            assert (
                await AppointmentService(independent).cancel_current_user_appointment(
                    FOREIGN, booking_id
                )
                is None
            )
            assert not independent.in_transaction()
    finally:
        await engine.dispose()


def test_card_binding_preserves_original_booking_and_actor() -> None:
    from aiogram import Bot
    from aiogram.types import CallbackQuery

    from bot.appointment_actions import card_action, read_card_action

    bot = Bot("100001:SYNTHTESTNOEXTERNAL")
    a = card_action(bot.id, ADMIN, "c", 1)
    b = card_action(bot.id, ADMIN, "c", 2)
    assert a != b and len(a.encode()) <= 64

    def callback(data, *, actor=ADMIN, chat_type="private"):
        return CallbackQuery.model_validate(
            {
                "id": "test",
                "from": {"id": actor, "first_name": "Fixture", "is_bot": False},
                "chat_instance": "private-fixture",
                "data": data,
                "message": {
                    "message_id": 1,
                    "date": 1700000000,
                    "chat": {"id": actor, "type": chat_type},
                },
            },
            context={"bot": bot},
        )

    assert read_card_action(callback(a)) == ("c", 1)
    assert read_card_action(callback(b)) == ("c", 2)
    assert read_card_action(callback(a.replace(":1:", ":2:"))) is None
    assert read_card_action(callback(a.replace(":c:", ":r:"))) is None
    assert read_card_action(callback(a, actor=FOREIGN)) is None
    assert read_card_action(callback(a, chat_type="group")) is None
    assert read_card_action(callback("ta1:x:" + "9" * 100)) is None

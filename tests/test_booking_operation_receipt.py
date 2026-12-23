from datetime import date, time

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from db.models import Appointment, BookingOperation, User
from db.repositories.booking_operations import (
    SESSION_KEY,
    CriticalCommand,
    OperationLost,
    acquire_operation,
    claim,
    commit_outcome,
)
from db.session import Base


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_booking_and_receipt_share_the_commit(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'fixture.sqlite'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        command = CriticalCommand(444, 10, 555, "create", "a" * 64, "b" * 32)
        async with sessions() as session:
            assert await claim(session, command, new_authorized=True) == "new"

        async with sessions() as worker:
            worker.info[SESSION_KEY] = command
            await acquire_operation(worker, actor_id=555, action="create")
            owner = User(telegram_id=555)
            worker.add(owner)
            await worker.flush()
            booking = Appointment(
                user_id=owner.id,
                appointment_date=date(2027, 1, 2),
                appointment_time=time(10),
                request_type="no_sketch",
                status="pending",
            )
            worker.add(booking)
            await worker.flush()
            async with sessions() as independent:
                assert await independent.scalar(select(Appointment.id)) is None
                assert (
                    await independent.scalar(select(BookingOperation.state)) == "intent"
                )
            await commit_outcome(worker, command, "created", booking.id)

        async with sessions() as independent:
            booking_id = await independent.scalar(select(Appointment.id))
            receipt = (await independent.execute(select(BookingOperation))).scalar_one()
            assert (receipt.state, receipt.appointment_id) == ("created", booking_id)

        async with sessions() as duplicate:
            assert await claim(duplicate, command, new_authorized=True) == "created"

        async with sessions() as stale:
            stale.info[SESSION_KEY] = command
            with pytest.raises(OperationLost):
                await acquire_operation(stale, actor_id=555, action="create")
    finally:
        await engine.dispose()

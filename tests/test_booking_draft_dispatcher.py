from datetime import UTC, datetime, time, timedelta

import pytest
from aiogram import Bot, Dispatcher, Router
from aiogram.client.session.base import BaseSession
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.types import InlineKeyboardMarkup, Update
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from bot import keyboards as k
from bot import main as app
from bot.middlewares import db, update_idempotency
from db.models import Appointment, BookingOperation
from db.session import Base
from db.writer_fence import WriterFence
from services.working_hours_service import WorkingHoursDraft, WorkingHoursService

ACTOR = 72001


class LocalTransport(BaseSession):
    def __init__(self):
        super().__init__()
        self.button = None

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        raise AssertionError("not a streaming scenario")
        yield b""

    async def make_request(self, bot, method, timeout=None):
        markup = getattr(method, "reply_markup", None)
        if isinstance(markup, InlineKeyboardMarkup):
            self.button = markup.inline_keyboard[0][0].callback_data
        return True


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_old_equal_booking_draft_does_not_create_new_booking(
    tmp_path, monkeypatch
):
    path = tmp_path / "draft-lifetimes.sqlite3"
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(db, "SessionLocal", sessions)
    monkeypatch.setattr(update_idempotency, "SessionLocal", sessions)
    monkeypatch.setenv("BOT_TIMEZONE", "UTC")
    now = datetime.now(UTC)
    day = now.date() + timedelta(days=2)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with sessions() as session:
        await WorkingHoursService(session).set_temporary_working_hours(
            day, WorkingHoursDraft(time(12), time(17), 30)
        )
    transport = LocalTransport()
    bot = Bot("100001:SYNTHETIC_TATTOO_CASE", session=transport)
    sequence = 50
    actor = {"id": ACTOR, "is_bot": False, "first_name": "Fixture"}
    message = {
        "message_id": 1,
        "date": int(now.timestamp()),
        "chat": {"id": ACTOR, "type": "private"},
    }
    try:
        with WriterFence().hold(path) as fence:
            dispatcher = Dispatcher(events_isolation=SimpleEventIsolation())
            dispatcher.update.middleware(
                update_idempotency.UpdateIdempotencyMiddleware(fence)
            )
            dispatcher.update.middleware(db.DbSessionMiddleware())
            # Routers are module-level instances and only allow one parent;
            # restore their original test-process parents after this scenario.
            for router in vars(app).values():
                if isinstance(router, Router):
                    monkeypatch.setattr(router, "_parent_router", None)
            app._include_routers(dispatcher)
            state = dispatcher.fsm.get_context(bot=bot, chat_id=ACTOR, user_id=ACTOR)

            async def send(value, *, click=False):
                nonlocal sequence
                sequence += 1
                if click:
                    payload = {
                        "callback_query": {
                            "id": str(sequence),
                            "from": actor,
                            "chat_instance": "synthetic",
                            "data": value,
                            "message": {
                                **message,
                                "from": {
                                    "id": bot.id,
                                    "is_bot": True,
                                    "first_name": "Fixture",
                                },
                            },
                        }
                    }
                else:
                    payload = {"message": {**message, "from": actor, "text": value}}
                await dispatcher.feed_update(
                    bot,
                    Update.model_validate(
                        {"update_id": sequence, **payload}, context={"bot": bot}
                    ),
                )

            async def draft():
                await send(k.CATALOG_BUTTON)
                await send(k.NO_SKETCH_REQUEST_BUTTON)
                if day.month != now.month:
                    await send(k.APPOINTMENT_NEXT_MONTH_BUTTON)
                choices = (await state.get_data())["appointment_available_dates"]
                await send(
                    next(
                        label
                        for label, date in choices.items()
                        if date == day.isoformat()
                    )
                )
                await send("12:00")
                await send(k.SKIP_COMMENT_BUTTON)
                assert transport.button
                return transport.button

            old_button = await draft()
            await send(k.CHANGE_COMMENT_BUTTON)
            await send(k.SKIP_COMMENT_BUTTON)
            assert transport.button == old_button
            await send(k.CANCEL_BUTTON)
            current_button = await draft()
            await send(old_button, click=True)
            async with sessions() as session:
                assert not (await session.scalars(select(BookingOperation))).all()
                assert not (await session.scalars(select(Appointment))).all()
            assert old_button != current_button
            await send(current_button, click=True)
            async with sessions() as session:
                booking = (await session.scalars(select(Appointment))).one()
                receipt = (await session.scalars(select(BookingOperation))).one()
                assert booking.appointment_date == day
                assert booking.appointment_time == time(12)
                assert receipt.appointment_id == booking.id
                assert receipt.state == "created"
    finally:
        await engine.dispose()

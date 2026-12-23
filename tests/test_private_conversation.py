from datetime import date, time

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.types import Update
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from bot.handlers import appointments
from bot.keyboards import MY_APPOINTMENTS_BUTTON
from bot.main import _include_routers
from bot.middlewares import db, update_idempotency
from bot.states import MyAppointmentsState
from db.models import Appointment, User
from db.session import Base
from services.admin_appointment_service import AdminAppointmentService
from services.appointment_service import AppointmentService

OWNER = 401
MASTER = 402
OTHER = 403
CANARY = "PRIVACY-FIXTURE-COMMENT"
PHOTO = "PRIVACY-FIXTURE-PHOTO"


class Sink(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        raise AssertionError("no streaming")
        yield b""

    async def make_request(self, bot, method, timeout=None):
        self.calls.append((type(method).__name__, method.model_dump(exclude_none=True)))
        return True


@pytest.fixture
def anyio_backend():
    return "asyncio"


def identity(actor, *, bot=False):
    return {"id": actor, "is_bot": bot, "first_name": "Fixture"}


@pytest.mark.anyio
async def test_t11_private_entry_before_queries_output_and_state(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'fixture.sqlite'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(db, "SessionLocal", sessions)
    monkeypatch.setattr(update_idempotency, "SessionLocal", sessions)
    monkeypatch.setenv("ADMIN_IDS", str(MASTER))
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with sessions() as session:
        owner = User(telegram_id=OWNER)
        session.add(owner)
        await session.flush()
        session.add(
            Appointment(
                user_id=owner.id,
                appointment_date=date(2027, 1, 2),
                appointment_time=time(10),
                request_type="custom_sketch",
                status="pending",
                client_comment=CANARY,
                client_sketch_photo_file_id=PHOTO,
            )
        )
        await session.commit()

    sql = []
    service_calls = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def record_sql(conn, cursor, statement, params, context, executemany):
        sql.append(statement)

    def spy(obj, name):
        real = getattr(obj, name)

        async def counted(*args, **kwargs):
            service_calls.append(name)
            return await real(*args, **kwargs)

        monkeypatch.setattr(obj, name, counted)

    spy(appointments, "_send_my_appointments_list")
    spy(AppointmentService, "get_current_user_appointment_card")
    spy(AdminAppointmentService, "get_appointment_card")
    sink = Sink()
    bot = Bot("100001:SYNTHTESTNOEXTERNAL", session=sink)
    dp = Dispatcher()
    dp.update.middleware(update_idempotency.UpdateIdempotencyMiddleware())
    dp.update.middleware(db.DbSessionMiddleware())
    _include_routers(dp)
    update_id = 100

    def msg(chat_id, chat_type, actor, **extra):
        value = {
            "message_id": 1,
            "date": 1700000000,
            "chat": {"id": chat_id, "type": chat_type, "title": "Fixture"},
            **extra,
        }
        if actor is not None:
            value["from"] = identity(actor)
        return value

    async def feed(**raw):
        nonlocal update_id
        update_id += 1
        await dp.feed_update(
            bot,
            Update.model_validate(
                {"update_id": update_id, **raw}, context={"bot": bot}
            ),
        )

    cases = [
        (
            "group-owner-list",
            msg(-41, "group", OWNER, text=MY_APPOINTMENTS_BUTTON),
            None,
        ),
        ("group-owner-card", msg(-42, "group", OWNER, text="Заявка #1"), None),
        ("supergroup-master", msg(-43, "supergroup", MASTER, text="Заявки"), None),
        ("group-foreign", msg(-44, "group", OTHER, text=MY_APPOINTMENTS_BUTTON), None),
        ("group-no-actor", msg(-45, "group", None, text=MY_APPOINTMENTS_BUTTON), None),
        (
            "group-owner-notice-journal",
            msg(-47, "group", OWNER, text="/reconcile_bookings"),
            None,
        ),
        (
            "supergroup-master-notice-review",
            msg(-48, "supergroup", MASTER, text="/review_booking_notice 1"),
            None,
        ),
        (
            "private-id-mismatch",
            msg(499, "private", OWNER, text=MY_APPOINTMENTS_BUTTON),
            None,
        ),
        (
            "forwarded-private",
            msg(
                OWNER,
                "private",
                OWNER,
                text=MY_APPOINTMENTS_BUTTON,
                forward_origin={
                    "type": "hidden_user",
                    "date": 1700000000,
                    "sender_user_name": "Fixture",
                },
            ),
            None,
        ),
    ]

    cases.append(
        (
            "private-forwarded-photo",
            msg(
                OWNER,
                "private",
                OWNER,
                photo=[
                    {
                        "file_id": PHOTO,
                        "file_unique_id": "fixture",
                        "width": 10,
                        "height": 10,
                    }
                ],
                forward_origin={
                    "type": "hidden_user",
                    "date": 1700000000,
                    "sender_user_name": "Fixture",
                },
            ),
            None,
        )
    )

    def query(actor=MASTER, message=None, *, inline=None):
        value = {
            "id": "test",
            "from": identity(actor),
            "chat_instance": "fixture",
            "data": "admcal:appointment:1",
        }
        if message is not None:
            value["message"] = message
        if inline is not None:
            value["inline_message_id"] = inline
        return value

    def card(chat_id, chat_type, **kwargs):
        return {
            **msg(chat_id, chat_type, None, **kwargs),
            "from": identity(bot.id, bot=True),
        }

    cases.extend(
        [
            ("group-admin-callback", None, query(message=card(-43, "supergroup"))),
            (
                "mismatched-private-callback",
                None,
                query(message=card(OWNER, "private")),
            ),
            (
                "forwarded-callback",
                None,
                query(
                    message=card(
                        MASTER,
                        "private",
                        forward_origin={
                            "type": "hidden_user",
                            "date": 1700000000,
                            "sender_user_name": "Fixture",
                        },
                    )
                ),
            ),
            (
                "inaccessible-callback",
                None,
                query(message=card(MASTER, "private", date=0)),
            ),
            ("inline-callback", None, query(inline="fixture-inline")),
            ("non-bot-card", None, query(message=msg(MASTER, "private", MASTER))),
        ]
    )

    errors = []
    try:
        for name, message, callback in cases:
            raw = message or (callback.get("message") if callback else None)
            who = (message or callback).get("from")
            state = None
            if raw and who:
                state = dp.fsm.get_context(
                    bot=bot, chat_id=raw["chat"]["id"], user_id=who["id"]
                )
                await state.set_state(MyAppointmentsState.choosing_appointment)
                await state.set_data({"appointment_buttons": {"Заявка #1": 1}})
            sql.clear()
            service_calls.clear()
            sink.calls.clear()
            try:
                await feed(
                    **(
                        {"message": message}
                        if message
                        else {"callback_query": callback}
                    )
                )
            except TypeError as error:
                if name != "group-no-actor" or str(error) != (
                    "show_my_appointments() missing 1 required positional argument: 'state'"
                ):
                    raise
                errors.append((name, type(error).__name__))
                continue
            protected_sql = [s for s in sql if "processed_updates" not in s.lower()]
            payload = sink.calls
            valid_output = (
                len(payload) == 1
                and payload[0][0]
                == ("SendMessage" if message else "AnswerCallbackQuery")
                and payload[0][1].get("text")
                == (
                    "Прикрепите оригинал изображения в личном чате с ботом."
                    if name == "private-forwarded-photo"
                    else "Откройте личный чат с ботом."
                )
                and "reply_markup" not in payload[0][1]
            )
            state_same = state is None or (
                await state.get_state()
                == MyAppointmentsState.choosing_appointment.state
                and await state.get_data() == {"appointment_buttons": {"Заявка #1": 1}}
            )
            if protected_sql or service_calls or not valid_output or not state_same:
                errors.append(
                    (
                        name,
                        len(protected_sql),
                        list(service_calls),
                        [x[0] for x in payload],
                        state_same,
                    )
                )
        assert not errors, errors

        sink.calls.clear()
        await feed(message=msg(OWNER, "private", OWNER, text=MY_APPOINTMENTS_BUTTON))
        await feed(message=msg(OWNER, "private", OWNER, text="Заявка #1"))
        assert any(CANARY in str(call) for call in sink.calls)
        assert any(call[1].get("text") == "Заявка #1: действие" for call in sink.calls)

        sink.calls.clear()
        await feed(callback_query=query(message=card(MASTER, "private")))
        assert any(CANARY in str(call) for call in sink.calls)
        assert any(
            call[1].get("caption") == "Заявка #1: эскиз клиента" for call in sink.calls
        )
    finally:
        await bot.session.close()
        await dp.storage.close()
        await engine.dispose()

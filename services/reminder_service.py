"""Bounded journal-backed next-day reminders; no historic reconstruction."""

from collections.abc import Callable
from datetime import date, timedelta

from aiogram import Bot
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import aliased, selectinload

from db.models import Appointment, BookingNotice
from db.repositories.booking_notices import record_reminder_notice
from db.writer_fence import WriterFence
from services.appointment_service import DATE_FORMAT, TIME_FORMAT, AppointmentService
from services.client_text_service import ClientTextService
from services.notice_delivery import NoticeDelivery
from services.notice_supervisor import local_write
from utils.timezone import today_in_bot_timezone

REMINDER_BATCH = 16


async def eligible_reminder_bookings(session, tomorrow, bot_id):
    origin = aliased(BookingNotice)
    previous = aliased(BookingNotice)
    return (
        await session.execute(
            select(Appointment, origin.master_id, origin.recipient_id)
            .options(selectinload(Appointment.user), selectinload(Appointment.sketch))
            .join(origin, origin.appointment_id == Appointment.id)
            .where(
                Appointment.appointment_date == tomorrow,
                Appointment.status == "confirmed",
                Appointment.reminder_sent.is_(False),
                origin.bot_id == bot_id,
                origin.kind == "confirmed",
                origin.state == "api_accepted",
                origin.message_id > 0,
                ~select(previous.id)
                .where(
                    previous.bot_id == bot_id,
                    previous.appointment_id == Appointment.id,
                    previous.kind == "reminder",
                )
                .exists(),
            )
            .order_by(Appointment.appointment_time, Appointment.id)
            .limit(REMINDER_BATCH)
        )
    ).all()


class ReminderService:
    def __init__(
        self,
        sessions: async_sessionmaker,
        bot: Bot,
        fence: WriterFence,
        *,
        clock: Callable[[], date] | None = None,
        window: Callable[[], tuple[date, bool]] | None = None,
    ):
        self.sessions, self.bot, self.fence = sessions, bot, fence
        self.clock = clock or today_in_bot_timezone
        self.window = window
        self._delivery_window = window or (lambda: (self.clock(), True))

    async def send_tomorrow_reminders(
        self, today: date | None = None, *, selection_day: date | None = None
    ) -> int:
        self.fence.require_exclusive()
        effective_day = today or selection_day or self._delivery_window()[0]
        tomorrow = effective_day + timedelta(days=1)
        ids = await local_write(
            self._enqueue(tomorrow, effective_day, enforce_window=today is None)
        )
        if not ids:
            return 0

        async with self.sessions() as session:
            notice_ids = list(
                await session.scalars(
                    select(BookingNotice.id).where(
                        BookingNotice.bot_id == self.bot.id,
                        BookingNotice.kind == "reminder",
                        BookingNotice.state == "needs_notice",
                        BookingNotice.appointment_id.in_(ids),
                    )
                )
            )
        delivery = NoticeDelivery(
            self.sessions, self.bot, self.fence, window=self._delivery_window
        )
        accepted = 0
        for notice_id in notice_ids:
            accepted += (
                await delivery.dispatch(notice_id, today=today)
            ) == "api_accepted"
        return accepted

    async def _enqueue(
        self, tomorrow: date, selection_day: date, *, enforce_window: bool
    ) -> list[int]:
        self.fence.require_exclusive()

        def permitted():
            return (
                not enforce_window
                or self.window is None
                or self.window() == (selection_day, True)
            )

        if not permitted():
            return []
        async with self.sessions() as session:
            rows = await eligible_reminder_bookings(session, tomorrow, self.bot.id)
            if not rows:
                return []
            ids = []
            for appointment, master, original_recipient in rows:
                owner = appointment.user.telegram_id if appointment.user else None
                recipient = original_recipient if owner == original_recipient else None
                ids.append(appointment.id)
                sketch_name = AppointmentService(session).get_appointment_sketch_name(
                    appointment
                )
                await record_reminder_notice(
                    session,
                    bot_id=self.bot.id,
                    appointment_id=appointment.id,
                    master_id=master,
                    recipient_id=recipient,
                    content=ClientTextService().reminder_tomorrow(
                        appointment_date=appointment.appointment_date.strftime(
                            DATE_FORMAT
                        ),
                        appointment_time=appointment.appointment_time.strftime(
                            TIME_FORMAT
                        ),
                        sketch_name=sketch_name,
                    ),
                )
            if not permitted():
                await session.rollback()
                return []
            await session.commit()

        return ids

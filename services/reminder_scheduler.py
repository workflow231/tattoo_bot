from datetime import UTC, datetime

from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy.exc import SQLAlchemyError

from db.session import SessionLocal
from db.writer_fence import WriterFence
from services.notice_delivery import NoticeDelivery
from services.notice_supervisor import supervisor_for
from services.reminder_service import ReminderService
from utils.logger import logger
from utils.reminder_time import current_reminder_window
from utils.timezone import get_bot_timezone, now_in_bot_timezone


def start_reminder_scheduler(bot: Bot, fence: WriterFence) -> AsyncIOScheduler:
    timezone = get_bot_timezone()
    scheduler = AsyncIOScheduler(timezone=timezone)
    scheduler.add_job(
        _send_tomorrow_reminders,
        "interval",
        minutes=5,
        next_run_time=datetime.now(UTC),
        kwargs={"bot": bot, "fence": fence},
        id="send_tomorrow_reminders",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    scheduler.add_job(
        _resume_pending_notices,
        "interval",
        seconds=30,
        next_run_time=datetime.now(UTC),
        kwargs={"bot": bot, "fence": fence},
        id="resume_private_booking_notices",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    scheduler.start()
    return scheduler


async def _send_tomorrow_reminders(bot: Bot, fence: WriterFence, *, clock=None) -> None:
    clock = clock or now_in_bot_timezone

    def window():
        return current_reminder_window(clock())

    selection_day, is_open = window()
    if not is_open:
        return
    async with supervisor_for(fence).job() as allowed:
        if not allowed:
            return
        try:
            await ReminderService(
                SessionLocal, bot, fence, window=window
            ).send_tomorrow_reminders(selection_day=selection_day)
        except (SQLAlchemyError, RuntimeError):
            logger.error("Appointment reminder journal unavailable")


async def _resume_pending_notices(bot: Bot, fence: WriterFence) -> None:
    async with supervisor_for(fence).job() as allowed:
        if not allowed:
            return
        try:
            await NoticeDelivery(SessionLocal, bot, fence).drain()
        except (SQLAlchemyError, RuntimeError):
            logger.error("Private booking notice journal unavailable")

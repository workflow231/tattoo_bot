"""One private Telegram attempt after a committed claim; never automatic replay."""

import asyncio
import secrets
from dataclasses import dataclass
from datetime import date, timedelta

from aiogram import Bot
from aiogram.exceptions import (
    ClientDecodeError,
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramMigrateToChat,
    TelegramNotFound,
    TelegramRetryAfter,
    TelegramUnauthorizedError,
)
from aiogram.types import Message
from sqlalchemy.exc import SQLAlchemyError

from db.repositories.booking_notices import (
    candidates,
    claim_notice,
    finish_notice,
    notice_state,
    reconcile_interrupted,
    remains_eligible,
)
from db.writer_fence import WriterFence
from services.notice_supervisor import local_write, supervisor_for
from utils.logger import logger
from utils.reminder_time import current_reminder_window

_DEFINITE_REJECTIONS = (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramMigrateToChat,
    TelegramNotFound,
    TelegramRetryAfter,
    TelegramUnauthorizedError,
)

NOTICE_STATUS = {
    "needs_notice": "Уведомление ждёт отправки.",
    "sending": "Уведомление обрабатывается; доставка не подтверждена.",
    "api_accepted": "Telegram принял уведомление. Прочтение не подтверждено.",
    "failed": "Telegram отклонил уведомление. Требуется ручная сверка.",
    "not_sent": "Уведомление не отправлено. Требуется ручная сверка.",
    "unknown": (
        "Не удалось подтвердить отправку уведомления клиенту. "
        "Не отправляйте его повторно до ручной сверки."
    ),
}


@dataclass(frozen=True)
class Settlement:
    state: str
    reason: str | None = None
    message_id: int | None = None


class NoticeDelivery:
    def __init__(self, sessions, bot: Bot, fence: WriterFence, *, window=None):
        self.sessions, self.bot, self.fence = sessions, bot, fence
        self.window = window or current_reminder_window

    async def dispatch(self, notice_id: int, *, today: date | None = None) -> str:
        self.fence.require_exclusive()
        supervisor = supervisor_for(self.fence)
        claim_id = secrets.token_hex(16)
        key = (self.bot.id, notice_id, claim_id)
        if not supervisor.admit(key):
            return "needs_notice"
        terminal = Settlement("unknown", "caller_cancelled")
        committing = False

        def before_commit():
            nonlocal committing
            committing = True

        def reminder_snapshot():
            day, is_open = (today, True) if today is not None else self.window()
            return day + timedelta(days=1), is_open

        async def claim():
            tomorrow, reminder_open = reminder_snapshot()
            async with self.sessions() as session:
                return await claim_notice(
                    session,
                    notice_id=notice_id,
                    bot_id=self.bot.id,
                    fence=self.fence,
                    claim_id=claim_id,
                    tomorrow=tomorrow,
                    reminder_open=reminder_open,
                    before_commit=before_commit,
                )

        try:
            try:
                work, state = await local_write(
                    claim(), may_cancel=lambda: not committing
                )
            except SQLAlchemyError:
                terminal = Settlement("unknown", "claim_uncertain")
            else:
                if work is None:
                    return state
                terminal = await self._send(work, claim_id, reminder_snapshot)
            return await local_write(self._settle(notice_id, claim_id, terminal))
        except (asyncio.CancelledError, Exception) as interrupted:
            reason = (
                "caller_cancelled"
                if isinstance(interrupted, asyncio.CancelledError)
                else "attempt_interrupted"
            )
            generation = self.fence.generation

            async def retire():
                await self._write_receipt(
                    notice_id,
                    claim_id,
                    generation,
                    Settlement("unknown", reason),
                )

            # Reserve the exact local-only proof before joining cleanup. A class
            # outside the typed transport contract must never free this claim
            # without a durable terminal state or a retained same-fence proof.
            supervisor.retain(key, retire)
            try:
                await local_write(retire())
            except asyncio.CancelledError:
                logger.debug(
                    "Booking notice recovery proof retained after cancellation"
                )
            except Exception:  # noqa: BLE001 - exact local proof retained
                logger.warning("Booking notice receipt recovery deferred")
            else:
                supervisor.pending.pop(key, None)
            raise
        finally:
            supervisor.ended(key)

    async def _send(self, work, claim_id, reminder_snapshot) -> Settlement:
        # Fresh private ownership, role, booking state and local date, then close
        # the SQL session before transport starts.
        self.fence.require_exclusive()
        try:
            tomorrow, _ = reminder_snapshot()
            async with self.sessions() as session:
                eligible = await remains_eligible(
                    session,
                    bot_id=self.bot.id,
                    notice_id=work.id,
                    generation=self.fence.generation,
                    claim_id=claim_id,
                    tomorrow=tomorrow,
                )
        except SQLAlchemyError:
            return Settlement("not_sent", "eligibility_unavailable")
        latest_tomorrow, reminder_open = reminder_snapshot()
        if not eligible or (
            work.kind == "reminder" and work.appointment_date != latest_tomorrow
        ):
            return Settlement("not_sent", "eligibility_changed")
        if work.kind == "reminder" and not reminder_open:
            # The exact attempt did not cross the transport boundary; time
            # alone or lack of an ACK is never used as evidence for deferral.
            return Settlement("needs_notice", "window_deferred")
        self.fence.require_exclusive()
        try:
            async with asyncio.timeout(15):
                response = await self.bot.send_message(
                    chat_id=work.recipient_id, text=work.content
                )
        except _DEFINITE_REJECTIONS:
            return Settlement("failed", "telegram_rejected")
        except (TelegramAPIError, ClientDecodeError, TimeoutError, OSError):
            return Settlement("unknown", "telegram_uncertain")
        if (
            not isinstance(response, Message)
            or response.chat.type != "private"
            or response.chat.id != work.recipient_id
            or response.message_id <= 0
            or response.from_user is None
            or not response.from_user.is_bot
            or response.from_user.id != self.bot.id
        ):
            return Settlement("unknown", "ack_invalid")
        return Settlement("api_accepted", None, response.message_id)

    async def _write_receipt(
        self,
        notice_id: int,
        claim_id: str,
        generation: str,
        outcome: Settlement,
    ) -> bool:
        self.fence.require_exclusive()
        if generation != self.fence.generation:
            raise RuntimeError("notice generation changed")
        async with self.sessions() as session:
            return await finish_notice(
                session,
                notice_id=notice_id,
                bot_id=self.bot.id,
                generation=generation,
                claim_id=claim_id,
                state=outcome.state,
                reason=outcome.reason,
                message_id=outcome.message_id,
            )

    async def _settle(self, notice_id: int, claim_id: str, result: Settlement) -> str:
        generation = self.fence.generation
        key = (self.bot.id, notice_id, claim_id)
        supervisor = supervisor_for(self.fence)

        async def persist(outcome: Settlement):
            return await self._write_receipt(notice_id, claim_id, generation, outcome)

        try:
            if await persist(result):
                return result.state
        except (SQLAlchemyError, RuntimeError):
            # A local write may already have committed. Inspect on a fresh
            # connection before classifying it; no positive result can be invented.
            try:
                async with self.sessions() as session:
                    state = await notice_state(session, self.bot.id, notice_id)
                if state != "sending":
                    return state
            except SQLAlchemyError:
                pass
            uncertain = (
                result
                if result.state == "unknown"
                else Settlement("unknown", "receipt_uncertain")
            )

            async def retry_proof():
                await persist(uncertain)

            try:
                if await persist(uncertain):
                    return "unknown"
            except (SQLAlchemyError, RuntimeError):
                supervisor.retain(key, retry_proof)
        try:
            async with self.sessions() as session:
                state = await notice_state(session, self.bot.id, notice_id)
            return "unknown" if state == "sending" else state
        except SQLAlchemyError:
            return "unknown"

    async def drain(self, *, today: date | None = None) -> int:
        supervisor = supervisor_for(self.fence)
        if supervisor.closing:
            return 0
        await supervisor.retry_due()

        async def recover():
            async with self.sessions() as session:
                await reconcile_interrupted(
                    session, bot_id=self.bot.id, fence=self.fence
                )
                day, reminder_open = (
                    (today, True) if today is not None else self.window()
                )
                return await candidates(
                    session,
                    self.bot.id,
                    reminder_open=reminder_open,
                    tomorrow=day + timedelta(days=1),
                )

        ids = await local_write(recover())
        accepted = 0
        for notice_id in ids:
            accepted += (await self.dispatch(notice_id, today=today)) == "api_accepted"
        return accepted

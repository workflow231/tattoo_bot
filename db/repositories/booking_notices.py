"""Durable private notice transitions. No Telegram requests in this module."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import Appointment, BookingNotice, User
from db.repositories.booking_operations import CriticalCommand
from db.writer_fence import WriterFence
from utils.config import get_admin_ids_from_env


def positive_private_id(value: int | None) -> bool:
    return type(value) is int and value > 0


def _recipient_content(recipient: int | None, content: str) -> dict:
    if not positive_private_id(recipient) or not content or len(content) > 4096:
        return {
            "recipient_id": None,
            "content": None,
            "state": "not_sent",
            "reason": "invalid_recipient",
        }
    return {"recipient_id": recipient, "content": content, "state": "needs_notice"}


async def record_decision_notice(
    session: AsyncSession,
    *,
    command: CriticalCommand,
    appointment_id: int,
    kind: str,
    recipient_id: int | None,
    content: str,
) -> int:
    if kind not in {"confirmed", "rejected"} or command.booking_id != appointment_id:
        raise ValueError("invalid booking notice")
    notice = BookingNotice(
        bot_id=command.bot_id,
        operation_update_id=command.update_id,
        appointment_id=appointment_id,
        kind=kind,
        master_id=command.actor_id,
        **_recipient_content(recipient_id, content),
    )
    session.add(notice)
    await session.flush()
    return notice.id


async def record_reminder_notice(
    session: AsyncSession,
    *,
    bot_id: int,
    appointment_id: int,
    recipient_id: int | None,
    content: str,
    master_id: int | None,
) -> None:
    await session.execute(
        insert(BookingNotice)
        .values(
            bot_id=bot_id,
            appointment_id=appointment_id,
            kind="reminder",
            master_id=master_id,
            **_recipient_content(recipient_id, content),
        )
        .on_conflict_do_nothing(index_elements=["bot_id", "appointment_id", "kind"])
    )


async def candidates(
    session: AsyncSession,
    bot_id: int,
    *,
    limit: int = 16,
    reminder_open: bool = True,
    tomorrow: date | None = None,
) -> list[int]:
    statement = select(BookingNotice.id).where(
        BookingNotice.bot_id == bot_id, BookingNotice.state == "needs_notice"
    )
    if not reminder_open and tomorrow is not None:
        # Keep waiting current-day reminders off the limited head in front of decisions.
        statement = statement.join(
            Appointment, Appointment.id == BookingNotice.appointment_id
        ).where(
            or_(
                BookingNotice.kind != "reminder",
                Appointment.appointment_date != tomorrow,
            )
        )
    rows = await session.scalars(statement.order_by(BookingNotice.id).limit(limit))
    return list(rows)


async def _has_accepted_origin(
    session: AsyncSession,
    *,
    bot_id: int,
    appointment_id: int,
    owner: int,
    master: int,
) -> bool:
    proof = await session.scalar(
        select(BookingNotice.id)
        .where(
            BookingNotice.bot_id == bot_id,
            BookingNotice.appointment_id == appointment_id,
            BookingNotice.kind == "confirmed",
            BookingNotice.state == "api_accepted",
            BookingNotice.message_id > 0,
            BookingNotice.recipient_id == owner,
            BookingNotice.master_id == master,
        )
        .limit(1)
    )
    return proof is not None


@dataclass(frozen=True)
class NoticeWork:
    id: int
    recipient_id: int
    master_id: int | None
    content: str
    kind: str
    appointment_date: date


async def claim_notice(
    session: AsyncSession,
    *,
    notice_id: int,
    bot_id: int,
    fence: WriterFence,
    claim_id: str,
    tomorrow: date,
    before_commit: Callable[[], None] = lambda: None,
    reminder_open: bool = True,
) -> tuple[NoticeWork | None, str]:
    fence.require_exclusive()
    await session.execute(text("BEGIN IMMEDIATE"))
    owned = await session.execute(
        select(
            BookingNotice,
            User.telegram_id,
            Appointment.status,
            Appointment.appointment_date,
            Appointment.reminder_sent,
        )
        .join(Appointment, Appointment.id == BookingNotice.appointment_id)
        .join(User, User.id == Appointment.user_id)
        .where(BookingNotice.id == notice_id, BookingNotice.bot_id == bot_id)
    )
    row = owned.one_or_none()
    if row is None:
        return None, "unavailable"
    notice, owner, booking_status, booking_date, reminder_sent = row
    if notice.state != "needs_notice":
        return None, notice.state
    needs_notice = (
        BookingNotice.id == notice_id,
        BookingNotice.bot_id == bot_id,
        BookingNotice.state == "needs_notice",
    )
    reason = None
    if (
        not positive_private_id(owner)
        or owner != notice.recipient_id
        or not notice.content
    ):
        reason = "recipient_changed"
    elif (
        not positive_private_id(notice.master_id)
        or notice.master_id not in get_admin_ids_from_env()
    ):
        reason = "master_revoked"
    elif notice.kind == "reminder":
        if booking_status != "confirmed" or booking_date != tomorrow or reminder_sent:
            reason = "reminder_expired"
        elif not await _has_accepted_origin(
            session,
            bot_id=bot_id,
            appointment_id=notice.appointment_id,
            owner=owner,
            master=notice.master_id,
        ):
            reason = "origin_unproven"
        elif not reminder_open:
            # No attempt has begun. This current-day reminder may wait until cutoff.
            return None, "needs_notice"
    elif booking_status != notice.kind:
        reason = "decision_ineligible"

    if reason:
        await session.execute(
            update(BookingNotice)
            .where(*needs_notice)
            .values(state="not_sent", reason=reason, updated_at=func.now())
        )
        before_commit()
        await session.commit()
        return None, "not_sent"

    work = NoticeWork(
        notice_id, owner, notice.master_id, notice.content, notice.kind, booking_date
    )
    fence.require_exclusive()
    changed = await session.scalar(
        update(BookingNotice)
        .where(*needs_notice)
        .values(
            state="sending",
            generation=fence.generation,
            claim_id=claim_id,
            updated_at=func.now(),
        )
        .returning(BookingNotice.id)
    )
    before_commit()
    await session.commit()
    return (work, "sending") if changed is not None else (None, "unavailable")


async def remains_eligible(
    session: AsyncSession,
    *,
    bot_id: int,
    notice_id: int,
    generation: str,
    claim_id: str,
    tomorrow: date,
) -> bool:
    row = (
        await session.execute(
            select(
                BookingNotice.appointment_id,
                BookingNotice.kind,
                BookingNotice.master_id,
                BookingNotice.recipient_id,
                User.telegram_id,
                Appointment.status,
                Appointment.appointment_date,
                Appointment.reminder_sent,
            )
            .join(Appointment, Appointment.id == BookingNotice.appointment_id)
            .join(User, User.id == Appointment.user_id)
            .where(
                BookingNotice.bot_id == bot_id,
                BookingNotice.id == notice_id,
                BookingNotice.generation == generation,
                BookingNotice.claim_id == claim_id,
                BookingNotice.state == "sending",
            )
        )
    ).one_or_none()
    if row is None:
        return False
    appointment_id, kind, master, recipient, owner, status, due, reminder_sent = row
    if not (
        positive_private_id(owner)
        and owner == recipient
        and positive_private_id(master)
        and master in get_admin_ids_from_env()
    ):
        return False
    if kind == "reminder":
        return (
            status == "confirmed"
            and due == tomorrow
            and not reminder_sent
            and await _has_accepted_origin(
                session,
                bot_id=bot_id,
                appointment_id=appointment_id,
                owner=owner,
                master=master,
            )
        )
    return status == kind


async def finish_notice(
    session: AsyncSession,
    *,
    notice_id: int,
    bot_id: int,
    generation: str,
    claim_id: str,
    state: str,
    reason: str | None = None,
    message_id: int | None = None,
) -> bool:
    if state == "needs_notice" and reason != "window_deferred":
        raise ValueError("only guarded pre-wire cutoff can defer a sending reminder")
    reminder_only = (
        (BookingNotice.kind == "reminder",) if state == "needs_notice" else ()
    )
    changed = await session.execute(
        update(BookingNotice)
        .where(
            BookingNotice.id == notice_id,
            BookingNotice.bot_id == bot_id,
            BookingNotice.state == "sending",
            BookingNotice.generation == generation,
            BookingNotice.claim_id == claim_id,
            *reminder_only,
        )
        .values(
            state=state,
            reason=reason,
            message_id=message_id,
            updated_at=func.now(),
            **(
                {"generation": None, "claim_id": None}
                if state == "needs_notice"
                else {}
            ),
        )
        .returning(BookingNotice.kind, BookingNotice.appointment_id)
    )
    row = changed.one_or_none()
    if row and row.kind == "reminder" and state == "api_accepted":
        await session.execute(
            update(Appointment)
            .where(Appointment.id == row.appointment_id)
            .values(reminder_sent=True)
        )
    await session.commit()
    return row is not None


async def reconcile_interrupted(
    session: AsyncSession, *, bot_id: int, fence: WriterFence
) -> None:
    fence.require_exclusive()
    await session.execute(
        update(BookingNotice)
        .where(
            BookingNotice.bot_id == bot_id,
            BookingNotice.state == "sending",
            BookingNotice.generation != fence.generation,
        )
        .values(state="unknown", reason="writer_interrupted", updated_at=func.now())
    )
    await session.commit()


async def notice_state(session: AsyncSession, bot_id: int, notice_id: int) -> str:
    return (
        await session.scalar(
            select(BookingNotice.state).where(
                BookingNotice.bot_id == bot_id, BookingNotice.id == notice_id
            )
        )
        or "unavailable"
    )


def _visible(actor_id: int, master: bool):
    owner = (User.telegram_id == actor_id) & (BookingNotice.recipient_id == actor_id)
    # A current master operates the shop journal; never reveal owner IDs or content.
    return or_(owner, master)


@dataclass(frozen=True)
class NoticeStatus:
    id: int
    appointment_id: int
    kind: str
    state: str
    reviewed: bool


REVIEWABLE = ("unknown", "failed", "not_sent")
NOTICE_PAGE_SIZE = 5


def _notice_status_statement(bot_id: int, actor_id: int, master: bool):
    return (
        select(
            BookingNotice.id,
            BookingNotice.appointment_id,
            BookingNotice.kind,
            BookingNotice.state,
            BookingNotice.reviewed_at.is_not(None),
        )
        .join(Appointment, Appointment.id == BookingNotice.appointment_id)
        .join(User, User.id == Appointment.user_id)
        .where(BookingNotice.bot_id == bot_id, _visible(actor_id, master))
    )


async def recent_visible_notices(
    session: AsyncSession,
    *,
    bot_id: int,
    actor_id: int,
    master: bool,
) -> list[NoticeStatus]:
    records = await session.execute(
        _notice_status_statement(bot_id, actor_id, master)
        .order_by(BookingNotice.id.desc())
        .limit(NOTICE_PAGE_SIZE)
    )
    return [NoticeStatus(*row) for row in records]


async def unresolved_notice_page(
    session: AsyncSession,
    *,
    bot_id: int,
    actor_id: int,
    master: bool,
    before: int | None = None,
) -> tuple[list[NoticeStatus], int | None]:
    statement = _notice_status_statement(bot_id, actor_id, master).where(
        BookingNotice.state.in_(REVIEWABLE), BookingNotice.reviewed_at.is_(None)
    )
    if before is not None:
        statement = statement.where(BookingNotice.id < before)
    rows = (
        await session.execute(
            statement.order_by(BookingNotice.id.desc()).limit(NOTICE_PAGE_SIZE + 1)
        )
    ).all()
    result = [NoticeStatus(*row) for row in rows[:NOTICE_PAGE_SIZE]]
    return result, result[-1].id if len(rows) > NOTICE_PAGE_SIZE else None


async def mark_reviewed(
    session: AsyncSession,
    *,
    bot_id: int,
    actor_id: int,
    master: bool,
    notice_id: int,
) -> bool:
    visible = (
        select(BookingNotice.id)
        .join(Appointment, Appointment.id == BookingNotice.appointment_id)
        .join(User, User.id == Appointment.user_id)
        .where(
            BookingNotice.bot_id == bot_id,
            BookingNotice.id == notice_id,
            _visible(actor_id, master),
            BookingNotice.state.in_(REVIEWABLE),
        )
    )
    reviewed = await session.scalar(
        update(BookingNotice)
        .where(BookingNotice.id.in_(visible), BookingNotice.reviewed_at.is_(None))
        .values(reviewed_by=actor_id, reviewed_at=func.now())
        .returning(BookingNotice.id)
    )
    await session.commit()
    return reviewed is not None

"""Private, durable command receipts. No Telegram payloads or network calls."""

from dataclasses import dataclass

from sqlalchemy import select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import BookingOperation, ProcessedUpdate
from db.writer_fence import WriterFence

SESSION_KEY = "critical_booking_operation"


@dataclass(frozen=True)
class CriticalCommand:
    bot_id: int
    update_id: int
    actor_id: int
    action: str
    fingerprint: str
    generation: str
    booking_id: int | None = None


class OperationLost(RuntimeError):
    """No authoritative owned intent remains for the attempted change."""


async def claim(
    session: AsyncSession, command: CriticalCommand, *, new_authorized: bool
) -> str:
    # Serialize read-and-admit, including concurrent admission under new update IDs.
    if not new_authorized:
        prior = await session.scalar(
            select(BookingOperation.state).where(
                BookingOperation.bot_id == command.bot_id,
                BookingOperation.update_id == command.update_id,
                BookingOperation.actor_id == command.actor_id,
                BookingOperation.action == command.action,
                BookingOperation.fingerprint == command.fingerprint,
            )
        )
        return prior or "unavailable"
    await session.execute(text("BEGIN IMMEDIATE"))
    previous = await session.get(
        BookingOperation, {"bot_id": command.bot_id, "update_id": command.update_id}
    )
    if previous:
        matches = (
            previous.actor_id == command.actor_id
            and previous.action == command.action
            and previous.fingerprint == command.fingerprint
        )
        return previous.state if matches else "unavailable"
    if await session.get(ProcessedUpdate, command.update_id):
        return "legacy_unknown"
    pending = await session.scalar(
        select(BookingOperation.update_id)
        .where(
            BookingOperation.bot_id == command.bot_id,
            BookingOperation.actor_id == command.actor_id,
            BookingOperation.action == command.action,
            BookingOperation.state == "intent",
        )
        .limit(1)
    )
    if pending is not None:
        return "intent"
    session.add(
        BookingOperation(
            bot_id=command.bot_id,
            update_id=command.update_id,
            actor_id=command.actor_id,
            action=command.action,
            fingerprint=command.fingerprint,
            generation=command.generation,
            state="intent",
        )
    )
    await session.commit()
    return "new"


def _owned(command: CriticalCommand, state: str):
    return (
        BookingOperation.bot_id == command.bot_id,
        BookingOperation.update_id == command.update_id,
        BookingOperation.actor_id == command.actor_id,
        BookingOperation.action == command.action,
        BookingOperation.fingerprint == command.fingerprint,
        BookingOperation.generation == command.generation,
        BookingOperation.state == state,
    )


async def acquire_operation(
    session: AsyncSession, *, actor_id: int, action: str, booking_id: int | None = None
):
    command = session.info.get(SESSION_KEY)
    if command is None:
        return None
    if (command.actor_id, command.action, command.booking_id) != (
        actor_id,
        action,
        booking_id,
    ):
        raise OperationLost()
    result = await session.execute(
        update(BookingOperation)
        .where(*_owned(command, "intent"))
        .values(state="working")
        .returning(BookingOperation.update_id)
    )
    if result.scalar_one_or_none() is None:
        raise OperationLost()
    return command


async def commit_outcome(
    session: AsyncSession,
    command: CriticalCommand | None,
    state: str,
    appointment_id: int | None = None,
) -> None:
    if command is not None:
        result = await session.execute(
            update(BookingOperation)
            .where(*_owned(command, "working"))
            .values(state=state, appointment_id=appointment_id)
            .returning(BookingOperation.update_id)
        )
        if result.scalar_one_or_none() is None:
            raise OperationLost()
    await session.commit()


async def abandon_own_expired_intents(
    session: AsyncSession, fence: WriterFence, bot_id: int, actor_id: int
) -> int:
    fence.require_exclusive()
    await session.execute(text("BEGIN IMMEDIATE"))
    pending = (
        (
            await session.execute(
                select(BookingOperation).where(
                    BookingOperation.bot_id == bot_id,
                    BookingOperation.actor_id == actor_id,
                    BookingOperation.generation != fence.generation,
                    BookingOperation.state == "intent",
                    BookingOperation.appointment_id.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    fence.require_exclusive()
    count = 0
    for row in pending:
        exact = CriticalCommand(
            row.bot_id,
            row.update_id,
            row.actor_id,
            row.action,
            row.fingerprint,
            row.generation,
        )
        result = await session.execute(
            update(BookingOperation)
            .where(*_owned(exact, "intent"), BookingOperation.appointment_id.is_(None))
            .values(state="abandoned")
            .returning(BookingOperation.update_id)
        )
        count += int(result.scalar_one_or_none() is not None)
    await session.commit()
    return count


@dataclass(frozen=True)
class Outcome:
    state: str
    appointment_id: int | None


async def fresh_owned_outcome(
    session: AsyncSession, command: CriticalCommand | None
) -> Outcome | None:
    """Never use the failed transaction to infer whether it committed."""
    if command is None or session.bind is None:
        return None
    try:
        async with async_sessionmaker(session.bind)() as independent:
            row = (
                await independent.execute(
                    select(
                        BookingOperation.state, BookingOperation.appointment_id
                    ).where(
                        BookingOperation.bot_id == command.bot_id,
                        BookingOperation.update_id == command.update_id,
                        BookingOperation.actor_id == command.actor_id,
                        BookingOperation.action == command.action,
                        BookingOperation.fingerprint == command.fingerprint,
                    )
                )
            ).one_or_none()
            return Outcome(*row) if row else None
    except SQLAlchemyError:
        return None


async def recent_actor_outcomes(
    session: AsyncSession, *, bot_id: int, actor_id: int, master: bool
) -> list[Outcome]:
    actions = (
        ("create", "cancel", "confirm", "reject") if master else ("create", "cancel")
    )
    rows = (
        await session.execute(
            select(BookingOperation.state, BookingOperation.appointment_id)
            .where(
                BookingOperation.bot_id == bot_id,
                BookingOperation.actor_id == actor_id,
                BookingOperation.action.in_(actions),
            )
            .order_by(
                BookingOperation.created_at.desc(), BookingOperation.update_id.desc()
            )
            .limit(5)
        )
    ).all()
    return [Outcome(*row) for row in rows]


def outcome_text(outcome: Outcome | None) -> str:
    if outcome is None:
        return "Исход не подтверждён."
    text = {
        "created": "Заявка сохранена",
        "not_created": "Заявка не создана",
        "confirmed": "Заявка подтверждена",
        "rejected": "Заявка отклонена",
        "cancelled": "Заявка отменена",
        "abandoned": "Старый запрос закрыт без повторного выполнения",
        "slot_busy": "Действие не выполнено: слот занят",
        "stale": "Действие не выполнено: карточка уже изменилась",
        "unavailable": "Действие не выполнено",
    }.get(outcome.state)
    if text is None:
        return "Исход не подтверждён."
    return text + (f" (#{outcome.appointment_id})." if outcome.appointment_id else ".")

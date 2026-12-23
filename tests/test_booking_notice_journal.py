from __future__ import annotations

import asyncio
import sqlite3
import subprocess
import sys
from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError
from aiogram.methods import SendMessage
from aiogram.types import Message
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from db.models import Appointment, BookingNotice, BookingOperation, User
from db.repositories.booking_notices import (
    claim_notice,
    mark_reviewed,
    recent_visible_notices,
)
from db.repositories.booking_operations import SESSION_KEY, CriticalCommand, claim
from db.session import Base
from db.writer_fence import WriterFence
from services import notice_delivery, reminder_scheduler, reminder_service
from services.admin_appointment_service import AdminAppointmentService
from services.notice_delivery import NoticeDelivery
from services.notice_supervisor import stop_notice_supervisor, supervisor_for
from services.reminder_service import ReminderService

BOT = 11001
MASTER = 22001
OWNER = 22002
FOREIGN = 22003
TODAY = date(2027, 1, 2)


class Leaf:
    id = BOT

    def __init__(self, path, mode="accepted"):
        self.path, self.mode = path, mode
        self.effects = []
        self.started, self.back = asyncio.Event(), asyncio.Event()

    async def send_message(self, chat_id, text):
        # A separate writer can enter immediately while the Telegram leaf executes.
        with sqlite3.connect(self.path, timeout=0) as independent:
            independent.execute("BEGIN EXCLUSIVE")
            rows = independent.execute("SELECT state FROM booking_notices").fetchall()
            assert ("sending",) in rows
            independent.rollback()
        assert chat_id == OWNER
        self.effects.append((chat_id, text))
        self.started.set()
        if self.mode == "pause":
            await self.back.wait()
        if self.mode == "rejected":
            raise TelegramForbiddenError(
                SendMessage(chat_id=OWNER, text="synthetic"), "forbidden"
            )
        if self.mode == "unknown":
            raise TelegramNetworkError(
                SendMessage(chat_id=OWNER, text="synthetic"), "ambiguous"
            )
        if self.mode == "placeholder":
            return True
        return Message.model_validate(
            {
                "message_id": 88,
                "date": datetime(2027, 1, 2, tzinfo=UTC),
                "chat": {
                    "id": chat_id if self.mode != "other_ack" else FOREIGN,
                    "type": "private",
                },
                "from": {"id": BOT, "is_bot": True, "first_name": "Fixture"},
            }
        )


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def store(tmp_path, monkeypatch, anyio_backend):
    path = tmp_path / "notice.sqlite3"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{path}", connect_args={"timeout": 0.1}
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setenv("ADMIN_IDS", str(MASTER))
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield path, factory
    finally:
        await engine.dispose()


async def seed(factory, *, status="pending", owner=OWNER, due=None):
    async with factory() as session:
        user = User(telegram_id=owner)
        session.add(user)
        await session.flush()
        appointment = Appointment(
            user_id=user.id,
            appointment_date=due or TODAY + timedelta(days=1),
            appointment_time=time(10),
            request_type="no_sketch",
            status=status,
        )
        session.add(appointment)
        await session.flush()
        aid = appointment.id
        await session.commit()
        return aid


async def decide(factory, aid, fence, *, action="confirm", update_id=99):
    command = CriticalCommand(
        BOT, update_id, MASTER, action, "fixed-binding", fence.generation, aid
    )
    async with factory() as session:
        assert await claim(session, command, new_authorized=True) == "new"
        session.info[SESSION_KEY] = command
        result = await AdminAppointmentService(session).decide_appointment(
            actor_telegram_id=MASTER,
            appointment_id=aid,
            action=action,
        )
        assert not session.in_transaction()
        return result


async def snapshot(factory):
    async with factory() as session:
        return list(
            await session.scalars(select(BookingNotice).order_by(BookingNotice.id))
        )


@pytest.mark.anyio
async def test_decision_is_atomic_and_two_workers_deliver_once(store):
    path, factory = store
    aid = await seed(factory)
    leaf = Leaf(path, "pause")
    with WriterFence().hold(path) as fence:
        decision = await decide(factory, aid, fence)
        assert decision.status == "confirmed" and decision.notice_id
        async with factory() as session:
            receipt = await session.get(BookingOperation, (BOT, 99))
            booking = await session.get(Appointment, aid)
            notice = await session.get(BookingNotice, decision.notice_id)
            assert receipt.state == booking.status == "confirmed"
            assert (
                notice.operation_update_id == receipt.update_id
                and notice.state == "needs_notice"
            )
        delivery = NoticeDelivery(factory, leaf, fence)
        sending = asyncio.create_task(
            delivery.dispatch(decision.notice_id, today=TODAY)
        )
        await asyncio.wait_for(leaf.started.wait(), timeout=3)
        assert await delivery.dispatch(decision.notice_id, today=TODAY) == "sending"
        leaf.back.set()
        assert await sending == "api_accepted"
        assert await delivery.drain(today=TODAY) == 0
    [notice] = await snapshot(factory)
    assert notice.message_id == 88 and len(leaf.effects) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("rejected", "failed"),
        ("unknown", "unknown"),
        ("placeholder", "unknown"),
        ("other_ack", "unknown"),
    ],
)
async def test_delivery_non_proof_never_retries_and_review_is_owned(
    store, mode, expected
):
    path, factory = store
    aid = await seed(factory)
    leaf = Leaf(path, mode)
    with WriterFence().hold(path) as fence:
        decision = await decide(factory, aid, fence, action="reject")
        delivery = NoticeDelivery(factory, leaf, fence)
        assert await delivery.dispatch(decision.notice_id, today=TODAY) == expected
        assert await delivery.drain(today=TODAY) == 0
        async with factory() as session:
            assert not await recent_visible_notices(
                session, bot_id=BOT, actor_id=FOREIGN, master=False
            )
            owner = await recent_visible_notices(
                session, bot_id=BOT, actor_id=OWNER, master=False
            )
            master = await recent_visible_notices(
                session, bot_id=BOT, actor_id=MASTER, master=True
            )
            assert owner == master and owner[0].state == expected
            assert not await mark_reviewed(
                session,
                bot_id=BOT,
                actor_id=FOREIGN,
                master=False,
                notice_id=decision.notice_id,
            )
            assert await mark_reviewed(
                session,
                bot_id=BOT,
                actor_id=OWNER,
                master=False,
                notice_id=decision.notice_id,
            )
    [notice] = await snapshot(factory)
    assert notice.state == expected and notice.reviewed_by == OWNER
    assert notice.message_id is None and len(leaf.effects) == 1


@pytest.mark.anyio
async def test_fresh_receipt_after_lost_local_ack_and_privacy(store, monkeypatch):
    path, factory = store
    aid = await seed(factory)
    leaf = Leaf(path)
    original = notice_delivery.finish_notice

    async def forget_commit_response(*args, **kwargs):
        await original(*args, **kwargs)
        raise SQLAlchemyError("synthetic lost local commit ACK")

    monkeypatch.setattr(notice_delivery, "finish_notice", forget_commit_response)
    with WriterFence().hold(path) as fence:
        decision = await decide(factory, aid, fence)
        delivery = NoticeDelivery(factory, leaf, fence)
        other_bot = NoticeDelivery(factory, SimpleNamespace(id=BOT + 1), fence)
        assert (
            await other_bot.dispatch(decision.notice_id, today=TODAY) == "unavailable"
        )
        assert (
            await delivery.dispatch(decision.notice_id, today=TODAY) == "api_accepted"
        )
        assert await delivery.drain(today=TODAY) == 0
    assert len(leaf.effects) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    "event", ["invalid_recipient", "recipient_changed", "role_revoked"]
)
async def test_untrusted_recipient_or_lost_authority_is_never_transmitted(
    store, monkeypatch, event
):
    path, factory = store
    target = -30001 if event == "invalid_recipient" else OWNER
    aid = await seed(factory, owner=target)
    leaf = Leaf(path)
    with WriterFence().hold(path) as fence:
        decision = await decide(factory, aid, fence)
        if event == "recipient_changed":
            async with factory() as session:
                (await session.scalars(select(User))).one().telegram_id = FOREIGN
                await session.commit()
        if event == "role_revoked":
            monkeypatch.setenv("ADMIN_IDS", str(FOREIGN))
        delivery = NoticeDelivery(factory, leaf, fence)
        assert await delivery.dispatch(decision.notice_id, today=TODAY) == "not_sent"
    [notice] = await snapshot(factory)
    assert (
        notice.content is None
        if event == "invalid_recipient"
        else notice.state == "not_sent"
    )
    assert not leaf.effects


@pytest.mark.anyio
async def test_legacy_and_duplicate_reminders_do_not_send(store):
    path, factory = store
    legacy = await seed(factory, status="confirmed", owner=FOREIGN)
    current = await seed(factory, due=TODAY + timedelta(days=1))
    leaf = Leaf(path)
    with WriterFence().hold(path) as fence:
        decision = await decide(factory, current, fence)
        assert (
            await NoticeDelivery(factory, leaf, fence).dispatch(
                decision.notice_id, today=TODAY
            )
            == "api_accepted"
        )
        reminder = ReminderService(factory, leaf, fence)
        assert await reminder.send_tomorrow_reminders(TODAY) == 1
        assert await reminder.send_tomorrow_reminders(TODAY) == 0
    notices = await snapshot(factory)
    assert all(notice.appointment_id != legacy for notice in notices)
    assert [notice.state for notice in notices] == ["api_accepted", "api_accepted"]
    assert len(leaf.effects) == 2 and all(target == OWNER for target, _ in leaf.effects)


@pytest.mark.anyio
async def test_lost_claim_commit_ack_never_calls_transport(store, monkeypatch):
    path, factory = store
    aid = await seed(factory)
    leaf = Leaf(path)
    original = notice_delivery.claim_notice

    async def forget_claim_commit(*args, **kwargs):
        work, state = await original(*args, **kwargs)
        assert work is not None and state == "sending"
        raise SQLAlchemyError("synthetic lost sending claim ACK")

    monkeypatch.setattr(notice_delivery, "claim_notice", forget_claim_commit)
    with WriterFence().hold(path) as fence:
        decision = await decide(factory, aid, fence)
        delivery = NoticeDelivery(factory, leaf, fence)
        assert await delivery.dispatch(decision.notice_id, today=TODAY) == "unknown"
        assert await delivery.drain(today=TODAY) == 0
    [notice] = await snapshot(factory)
    assert notice.state == "unknown" and notice.reason == "claim_uncertain"
    assert not leaf.effects


@pytest.mark.anyio
async def test_reminder_preserves_original_recipient(store):
    path, factory = store
    aid = await seed(factory, due=TODAY + timedelta(days=1))
    leaf = Leaf(path)
    with WriterFence().hold(path) as fence:
        decision = await decide(factory, aid, fence)
        assert (
            await NoticeDelivery(factory, leaf, fence).dispatch(
                decision.notice_id, today=TODAY
            )
            == "api_accepted"
        )
        async with factory() as session:
            (await session.scalars(select(User))).one().telegram_id = FOREIGN
            await session.commit()
        assert (
            await ReminderService(factory, leaf, fence).send_tomorrow_reminders(TODAY)
            == 0
        )
    notice = (await snapshot(factory))[-1]
    assert notice.kind == "reminder" and notice.state == "not_sent"
    assert notice.recipient_id is None and len(leaf.effects) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("committed", "expected"), [(False, "unknown"), (True, "api_accepted")]
)
async def test_cancel_during_local_ack_keeps_only_durable_result(
    store, monkeypatch, committed, expected
):
    path, factory = store
    aid = await seed(factory)
    leaf = Leaf(path)
    started, release = asyncio.Event(), asyncio.Event()
    real = notice_delivery.finish_notice

    async def lost_ack(*args, **kwargs):
        if kwargs["state"] != "api_accepted":
            return await real(*args, **kwargs)
        if committed:
            await real(*args, **kwargs)
        started.set()
        await release.wait()
        raise SQLAlchemyError("synthetic acknowledgement lost")

    monkeypatch.setattr(notice_delivery, "finish_notice", lost_ack)
    with WriterFence().hold(path) as fence:
        decision = await decide(factory, aid, fence)
        worker = asyncio.create_task(
            NoticeDelivery(factory, leaf, fence).dispatch(
                decision.notice_id, today=TODAY
            )
        )
        await asyncio.wait_for(started.wait(), timeout=3)
        worker.cancel()
        await asyncio.sleep(0.01)
        worker.cancel()
        await asyncio.sleep(0.01)
        assert not worker.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await worker
        await stop_notice_supervisor(fence)
    [notice] = await snapshot(factory)
    assert notice.state == expected and notice.message_id == (88 if committed else None)
    assert len(leaf.effects) == 1


@pytest.mark.anyio
async def test_db_lock_retains_owned_proof_and_blocks_admission(store):
    path, factory = store
    a = await seed(factory)
    b = await seed(factory, owner=FOREIGN, due=TODAY + timedelta(days=2))

    class LockedLeaf(Leaf):
        lock = None

        async def send_message(self, chat_id, text):
            response = await super().send_message(chat_id, text)
            self.lock = sqlite3.connect(path, timeout=0)
            self.lock.execute("BEGIN EXCLUSIVE")
            return response

    leaf = LockedLeaf(path)
    with WriterFence().hold(path) as fence:
        first = await decide(factory, a, fence)
        second = await decide(factory, b, fence, update_id=100)
        writer = supervisor_for(fence)
        writer.capacity = 1
        delivery = NoticeDelivery(factory, leaf, fence)
        try:
            assert await delivery.dispatch(first.notice_id, today=TODAY) == "unknown"
            assert len(writer.pending) == 1 and not writer.active
            (key,) = writer.pending
            assert key[:2] == (BOT, first.notice_id)
            await writer.retry_due()
            assert writer.pending[key].delays == 1
            assert (
                await delivery.dispatch(second.notice_id, today=TODAY) == "needs_notice"
            )
            assert len(leaf.effects) == 1 and list(writer.pending) == [key]
        finally:
            if leaf.lock:
                leaf.lock.close()
        await writer.retry_due(force=True)
        assert not writer.pending
        await stop_notice_supervisor(fence)
    first, second = await snapshot(factory)
    assert first.state == "unknown" and second.state == "needs_notice"
    assert (
        first.claim_id == key[2] and second.claim_id is None and len(leaf.effects) == 1
    )


@pytest.mark.anyio
async def test_same_fence_reacquires_new_generation_and_old_claim_is_not_replayed(
    store,
):
    path, factory = store
    aid = await seed(factory)
    fence = WriterFence()

    def rival():
        return subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                (
                    "from pathlib import Path; import sys; from db.writer_fence import WriterFence; "
                    "exec('with WriterFence().hold(Path(sys.argv[1])): pass')"
                ),
                str(path),
            ],
            capture_output=True,
            check=False,
        )

    with fence.hold(path):
        old = fence.generation
        decision = await decide(factory, aid, fence)
        async with factory() as session:
            _, state = await claim_notice(
                session,
                notice_id=decision.notice_id,
                bot_id=BOT,
                fence=fence,
                claim_id="old-claim",
                tomorrow=TODAY + timedelta(days=1),
            )
        assert state == "sending"
        assert rival().returncode != 0
        await stop_notice_supervisor(fence)
        assert rival().returncode != 0
    assert rival().returncode == 0
    with fence.hold(path):
        assert fence.generation != old
        leaf = Leaf(path)
        assert await NoticeDelivery(factory, leaf, fence).drain(today=TODAY) == 0
        assert not leaf.effects
    [notice] = await snapshot(factory)
    assert notice.state == "unknown" and notice.generation == old


@pytest.mark.anyio
@pytest.mark.parametrize("hour", [12, 16])
async def test_reminder_start_after_local_cutoff_and_restart_is_idempotent(
    store, monkeypatch, hour
):
    path, factory = store
    zone = ZoneInfo("America/New_York")
    day = date(2027, 3, 14)  # DST transition day in configured test timezone.
    aid = await seed(factory, due=day + timedelta(days=1))
    leaf = Leaf(path)
    monkeypatch.setattr(reminder_scheduler, "SessionLocal", factory)
    fence = WriterFence()

    def before():
        return datetime.combine(day, time(11, 59), tzinfo=zone)

    def within():
        return datetime.combine(day, time(hour), tzinfo=zone)

    with fence.hold(path):
        decision = await decide(factory, aid, fence)
        assert (
            await NoticeDelivery(factory, leaf, fence).dispatch(
                decision.notice_id, today=day
            )
            == "api_accepted"
        )
        await reminder_scheduler._send_tomorrow_reminders(leaf, fence, clock=before)
        assert len(await snapshot(factory)) == 1
        await stop_notice_supervisor(fence)
    with fence.hold(path):
        await reminder_scheduler._send_tomorrow_reminders(leaf, fence, clock=within)
        await reminder_scheduler._send_tomorrow_reminders(leaf, fence, clock=within)
        await stop_notice_supervisor(fence)
    assert [(n.kind, n.state) for n in await snapshot(factory)] == [
        ("confirmed", "api_accepted"),
        ("reminder", "api_accepted"),
    ]
    assert len(leaf.effects) == 2


@pytest.mark.anyio
async def test_reminder_eligible_subset_before_limit_excludes_legacy_unproven_and_previous_rows(
    store,
):
    path, factory = store
    async with factory() as session:
        owner = User(telegram_id=OWNER)
        session.add(owner)
        await session.flush()
        for index in range(41):
            due = TODAY + timedelta(days=1 if index != 39 else 0)
            appointment = Appointment(
                user_id=owner.id,
                appointment_date=due,
                appointment_time=time(10, index),
                request_type="no_sketch",
                status="cancelled" if index == 38 else "confirmed",
            )
            session.add(appointment)
            await session.flush()
            if index == 36:  # No decision journal: legacy.
                continue
            origin_state = "unknown" if index == 37 else "api_accepted"
            session.add(
                BookingNotice(
                    bot_id=BOT,
                    appointment_id=appointment.id,
                    kind="confirmed",
                    master_id=MASTER,
                    recipient_id=OWNER,
                    content="synthetic",
                    state=origin_state,
                    message_id=100 + index if origin_state == "api_accepted" else None,
                    reviewed_by=MASTER if index == 37 else None,
                    reviewed_at=datetime.now(UTC) if index == 37 else None,
                )
            )
            if (
                index < 36
            ):  # Existing reminders in every possible state before valid tail.
                states = (
                    "needs_notice",
                    "sending",
                    "api_accepted",
                    "failed",
                    "unknown",
                    "not_sent",
                )
                session.add(
                    BookingNotice(
                        bot_id=BOT,
                        appointment_id=appointment.id,
                        kind="reminder",
                        master_id=MASTER,
                        recipient_id=OWNER,
                        content="synthetic",
                        state=states[index % len(states)],
                        message_id=(
                            200 + index
                            if states[index % len(states)] == "api_accepted"
                            else None
                        ),
                    )
                )
            if index == 40:
                last = appointment.id
        await session.commit()

    class TailLeaf(Leaf):
        async def send_message(self, chat_id, text):
            assert chat_id == OWNER and "10:40" in text
            # This scenario deliberately seeds other rows in sending state.
            self.effects.append((chat_id, text))
            return Message.model_validate(
                {
                    "message_id": 88,
                    "date": datetime(2027, 1, 2, tzinfo=UTC),
                    "chat": {"id": chat_id, "type": "private"},
                    "from": {"id": BOT, "is_bot": True, "first_name": "Fixture"},
                }
            )

    leaf = TailLeaf(path)
    with WriterFence().hold(path) as fence:
        assert (
            await ReminderService(factory, leaf, fence).send_tomorrow_reminders(TODAY)
            == 1
        )
        assert (
            await ReminderService(factory, leaf, fence).send_tomorrow_reminders(TODAY)
            == 0
        )
    notices = await snapshot(factory)
    [tail] = [n for n in notices if n.appointment_id == last and n.kind == "reminder"]
    assert tail.state == "api_accepted" and len(leaf.effects) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("change", ["midnight", "cancelled"])
async def test_reminder_rechecks_date_and_status_before_wire(
    store, monkeypatch, change
):
    path, factory = store
    aid = await seed(factory)
    leaf = Leaf(path)
    current = TODAY
    actual_check = notice_delivery.remains_eligible
    with WriterFence().hold(path) as fence:
        decision = await decide(factory, aid, fence)
        assert (
            await NoticeDelivery(factory, leaf, fence).dispatch(
                decision.notice_id, today=TODAY
            )
            == "api_accepted"
        )

        async def change_while_checking(*args, **kwargs):
            nonlocal current
            if change == "cancelled":
                async with factory() as session:
                    (await session.get(Appointment, aid)).status = "cancelled"
                    await session.commit()
            eligible = await actual_check(*args, **kwargs)
            if change == "midnight":  # Clock changes after the last SQL read.
                assert eligible
                current += timedelta(days=1)
            return eligible

        monkeypatch.setattr(notice_delivery, "remains_eligible", change_while_checking)
        reminder = ReminderService(factory, leaf, fence, clock=lambda: current)
        assert await reminder.send_tomorrow_reminders() == 0
        assert await reminder.send_tomorrow_reminders() == 0
    rows = await snapshot(factory)
    assert rows[-1].kind == "reminder" and rows[-1].state == "not_sent"
    assert len(leaf.effects) == 1


@pytest.mark.anyio
async def test_untyped_ack_error_does_not_replace_already_durable_receipt(
    store, monkeypatch
):
    path, factory = store
    aid = await seed(factory)
    leaf = Leaf(path)
    original = notice_delivery.finish_notice

    async def lost_internal_ack(*args, **kwargs):
        stored = await original(*args, **kwargs)
        if kwargs["state"] == "api_accepted":
            raise ValueError("fixture unexpected ACK error")
        return stored

    monkeypatch.setattr(notice_delivery, "finish_notice", lost_internal_ack)
    with WriterFence().hold(path) as fence:
        decision = await decide(factory, aid, fence)
        delivery = NoticeDelivery(factory, leaf, fence)
        with pytest.raises(ValueError, match="fixture unexpected ACK error"):
            await delivery.dispatch(decision.notice_id, today=TODAY)
        assert not supervisor_for(fence).pending
        assert await delivery.drain(today=TODAY) == 0
    [notice] = await snapshot(factory)
    assert notice.state == "api_accepted" and notice.message_id == 88
    assert len(leaf.effects) == 1


@pytest.mark.anyio
async def test_unexpected_error_retains_exact_proof_when_settlement_is_unavailable(
    store, monkeypatch
):
    path, factory = store
    aid = await seed(factory)
    original = notice_delivery.finish_notice

    class Broken(Leaf):
        async def send_message(self, chat_id, text):
            await super().send_message(chat_id, text)
            raise RuntimeError("fixture transport closed unexpectedly")

    async def unavailable(*args, **kwargs):
        raise SQLAlchemyError("fixture local journal unavailable")

    monkeypatch.setattr(notice_delivery, "finish_notice", unavailable)
    leaf = Broken(path)
    with WriterFence().hold(path) as fence:
        decision = await decide(factory, aid, fence)
        delivery = NoticeDelivery(factory, leaf, fence)
        with pytest.raises(RuntimeError, match="fixture transport closed unexpectedly"):
            await delivery.dispatch(decision.notice_id, today=TODAY)
        supervisor = supervisor_for(fence)
        (exact,) = supervisor.pending
        [owned] = await snapshot(factory)
        assert owned.state == "sending" and exact == (BOT, owned.id, owned.claim_id)
        monkeypatch.setattr(notice_delivery, "finish_notice", original)
        await supervisor.retry_due(force=True)
        assert not supervisor.pending
        assert await delivery.drain(today=TODAY) == 0
    [notice] = await snapshot(factory)
    assert notice.state == "unknown" and notice.reason == "attempt_interrupted"
    assert len(leaf.effects) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("crossing", ["before_enqueue", "after_insert"])
async def test_midnight_between_cutoff_and_commit_never_queues_early_or_old_reminders(
    store, monkeypatch, crossing
):
    path, factory = store
    zone = ZoneInfo("America/New_York")
    old_day = date(2027, 3, 14)
    late_day = old_day + timedelta(days=1)
    first_due = await seed(factory, owner=OWNER, due=late_day)
    second_due = await seed(factory, owner=FOREIGN, due=late_day + timedelta(days=1))

    # Every transport target must be an eligible persisted owner; verify fresh
    # SQLite receipts separately, not by implying a fake send was delivered.
    class EitherOwner(Leaf):
        async def send_message(self, chat_id, text):
            assert chat_id in {OWNER, FOREIGN}
            self.effects.append((chat_id, text))
            return Message.model_validate(
                {
                    "message_id": 88,
                    "date": datetime(2027, 3, 14, tzinfo=UTC),
                    "chat": {"id": chat_id, "type": "private"},
                    "from": {"id": BOT, "is_bot": True, "first_name": "Fixture"},
                }
            )

    leaf = EitherOwner(path)
    old_instant = datetime.combine(old_day, time(23, 59, 59), tzinfo=zone)
    midnight = datetime.combine(late_day, time(0), tzinfo=zone)
    current = old_instant
    calls = 0

    def clock():
        nonlocal calls
        calls += 1
        if crossing == "before_enqueue" and calls > 1:
            return midnight
        return current

    original = reminder_service.record_reminder_notice

    async def after_insert(*args, **kwargs):
        nonlocal current
        await original(*args, **kwargs)
        current = midnight

    if crossing == "after_insert":
        monkeypatch.setattr(reminder_service, "record_reminder_notice", after_insert)
    monkeypatch.setattr(reminder_scheduler, "SessionLocal", factory)
    with WriterFence().hold(path) as fence:
        a = await decide(factory, first_due, fence)
        z = await decide(factory, second_due, fence, update_id=101)
        delivery = NoticeDelivery(factory, leaf, fence)
        for notice in (a, z):
            assert (
                await delivery.dispatch(notice.notice_id, today=old_day)
                == "api_accepted"
            )
        await reminder_scheduler._send_tomorrow_reminders(leaf, fence, clock=clock)
        assert [row.kind for row in await snapshot(factory)] == [
            "confirmed",
            "confirmed",
        ]
        assert len(leaf.effects) == 2

        monkeypatch.setattr(reminder_service, "record_reminder_notice", original)
        await reminder_scheduler._send_tomorrow_reminders(
            leaf, fence, clock=lambda: datetime.combine(late_day, time(12), tzinfo=zone)
        )
        await reminder_scheduler._send_tomorrow_reminders(
            leaf,
            fence,
            clock=lambda: datetime.combine(late_day, time(12, 1), tzinfo=zone),
        )
    [reminder] = [row for row in await snapshot(factory) if row.kind == "reminder"]
    assert reminder.appointment_id == second_due and reminder.state == "api_accepted"
    assert len(leaf.effects) == 3 and leaf.effects[-1][0] == FOREIGN


async def prior_reminder(factory, aid, *, origin="accepted"):
    async with factory() as session:
        if origin != "missing":
            accepted = origin in {
                "accepted",
                "other_bot",
                "other_owner",
                "other_master",
                "bad_ack",
            }
            session.add(
                BookingNotice(
                    bot_id=BOT + (origin == "other_bot"),
                    appointment_id=aid,
                    kind="confirmed",
                    master_id=MASTER + (origin == "other_master"),
                    recipient_id=FOREIGN if origin == "other_owner" else OWNER,
                    content="origin fixture",
                    state="api_accepted" if accepted else origin,
                    message_id=(9 if origin != "bad_ack" else 0) if accepted else None,
                    reviewed_by=OWNER if origin == "unknown" else None,
                    reviewed_at=datetime.now(UTC) if origin == "unknown" else None,
                )
            )
        await reminder_service.record_reminder_notice(
            session,
            bot_id=BOT,
            appointment_id=aid,
            master_id=MASTER,
            recipient_id=OWNER,
            content="prior reminder fixture",
        )
        await session.commit()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "origin",
    [
        "missing",
        "unknown",
        "failed",
        "other_bot",
        "other_owner",
        "other_master",
        "bad_ack",
        "accepted",
    ],
)
async def test_scheduler_revalidates_accepted_origin_of_persisted_pending_reminders(
    store,
    monkeypatch,
    origin,
):
    path, factory = store
    aid = await seed(factory, status="confirmed")
    await prior_reminder(factory, aid, origin=origin)
    leaf = Leaf(path)
    monkeypatch.setattr(reminder_scheduler, "SessionLocal", factory)
    monkeypatch.setattr(
        notice_delivery, "current_reminder_window", lambda: (TODAY, True), raising=False
    )
    monkeypatch.setattr(
        notice_delivery, "today_in_bot_timezone", lambda: TODAY, raising=False
    )
    with WriterFence().hold(path) as fence:
        await reminder_scheduler._resume_pending_notices(leaf, fence)
        await reminder_scheduler._resume_pending_notices(leaf, fence)
        await stop_notice_supervisor(fence)
    notices = await snapshot(factory)
    [reminder] = [row for row in notices if row.kind == "reminder"]
    if origin == "accepted":
        assert reminder.state == "api_accepted"
        assert len(leaf.effects) == 1
    else:
        assert reminder.state == "not_sent" and reminder.reason == "origin_unproven"
        assert not leaf.effects
        if origin == "unknown":
            [original] = [row for row in notices if row.kind == "confirmed"]
            assert original.state == "unknown" and original.reviewed_by == OWNER
    async with factory() as session:
        booking = await session.get(Appointment, aid)
        assert booking.reminder_sent == (origin == "accepted")


@pytest.mark.anyio
async def test_prewire_cutoff_rollback_defers_exact_claim_then_sends_once(
    store, monkeypatch
):
    path, factory = store
    aid = await seed(factory, status="confirmed")
    await prior_reminder(factory, aid)
    leaf = Leaf(path)
    opened = True
    monkeypatch.setattr(reminder_scheduler, "SessionLocal", factory)
    monkeypatch.setattr(
        notice_delivery, "current_reminder_window", lambda: (TODAY, opened)
    )
    original = notice_delivery.remains_eligible

    async def clock_rollback(*args, **kwargs):
        nonlocal opened
        valid = await original(*args, **kwargs)
        assert valid
        opened = False
        return valid

    monkeypatch.setattr(notice_delivery, "remains_eligible", clock_rollback)
    with WriterFence().hold(path) as fence:
        await reminder_scheduler._resume_pending_notices(leaf, fence)
        reminder = (await snapshot(factory))[-1]
        assert reminder.state == "needs_notice"
        assert reminder.claim_id is None and reminder.generation is None
        assert not leaf.effects
        await reminder_scheduler._resume_pending_notices(leaf, fence)
        assert not leaf.effects
        opened = True
        monkeypatch.setattr(notice_delivery, "remains_eligible", original)
        await reminder_scheduler._resume_pending_notices(leaf, fence)
        await reminder_scheduler._resume_pending_notices(leaf, fence)
    reminder = (await snapshot(factory))[-1]
    assert reminder.state == "api_accepted" and len(leaf.effects) == 1


@pytest.mark.anyio
async def test_generic_drain_excludes_pending_reminders_before_limit_when_closed(
    store, monkeypatch
):
    path, factory = store
    async with factory() as session:
        owner = User(telegram_id=FOREIGN)
        session.add(owner)
        await session.flush()
        for ordinal in range(20):
            appt = Appointment(
                user_id=owner.id,
                appointment_date=TODAY + timedelta(days=1),
                appointment_time=time(10, ordinal),
                request_type="no_sketch",
                status="confirmed",
            )
            session.add(appt)
            await session.flush()
            await reminder_service.record_reminder_notice(
                session,
                bot_id=BOT,
                appointment_id=appt.id,
                master_id=MASTER,
                recipient_id=FOREIGN,
                content="old waiting synthetic reminder",
            )
        await session.commit()
    valid = await seed(factory)
    leaf = Leaf(path)
    monkeypatch.setattr(reminder_scheduler, "SessionLocal", factory)
    monkeypatch.setattr(
        notice_delivery, "current_reminder_window", lambda: (TODAY, False)
    )
    with WriterFence().hold(path) as fence:
        await decide(factory, valid, fence)
        await reminder_scheduler._resume_pending_notices(leaf, fence)
    records = await snapshot(factory)
    assert len(records) == 21 and len(leaf.effects) == 1
    assert all(
        row.kind == "reminder" and row.state == "needs_notice" for row in records[:20]
    )
    assert records[-1].kind == "confirmed" and records[-1].state == "api_accepted"


@pytest.mark.anyio
async def test_reminder_origin_rechecked_after_committed_claim(store, monkeypatch):
    path, factory = store
    aid = await seed(factory, status="confirmed")
    await prior_reminder(factory, aid)
    leaf = Leaf(path)
    monkeypatch.setattr(reminder_scheduler, "SessionLocal", factory)
    monkeypatch.setattr(
        notice_delivery, "current_reminder_window", lambda: (TODAY, True)
    )
    original = notice_delivery.remains_eligible

    async def lost_origin(*args, **kwargs):
        # Synthetic persisted change after admission but before wire. Neither
        # reviewed-only history nor a different owner is an accepted origin.
        async with factory() as session:
            confirmation = (
                await session.scalars(
                    select(BookingNotice).where(BookingNotice.kind == "confirmed")
                )
            ).one()
            confirmation.state, confirmation.message_id = "unknown", None
            confirmation.reviewed_by, confirmation.reviewed_at = MASTER, datetime.now(
                UTC
            )
            await session.commit()
        return await original(*args, **kwargs)

    monkeypatch.setattr(notice_delivery, "remains_eligible", lost_origin)
    with WriterFence().hold(path) as fence:
        await reminder_scheduler._resume_pending_notices(leaf, fence)
    confirmation, reminder = await snapshot(factory)
    assert confirmation.state == "unknown" and reminder.state == "not_sent"
    assert not leaf.effects

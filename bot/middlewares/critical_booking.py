"""Typed critical booking updates, isolated from the legacy dedup path."""

import hashlib
import hmac
import re

from aiogram.types import CallbackQuery, Message, Update
from sqlalchemy.exc import SQLAlchemyError

from bot.appointment_actions import read_card_action
from bot.middlewares.private_conversation import allowed_callback
from bot.states import AppointmentState
from db.repositories.booking_operations import CriticalCommand, claim
from db.writer_fence import WriterFence
from services.booking_draft import DRAFT_PREFIX, draft_fingerprint, normalize_draft
from utils.config import get_admin_ids_from_env

VERIFY_STATUS = (
    "Исход запроса не подтверждён. Проверьте «Мои заявки»; "
    "не отправляйте его повторно до сверки. Команда сверки: /reconcile_bookings."
)


async def identify(update: Update, bot_id: int, fence: WriterFence, data):
    callback = update.callback_query
    if not callback or not allowed_callback(callback):
        return None
    raw = callback.data or ""
    if len(raw) > 64:
        return None
    if raw.startswith(DRAFT_PREFIX):
        tag = raw[len(DRAFT_PREFIX) :]
        if re.fullmatch(r"[a-f0-9]{48}", tag) is None:
            return None
        context = data.get("state")
        draft = (
            normalize_draft(await context.get_data())
            if context is not None
            and await context.get_state() == AppointmentState.confirming.state
            else None
        )
        actor = callback.from_user.id
        matching = draft is not None and hmac.compare_digest(
            tag, draft_fingerprint(bot_id, actor, draft)
        )
        if matching:
            data["confirmed_booking_draft"] = draft
        return (
            CriticalCommand(
                bot_id, update.update_id, actor, "create", tag, fence.generation
            ),
            callback,
            matching,
        )
    parts = raw.split(":")
    if len(parts) != 4 or parts[0] != "ta1" or parts[1] not in {"c", "r", "x"}:
        return None
    action = {"c": "confirm", "r": "reject", "x": "cancel"}[parts[1]]
    # Revoked administrators cannot obtain either an action or an old outcome.
    if action != "cancel" and callback.from_user.id not in get_admin_ids_from_env():
        return None
    bound = read_card_action(callback)
    return (
        _command(
            bot_id,
            update.update_id,
            callback.from_user.id,
            action,
            raw,
            fence,
            booking_id=bound[1] if bound else None,
        ),
        callback,
        bound is not None,
    )


def _command(
    bot_id, update_id, actor_id, action, raw, fence, *, booking_id=None
) -> CriticalCommand:
    return CriticalCommand(
        bot_id,
        update_id,
        actor_id,
        action,
        hashlib.sha256(raw.encode()).hexdigest(),
        fence.generation,
        booking_id,
    )


async def handle_critical(handler, event, data, session_factory, fence):
    bot = data.get("bot")
    if bot is None:
        return False, None
    found = await identify(event, bot.id, fence, data)
    if found is None:
        return False, None
    command, leaf, authorized = found
    try:
        async with session_factory() as session:
            status = await claim(session, command, new_authorized=authorized)
    except SQLAlchemyError:
        status = "unknown" if authorized else "unavailable"
    if status == "new":
        data["booking_command"] = command
        return True, await handler(event, data)
    if status in {"intent", "legacy_unknown", "unknown"}:
        if isinstance(leaf, Message):
            await leaf.answer(VERIFY_STATUS)
        elif isinstance(leaf, CallbackQuery):
            await leaf.answer(
                "Исход не подтверждён. Проверьте заявку.", show_alert=True
            )
    elif status == "unavailable" and not authorized:
        return False, None
    # Resolved duplicate is a no-op. The persisted state is visible in the card.
    return True, None

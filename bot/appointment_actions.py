"""Authenticated private-card actions, separate from mutable FSM navigation."""

import hmac
import re
import secrets

from aiogram.types import CallbackQuery, Message

# Independent, ephemeral process key; no Telegram credentials are reused.
# Following a restart an old card must be opened again.
_CARD_KEY = secrets.token_bytes(32)
CARD_PREFIX = "ta1"
_RE = re.compile(r"ta1:([crx]):([1-9][0-9]{0,18}):([a-f0-9]{32})")
STALE_CARD = "Откройте нужную заявку заново и нажмите кнопку на её карточке."


def _tag(bot_id: int, actor_id: int, action: str, booking_id: int) -> str:
    payload = f"tattoo-card-v1:{bot_id}:{actor_id}:{action}:{booking_id}".encode()
    return hmac.digest(_CARD_KEY, payload, "sha256")[:16].hex()


def card_action(bot_id: int, actor_id: int, action: str, booking_id: int) -> str:
    if action not in {"c", "r", "x"} or not 0 < booking_id < 2**63:
        raise ValueError("invalid card action")
    return f"{CARD_PREFIX}:{action}:{booking_id}:{_tag(bot_id, actor_id, action, booking_id)}"


def read_card_action(callback: CallbackQuery) -> tuple[str, int] | None:
    message = callback.message
    if (
        not isinstance(message, Message)
        or message.chat.type != "private"
        or message.chat.id != callback.from_user.id
    ):
        return None
    data = callback.data or ""
    if len(data) > 64:
        return None
    match = _RE.fullmatch(data)
    if match is None:
        return None
    action, encoded_id, signature = match.groups()
    booking_id = int(encoded_id)
    if booking_id >= 2**63 or not hmac.compare_digest(
        signature, _tag(callback.bot.id, callback.from_user.id, action, booking_id)
    ):
        return None
    return action, booking_id

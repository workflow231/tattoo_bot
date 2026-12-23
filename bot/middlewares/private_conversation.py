"""One private-conversation boundary before all bot routing."""

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, User

PRIVATE_ONLY = "Откройте личный чат с ботом."


def correct_private_identity(message: Message, actor: User | None) -> bool:
    return (
        actor is not None
        and not actor.is_bot
        and actor.id > 0
        and message.chat.type == "private"
        and message.chat.id == actor.id
        and message.sender_chat is None
        and message.business_connection_id is None
    )


def is_forwarded(message: Message) -> bool:
    return bool(
        message.forward_origin is not None
        or message.is_automatic_forward
        or message.forward_date is not None
        or message.forward_from is not None
        or message.forward_from_chat is not None
        or message.forward_sender_name is not None
    )


def private_message(message: Message, actor: User | None) -> bool:
    return (
        correct_private_identity(message, actor)
        and not is_forwarded(message)
        and message.via_bot is None
    )


def allowed_callback(callback: CallbackQuery) -> bool:
    message = callback.message
    return (
        isinstance(message, Message)
        and message.date.timestamp() > 0
        and callback.inline_message_id is None
        and private_message(message, callback.from_user)
        and message.from_user is not None
        and message.from_user.is_bot
        and message.from_user.id == callback.bot.id
    )


class PrivateConversationMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        if isinstance(event, Message):
            if not private_message(event, event.from_user):
                guidance = (
                    "Прикрепите оригинал изображения в личном чате с ботом."
                    if event.photo
                    and correct_private_identity(event, event.from_user)
                    and is_forwarded(event)
                    else PRIVATE_ONLY
                )
                await event.answer(guidance)
                return None
        elif isinstance(event, CallbackQuery):
            if not allowed_callback(event):
                await event.answer(PRIVATE_ONLY, show_alert=True)
                return None
        else:
            return None
        return await handler(event, data)

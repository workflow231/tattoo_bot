from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramNetworkError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from bot.appointment_actions import STALE_CARD, read_card_action
from bot.keyboards import (
    ADMIN_ALL_APPOINTMENTS_BUTTON,
    ADMIN_APPOINTMENTS_BUTTON,
    ADMIN_APPROVE_APPOINTMENT_BUTTON,
    ADMIN_BACK_TO_APPOINTMENTS_BUTTON,
    ADMIN_CONFIRMED_APPOINTMENTS_BUTTON,
    ADMIN_PENDING_APPOINTMENTS_BUTTON,
    ADMIN_REJECT_APPOINTMENT_BUTTON,
    ADMIN_REJECTED_APPOINTMENTS_BUTTON,
    ADMIN_WRITE_CLIENT_BUTTON,
    APPOINTMENT_LIST_PAGE_SIZE,
    BACK_BUTTON,
    MAIN_MENU_BUTTON,
    NEXT_PAGE_BUTTON,
    PREVIOUS_PAGE_BUTTON,
    build_admin_appointment_card_keyboard,
    build_admin_appointment_filters_keyboard,
    build_admin_appointments_keyboard,
    build_bound_appointment_actions,
    master_menu_kb,
)
from bot.states import AdminAppointmentState
from db.repositories.booking_operations import SESSION_KEY
from db.writer_fence import WriterFence
from services.admin_appointment_service import AdminAppointmentService
from services.notice_delivery import NOTICE_STATUS, NoticeDelivery

router = Router()

ADMIN_FILTER_BUTTONS = {
    ADMIN_PENDING_APPOINTMENTS_BUTTON,
    ADMIN_CONFIRMED_APPOINTMENTS_BUTTON,
    ADMIN_REJECTED_APPOINTMENTS_BUTTON,
    ADMIN_ALL_APPOINTMENTS_BUTTON,
}


@router.message(F.text == ADMIN_APPOINTMENTS_BUTTON)
async def show_admin_appointment_filters(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
):
    await state.clear()

    if not _message_from_admin(session=session, message=message):
        await message.answer("Недостаточно прав.")
        return

    await state.set_state(AdminAppointmentState.choosing_filter)
    await message.answer(
        "Выберите список заявок:",
        reply_markup=build_admin_appointment_filters_keyboard(),
    )


@router.message(AdminAppointmentState.choosing_filter)
async def choose_admin_appointment_filter(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
):
    if await _handle_common_navigation(message=message, state=state):
        return

    if not _message_from_admin(session=session, message=message):
        await state.clear()
        await message.answer("Недостаточно прав.")
        return

    if message.text not in ADMIN_FILTER_BUTTONS:
        await message.answer(
            "Выберите фильтр кнопкой.",
            reply_markup=build_admin_appointment_filters_keyboard(),
        )
        return

    await _send_admin_appointments_list(
        session=session,
        message=message,
        state=state,
        filter_text=message.text,
    )


@router.message(AdminAppointmentState.choosing_appointment)
async def choose_admin_appointment(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
):
    if await _handle_common_navigation(message=message, state=state):
        return

    if not _message_from_admin(session=session, message=message):
        await state.clear()
        await message.answer("Недостаточно прав.")
        return

    if message.text == BACK_BUTTON:
        await state.set_state(AdminAppointmentState.choosing_filter)
        await message.answer(
            "Выберите список заявок:",
            reply_markup=build_admin_appointment_filters_keyboard(),
        )
        return

    data = await state.get_data()
    appointment_buttons: dict[str, int] = data.get("admin_appointment_buttons", {})

    if message.text in {PREVIOUS_PAGE_BUTTON, NEXT_PAGE_BUTTON}:
        filter_text = data.get("admin_appointment_filter")

        if not filter_text:
            await state.set_state(AdminAppointmentState.choosing_filter)
            await message.answer(
                "Выберите список заявок:",
                reply_markup=build_admin_appointment_filters_keyboard(),
            )
            return

        await _send_admin_appointments_list(
            session=session,
            message=message,
            state=state,
            filter_text=filter_text,
            page=_shift_page(
                current_page=int(data.get("admin_appointment_page", 0)),
                step=-1 if message.text == PREVIOUS_PAGE_BUTTON else 1,
                items_count=int(data.get("admin_appointment_count", 0)),
            ),
        )
        return

    appointment_id = appointment_buttons.get(message.text or "")

    if not appointment_id:
        await message.answer("Выберите заявку кнопкой из списка.")
        return

    service = AdminAppointmentService(session=session)
    card_text = await service.get_appointment_card(appointment_id=appointment_id)

    if not card_text:
        await message.answer("Заявка не найдена.")
        return

    await state.update_data(selected_admin_appointment_id=appointment_id)
    await state.set_state(AdminAppointmentState.viewing_appointment)
    await _send_admin_appointment_card(
        message=message,
        service=service,
        appointment_id=int(appointment_id),
        card_text=card_text,
    )


@router.message(AdminAppointmentState.viewing_appointment)
async def view_admin_appointment_action(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
):
    if await _handle_common_navigation(message=message, state=state):
        return

    if not _message_from_admin(session=session, message=message):
        await state.clear()
        await message.answer("Недостаточно прав.")
        return

    if message.text == ADMIN_BACK_TO_APPOINTMENTS_BUTTON:
        data = await state.get_data()
        filter_text = data.get("admin_appointment_filter")

        if not filter_text:
            await state.set_state(AdminAppointmentState.choosing_filter)
            await message.answer(
                "Выберите список заявок:",
                reply_markup=build_admin_appointment_filters_keyboard(),
            )
            return

        await _send_admin_appointments_list(
            session=session,
            message=message,
            state=state,
            filter_text=filter_text,
            page=int(data.get("admin_appointment_page", 0)),
        )
        return

    if message.text == ADMIN_WRITE_CLIENT_BUTTON:
        await _send_client_contact(
            session=session,
            message=message,
            state=state,
        )
        return

    if message.text in {
        ADMIN_APPROVE_APPOINTMENT_BUTTON,
        ADMIN_REJECT_APPOINTMENT_BUTTON,
    }:
        await message.answer(STALE_CARD)
        return

    await message.answer(
        "Выберите действие кнопкой.",
        reply_markup=build_admin_appointment_card_keyboard(),
    )


async def _send_client_contact(
    session: AsyncSession,
    message: Message,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    appointment_id = data.get("selected_admin_appointment_id")

    if not appointment_id:
        await message.answer("Заявка не выбрана.")
        return

    service = AdminAppointmentService(session=session)
    contact_text = await service.get_client_contact_text(appointment_id=appointment_id)

    if not contact_text:
        await message.answer("Заявка не найдена.")
        return

    await session.rollback()
    await message.answer(
        contact_text,
        reply_markup=build_admin_appointment_card_keyboard(),
    )


@router.callback_query(F.data.regexp(r"^ta1:[cr]:"))
async def decide_bound_appointment(
    callback: CallbackQuery,
    session: AsyncSession,
    writer_fence: WriterFence,
) -> None:
    binding = read_card_action(callback)
    if binding is None:
        await callback.answer(STALE_CARD, show_alert=True)
        return
    if SESSION_KEY not in session.info:
        await callback.answer(
            "Действие не подтверждено. Проверьте заявку.", show_alert=True
        )
        return
    action, appointment_id = binding
    result = await AdminAppointmentService(session=session).decide_appointment(
        actor_telegram_id=callback.from_user.id,
        appointment_id=appointment_id,
        action="confirm" if action == "c" else "reject",
    )
    admin_message = result.admin_message
    if result.notice_id is not None and session.bind is not None:
        delivery = NoticeDelivery(
            async_sessionmaker(session.bind), callback.bot, writer_fence
        )
        state = await delivery.dispatch(result.notice_id)
        admin_message += "\n\n" + NOTICE_STATUS.get(state, NOTICE_STATUS["unknown"])
    elif result.status == "reconciled":
        admin_message += "\n\nСтатус уведомления: /reconcile_bookings."
    await callback.message.answer(admin_message)
    await callback.answer()


async def _send_admin_appointment_card(
    message: Message,
    service: AdminAppointmentService,
    appointment_id: int,
    card_text: str,
) -> None:
    photo_file_id = await service.get_client_sketch_photo_file_id(
        appointment_id=appointment_id,
    )
    if service.session.in_transaction():
        await service.session.rollback()

    await message.answer(
        card_text,
        reply_markup=build_admin_appointment_card_keyboard(),
    )
    await message.answer(
        f"Заявка #{appointment_id}: решение",
        reply_markup=build_bound_appointment_actions(
            bot_id=message.bot.id,
            actor_id=message.from_user.id,
            appointment_id=appointment_id,
            master=True,
        ),
    )
    if photo_file_id:
        try:
            await message.answer_photo(
                photo=photo_file_id,
                caption=f"Заявка #{appointment_id}: эскиз клиента",
                reply_markup=build_admin_appointment_card_keyboard(),
            )
        except (TelegramAPIError, TelegramNetworkError):
            await message.answer(
                "Фото эскиза клиента сейчас недоступно.",
                reply_markup=build_admin_appointment_card_keyboard(),
            )


async def _send_admin_appointments_list(
    session: AsyncSession,
    message: Message,
    state: FSMContext,
    filter_text: str,
    page: int = 0,
) -> None:
    service = AdminAppointmentService(session=session)
    appointments = await service.list_appointments_by_filter(filter_text=filter_text)

    await session.rollback()
    await state.update_data(admin_appointment_filter=filter_text)

    if not appointments:
        await state.set_state(AdminAppointmentState.choosing_filter)
        await message.answer(
            "Заявок по этому фильтру нет.",
            reply_markup=build_admin_appointment_filters_keyboard(),
        )
        return

    page = _normalize_page(page=page, items_count=len(appointments))
    page_appointments = _get_page_items(appointments, page=page)
    appointment_buttons = {
        f"Открыть #{appointment.id}": appointment.id
        for appointment in page_appointments
    }

    await state.update_data(
        admin_appointment_buttons=appointment_buttons,
        admin_appointment_page=page,
        admin_appointment_count=len(appointments),
    )
    await state.set_state(AdminAppointmentState.choosing_appointment)
    await message.answer(
        service.build_admin_list_title(filter_text)
        + "\n\n"
        + _build_paginated_list_text(
            items=[appointment.text for appointment in page_appointments],
            page=page,
            items_count=len(appointments),
        ),
        reply_markup=build_admin_appointments_keyboard(appointments, page=page),
    )


async def _handle_common_navigation(
    message: Message,
    state: FSMContext,
) -> bool:
    if message.text == MAIN_MENU_BUTTON:
        await state.clear()
        await message.answer("Главное меню", reply_markup=master_menu_kb)
        return True

    return False


def _message_from_admin(session: AsyncSession, message: Message) -> bool:
    if (
        not message.from_user
        or message.chat.type != "private"
        or message.chat.id != message.from_user.id
    ):
        return False

    service = AdminAppointmentService(session=session)
    return service.is_admin(telegram_id=message.from_user.id)


def _get_page_items(items, page: int):
    start = page * APPOINTMENT_LIST_PAGE_SIZE
    return items[start : start + APPOINTMENT_LIST_PAGE_SIZE]


def _normalize_page(page: int, items_count: int) -> int:
    last_page = max((items_count - 1) // APPOINTMENT_LIST_PAGE_SIZE, 0)
    return min(max(page, 0), last_page)


def _shift_page(current_page: int, step: int, items_count: int) -> int:
    return _normalize_page(page=current_page + step, items_count=items_count)


def _build_paginated_list_text(
    items: list[str],
    page: int,
    items_count: int,
) -> str:
    last_page = max((items_count - 1) // APPOINTMENT_LIST_PAGE_SIZE, 0)

    if last_page == 0:
        return "\n".join(items)

    return f"Страница {page + 1} из {last_page + 1}\n" + "\n".join(items)

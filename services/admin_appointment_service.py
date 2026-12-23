from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import Appointment
from db.repositories.appointment_repo import (
    find_appointment_by_id,
    find_appointment_by_status,
    is_busy_slot_conflict,
    list_appointments,
    transition_pending_appointment,
)
from db.repositories.booking_notices import record_decision_notice
from db.repositories.booking_operations import (
    SESSION_KEY,
    OperationLost,
    acquire_operation,
    commit_outcome,
    fresh_owned_outcome,
    outcome_text,
)
from services.appointment_service import DATE_FORMAT, TIME_FORMAT, AppointmentService
from services.client_text_service import ClientTextService
from utils.config import get_admin_ids_from_env

ADMIN_STATUS_FILTERS = {
    "Ждут подтверждения": "pending",
    "Подтверждённые": "confirmed",
    "Отклонённые": "rejected",
}

ALL_APPOINTMENTS_FILTER = "Все заявки"


@dataclass(frozen=True)
class AdminAppointmentListItem:
    id: int
    text: str


@dataclass(frozen=True)
class AdminAppointmentActionResult:
    status: str
    admin_message: str
    client_chat_id: int | None = None
    client_message: str | None = None
    notice_id: int | None = None


class AdminAppointmentService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.appointment_formatter = AppointmentService(session=session)

    def is_admin(self, telegram_id: int) -> bool:
        return telegram_id in get_admin_ids_from_env()

    async def list_appointments_by_filter(
        self,
        filter_text: str,
    ) -> list[AdminAppointmentListItem]:
        status = ADMIN_STATUS_FILTERS.get(filter_text)

        if filter_text == ALL_APPOINTMENTS_FILTER:
            appointments = await list_appointments(session=self.session)
        elif status:
            appointments = await find_appointment_by_status(
                session=self.session,
                status=status,
            )
        else:
            appointments = []

        return [
            AdminAppointmentListItem(
                id=appointment.id,
                text=self.build_admin_list_item_text(appointment),
            )
            for appointment in appointments
        ]

    async def get_appointment_card(self, appointment_id: int) -> str | None:
        appointment = await find_appointment_by_id(
            session=self.session,
            appointment_id=appointment_id,
        )

        if not appointment:
            return None

        return self.build_admin_card_text(appointment)

    async def get_client_contact_text(self, appointment_id: int) -> str | None:
        appointment = await find_appointment_by_id(
            session=self.session,
            appointment_id=appointment_id,
        )

        if not appointment:
            return None

        return self.build_client_contact_text(appointment)

    async def get_client_sketch_photo_file_id(
        self,
        appointment_id: int,
    ) -> str | None:
        appointment = await find_appointment_by_id(
            session=self.session,
            appointment_id=appointment_id,
        )

        if not appointment:
            return None

        return appointment.client_sketch_photo_file_id

    async def decide_appointment(
        self,
        *,
        actor_telegram_id: int,
        appointment_id: int,
        action: str,
    ) -> AdminAppointmentActionResult:
        unavailable = AdminAppointmentActionResult(
            "unavailable", "Действие недоступно. Откройте нужную заявку заново."
        )
        unknown = AdminAppointmentActionResult(
            "unknown", "Исход действия не подтверждён. Проверьте статус заявки."
        )
        if action not in {"confirm", "reject"} or not self.is_admin(actor_telegram_id):
            return unavailable

        target = "confirmed" if action == "confirm" else "rejected"
        try:
            command = await acquire_operation(
                self.session,
                actor_id=actor_telegram_id,
                action=action,
                booking_id=appointment_id,
            )
            if command is None:
                changed = await transition_pending_appointment(
                    self.session, appointment_id, target
                )
            else:
                try:
                    async with self.session.begin_nested():
                        changed = await transition_pending_appointment(
                            self.session, appointment_id, target
                        )
                except IntegrityError as error:
                    if not is_busy_slot_conflict(error):
                        raise
                    await commit_outcome(self.session, command, "slot_busy")
                    return AdminAppointmentActionResult(
                        "slot_busy",
                        "Этот слот уже занят другой подтверждённой заявкой.",
                    )
            if not changed:
                if command is None:
                    await self.session.rollback()
                appointment = await find_appointment_by_id(self.session, appointment_id)
                if command is not None:
                    await commit_outcome(
                        self.session, command, "stale" if appointment else "unavailable"
                    )
                if appointment is None:
                    return unavailable
                current = self.appointment_formatter.format_status(appointment.status)
                return AdminAppointmentActionResult(
                    "stale", f"Действие не выполнено. Текущий статус: {current}."
                )

            # Materialize notification fields without holding a transaction over I/O.
            appointment = await find_appointment_by_id(self.session, appointment_id)
            if appointment is None:
                return unknown
            chat_id = self._get_client_chat_id(appointment)
            content = (
                self.build_confirmed_client_message(appointment)
                if target == "confirmed"
                else self.build_rejected_client_message()
            )
            notice_id = (
                await record_decision_notice(
                    self.session,
                    command=command,
                    appointment_id=appointment_id,
                    kind=target,
                    recipient_id=chat_id,
                    content=content,
                )
                if command
                else None
            )
            await commit_outcome(self.session, command, target, appointment_id)
            return AdminAppointmentActionResult(
                target,
                (
                    "Заявка подтверждена."
                    if target == "confirmed"
                    else "Заявка отклонена."
                ),
                chat_id,
                content,
                notice_id,
            )
        except IntegrityError as error:
            if is_busy_slot_conflict(error):
                return AdminAppointmentActionResult(
                    "slot_busy", "Этот слот уже занят другой подтверждённой заявкой."
                )
            return unknown
        except (SQLAlchemyError, OperationLost):
            await self.session.rollback()
            outcome = await fresh_owned_outcome(
                self.session, self.session.info.get(SESSION_KEY)
            )
            if outcome:
                return AdminAppointmentActionResult("reconciled", outcome_text(outcome))
            return unknown
        finally:
            # Failed or stale reads must not keep locks over Telegram calls.
            if self.session.in_transaction():
                await self.session.rollback()

    def build_admin_list_title(self, filter_text: str) -> str:
        if filter_text == "Ждут подтверждения":
            return "Заявки ждут подтверждения:"

        return f"{filter_text}:"

    def build_admin_list_item_text(self, appointment: Appointment) -> str:
        username = self._format_username(appointment)

        return (
            f"#{appointment.id} — {username} — "
            f"{appointment.appointment_date.strftime(DATE_FORMAT)} "
            f"{appointment.appointment_time.strftime(TIME_FORMAT)} — "
            f"{self.appointment_formatter.format_status(appointment.status)}"
        )

    def build_admin_card_text(self, appointment: Appointment) -> str:
        username = self._format_username(appointment)
        telegram_id = appointment.user.telegram_id if appointment.user else "Не указан"
        sketch_name = self.appointment_formatter.get_appointment_sketch_name(
            appointment
        )
        comment = appointment.client_comment or "Не указан"

        return (
            f"Заявка #{appointment.id}\n\n"
            f"Клиент: {username}\n"
            f"Telegram ID: {telegram_id}\n\n"
            f"Эскиз: {sketch_name}\n"
            f"Дата: {appointment.appointment_date.strftime(DATE_FORMAT)}\n"
            f"Время: {appointment.appointment_time.strftime(TIME_FORMAT)}\n"
            f"Статус: {self.appointment_formatter.format_status(appointment.status)}\n\n"
            f"Комментарий:\n{comment}"
        )

    def build_confirmed_client_message(self, appointment: Appointment) -> str:
        sketch_name = self.appointment_formatter.get_appointment_sketch_name(
            appointment
        )

        return ClientTextService().appointment_confirmed(
            appointment_date=appointment.appointment_date.strftime(DATE_FORMAT),
            appointment_time=appointment.appointment_time.strftime(TIME_FORMAT),
            sketch_name=sketch_name,
        )

    def build_rejected_client_message(self) -> str:
        return ClientTextService().appointment_rejected()

    def build_client_contact_text(self, appointment: Appointment) -> str:
        if not appointment.user:
            return "Клиент не найден."

        username = appointment.user.username
        telegram_id = appointment.user.telegram_id

        if username:
            return (
                f"Контакт клиента по заявке #{appointment.id}:\n\n"
                f"@{username}\n"
                f"Telegram ID: {telegram_id}"
            )

        return (
            f"Контакт клиента по заявке #{appointment.id}:\n\n"
            f"Username не указан.\n"
            f"Telegram ID: {telegram_id}"
        )

    def _get_client_chat_id(self, appointment: Appointment) -> int | None:
        telegram_id = appointment.user.telegram_id if appointment.user else None
        if type(telegram_id) is int and telegram_id > 0:
            return telegram_id
        return None

    def _format_username(self, appointment: Appointment) -> str:
        if not appointment.user:
            return "Не указан"

        if appointment.user.username:
            return f"@{appointment.user.username}"

        return str(appointment.user.telegram_id)

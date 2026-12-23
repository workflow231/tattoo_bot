from __future__ import annotations

from datetime import date, datetime, time

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.session import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)

    telegram_id: Mapped[int] = mapped_column(
        BigInteger,
        unique=True,
        index=True,
        nullable=False,
    )

    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        nullable=False,
    )

    appointments: Mapped[list["Appointment"]] = relationship(
        back_populates="user",
    )


class ProcessedUpdate(Base):
    __tablename__ = "processed_updates"

    update_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        nullable=False,
    )


class BookingOperation(Base):
    __tablename__ = "booking_operations"
    __table_args__ = (Index("ix_booking_operations_actor", "bot_id", "actor_id"),)

    bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    update_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    actor_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    action: Mapped[str] = mapped_column(String(12), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    generation: Mapped[str] = mapped_column(String(32), nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    appointment_id: Mapped[int | None] = mapped_column(ForeignKey("appointments.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )


class BookingNotice(Base):
    __tablename__ = "booking_notices"
    __table_args__ = (
        UniqueConstraint(
            "bot_id", "appointment_id", "kind", name="uq_booking_notice_semantic"
        ),
        ForeignKeyConstraint(
            ("bot_id", "operation_update_id"),
            ("booking_operations.bot_id", "booking_operations.update_id"),
        ),
        CheckConstraint(
            "kind IN ('confirmed','rejected','reminder')", name="ck_booking_notice_kind"
        ),
        CheckConstraint(
            "state IN ('needs_notice','sending','api_accepted','failed','unknown','not_sent')",
            name="ck_booking_notice_state",
        ),
        Index("ix_booking_notice_state", "bot_id", "state", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    appointment_id: Mapped[int] = mapped_column(
        ForeignKey("appointments.id"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(12), nullable=False)
    operation_update_id: Mapped[int | None] = mapped_column(BigInteger)
    master_id: Mapped[int | None] = mapped_column(BigInteger)
    recipient_id: Mapped[int | None] = mapped_column(BigInteger)
    content: Mapped[str | None] = mapped_column(String(4096))
    state: Mapped[str] = mapped_column(String(12), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(24))
    generation: Mapped[str | None] = mapped_column(String(32))
    claim_id: Mapped[str | None] = mapped_column(String(32))
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    reviewed_by: Mapped[int | None] = mapped_column(BigInteger)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )


class Style(Base):
    __tablename__ = "styles"

    id: Mapped[int] = mapped_column(primary_key=True)

    name: Mapped[str] = mapped_column(
        String(100),
        unique=True,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        nullable=False,
    )

    sketches: Mapped[list["Sketch"]] = relationship(
        back_populates="style",
    )


class Sketch(Base):
    __tablename__ = "sketches"

    id: Mapped[int] = mapped_column(primary_key=True)

    style_id: Mapped[int] = mapped_column(
        ForeignKey("styles.id"),
        index=True,
        nullable=False,
    )

    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # None = договорная цена
    price: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Telegram photo file_id
    photo_file_id: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # available / reserved / hidden
    status: Mapped[str] = mapped_column(
        String(30),
        default="available",
        nullable=False,
    )

    views: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    style: Mapped["Style"] = relationship(
        back_populates="sketches",
    )

    appointments: Mapped[list["Appointment"]] = relationship(
        back_populates="sketch",
    )


class Appointment(Base):
    __tablename__ = "appointments"

    id: Mapped[int] = mapped_column(primary_key=True)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        index=True,
        nullable=False,
    )

    sketch_id: Mapped[int | None] = mapped_column(
        ForeignKey("sketches.id"),
        index=True,
        nullable=True,
    )

    appointment_date: Mapped[date] = mapped_column(
        Date,
        index=True,
        nullable=False,
    )

    appointment_time: Mapped[time] = mapped_column(
        Time,
        nullable=False,
    )

    # pending / confirmed / rejected / cancelled
    status: Mapped[str] = mapped_column(
        String(30),
        default="pending",
        index=True,
        nullable=False,
    )

    # catalog_sketch / custom_sketch / no_sketch
    request_type: Mapped[str] = mapped_column(
        String(30),
        default="catalog_sketch",
        nullable=False,
    )

    client_sketch_photo_file_id: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    client_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    admin_comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    reminder_sent: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    user: Mapped["User"] = relationship(
        back_populates="appointments",
    )

    sketch: Mapped["Sketch"] = relationship(
        back_populates="appointments",
    )


class ScheduleException(Base):
    __tablename__ = "schedule_exceptions"

    id: Mapped[int] = mapped_column(primary_key=True)

    date: Mapped[date] = mapped_column(
        Date,
        index=True,
        nullable=False,
    )

    # None, если весь день выходной
    time_slot: Mapped[time | None] = mapped_column(
        Time,
        nullable=True,
    )

    # day_off / blocked_slot
    type: Mapped[str] = mapped_column(
        String(30),
        index=True,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        nullable=False,
    )


class WeeklyDayOff(Base):
    __tablename__ = "weekly_day_offs"

    id: Mapped[int] = mapped_column(primary_key=True)

    # 0 = Monday, 6 = Sunday
    weekday: Mapped[int] = mapped_column(
        Integer,
        unique=True,
        index=True,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class WeeklyWorkingHours(Base):
    __tablename__ = "weekly_working_hours"

    id: Mapped[int] = mapped_column(primary_key=True)

    # 0 = Monday, 6 = Sunday
    weekday: Mapped[int] = mapped_column(
        Integer,
        unique=True,
        index=True,
        nullable=False,
    )

    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    slot_step_minutes: Mapped[int] = mapped_column(Integer, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class TemporaryWorkingHours(Base):
    __tablename__ = "temporary_working_hours"

    id: Mapped[int] = mapped_column(primary_key=True)

    date: Mapped[date] = mapped_column(
        Date,
        unique=True,
        index=True,
        nullable=False,
    )

    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    slot_step_minutes: Mapped[int] = mapped_column(Integer, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

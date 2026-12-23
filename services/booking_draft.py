"""Immutable booking draft and process-scoped confirmation tag."""

import hmac
import json
import re
import secrets
from dataclasses import dataclass
from datetime import date, time

_DRAFT_KEY = secrets.token_bytes(32)
DRAFT_PREFIX = "tb1:"
_DRAFT_ID = re.compile(r"[a-f0-9]{32}")


def new_booking_draft_id() -> str:
    return secrets.token_hex(16)


@dataclass(frozen=True)
class AppointmentDraft:
    sketch_id: int | None
    appointment_date: date
    appointment_time: time
    comment: str | None
    request_type: str = "catalog_sketch"
    client_sketch_photo_file_id: str | None = None
    draft_id: str | None = None


def normalize_draft(data: dict) -> AppointmentDraft | None:
    draft_id = data.get("booking_draft_id")
    if not isinstance(draft_id, str) or _DRAFT_ID.fullmatch(draft_id) is None:
        return None
    try:
        day = date.fromisoformat(data["appointment_date"])
        hour = time.fromisoformat(data["appointment_time"])
    except (ValueError, KeyError, TypeError):
        return None
    if hour.tzinfo is not None or hour.second or hour.microsecond:
        return None
    kind = data.get("appointment_request_type", "catalog_sketch")
    if not isinstance(kind, str) or kind not in {
        "catalog_sketch",
        "custom_sketch",
        "no_sketch",
    }:
        return None
    sketch_id = data.get("sketch_id") if kind == "catalog_sketch" else None
    if kind == "catalog_sketch" and (type(sketch_id) is not int or sketch_id <= 0):
        return None
    comment = data.get("appointment_comment")
    photo = data.get("client_sketch_photo_file_id") if kind == "custom_sketch" else None
    if comment is not None and (not isinstance(comment, str) or len(comment) > 4096):
        return None
    if kind == "custom_sketch" and (
        not isinstance(photo, str) or not photo or len(photo) > 255
    ):
        return None
    return AppointmentDraft(sketch_id, day, hour, comment, kind, photo, draft_id)


def draft_fingerprint(bot_id: int, actor_id: int, draft: AppointmentDraft) -> str:
    fields = (
        "tattoo-booking-v2",
        bot_id,
        actor_id,
        draft.draft_id,
        draft.sketch_id,
        draft.appointment_date.isoformat(),
        draft.appointment_time.isoformat(),
        draft.comment,
        draft.request_type,
        draft.client_sketch_photo_file_id,
    )
    return hmac.digest(
        _DRAFT_KEY, json.dumps(fields, ensure_ascii=False).encode(), "sha256"
    )[:24].hex()

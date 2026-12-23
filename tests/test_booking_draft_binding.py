from dataclasses import replace
from datetime import time

from services.booking_draft import draft_fingerprint, normalize_draft


def test_normalized_draft_binding_covers_actor_bot_time_and_photo():
    source = {
        "booking_draft_id": "a" * 32,
        "appointment_date": "2027-01-03",
        "appointment_time": "10:00",
        "appointment_request_type": "custom_sketch",
        "client_sketch_photo_file_id": "fixture-original",
        "appointment_comment": "fixture-comment",
    }
    draft = normalize_draft(source)
    assert draft
    identifier = draft_fingerprint(100, 200, draft)
    assert identifier == draft_fingerprint(
        100, 200, normalize_draft({**source, "ignored_state_field": True})
    )
    assert identifier != draft_fingerprint(101, 200, draft)
    assert identifier != draft_fingerprint(100, 201, draft)
    assert identifier != draft_fingerprint(100, 200, replace(draft, draft_id="b" * 32))
    assert normalize_draft({**source, "booking_draft_id": None}) is None
    assert normalize_draft({**source, "booking_draft_id": "not-a-draft-id"}) is None
    assert identifier != draft_fingerprint(
        100, 200, replace(draft, appointment_time=time(11))
    )
    assert identifier != draft_fingerprint(
        100, 200, replace(draft, client_sketch_photo_file_id="fixture-different")
    )
    assert identifier != draft_fingerprint(
        100, 200, replace(draft, comment="fixture-new")
    )
    assert normalize_draft({**source, "appointment_request_type": []}) is None
    assert normalize_draft({**source, "client_sketch_photo_file_id": None}) is None

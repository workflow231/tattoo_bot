"""Fail-closed pytest evidence for the approved offline CI baseline."""

from collections import Counter
import hashlib
import json
import os
from pathlib import Path

import pytest

# Frozen from the independently passed 9b6baf1 baseline, not collected from
# the candidate being tested. Inventory changes require separate review.
EXPECTED = tuple(
    """tests/test_admin_appointment_service.py::test_admin_card_formats_custom_sketch_request
tests/test_admin_appointment_service.py::test_decision_rechecks_admin_role_before_mutation
tests/test_admin_calendar_service.py::test_add_blocked_slot_rejects_time_outside_working_hours
tests/test_admin_calendar_service.py::test_add_blocked_slot_uses_working_hours_slots
tests/test_admin_calendar_service.py::test_build_weeks_adds_appointment_counts
tests/test_admin_calendar_service.py::test_build_weeks_marks_blocked_slot_days
tests/test_admin_calendar_service.py::test_build_weeks_marks_day_offs
tests/test_admin_calendar_service.py::test_build_weeks_starts_on_monday_without_padding
tests/test_admin_calendar_service.py::test_day_text_includes_working_hours_rule
tests/test_admin_calendar_service.py::test_format_weekday_name
tests/test_admin_calendar_service.py::test_iter_month_weeks_returns_dates_without_neighbor_month_days
tests/test_admin_calendar_service.py::test_remove_blocked_slot_allows_valid_time_outside_current_schedule
tests/test_admin_calendar_service.py::test_shift_month_handles_year_boundaries
tests/test_admin_sketch_service.py::test_admin_sketch_service_builds_summary
tests/test_admin_sketch_service.py::test_admin_sketch_service_card_hides_photo_file_id
tests/test_admin_sketch_service.py::test_admin_sketch_service_parses_fields
tests/test_admin_sketch_service.py::test_admin_sketch_service_summary_hides_photo_file_id
tests/test_admin_sketch_service.py::test_delete_sketch_rejects_sketch_with_appointments
tests/test_admin_sketch_service.py::test_delete_style_rejects_style_with_sketch_appointments
tests/test_admin_sketch_service.py::test_delete_style_removes_linked_sketches
tests/test_admin_sketch_service.py::test_rename_style_rejects_duplicate_name
tests/test_appointment_decision_reliability.py::test_card_binding_preserves_original_booking_and_actor
tests/test_appointment_decision_reliability.py::test_two_independent_decisions_cannot_overwrite[first0-second0-confirmed]
tests/test_appointment_decision_reliability.py::test_two_independent_decisions_cannot_overwrite[first1-second1-rejected]
tests/test_appointment_decision_reliability.py::test_two_independent_decisions_cannot_overwrite[first2-second2-confirmed]
tests/test_appointment_decision_reliability.py::test_two_independent_decisions_cannot_overwrite[first3-second3-cancelled]
tests/test_appointment_list_pagination.py::test_admin_appointments_list_shows_first_page_only
tests/test_appointment_list_pagination.py::test_admin_appointments_list_shows_second_page
tests/test_appointment_list_pagination.py::test_client_appointments_list_shows_first_page_only
tests/test_appointment_list_pagination.py::test_client_appointments_list_shows_second_page
tests/test_appointment_slot_blocking.py::test_appointment_sketch_name_formats_request_types
tests/test_appointment_slot_blocking.py::test_available_times_exclude_pending_and_confirmed_slots
tests/test_appointment_slot_blocking.py::test_client_calendar_month_uses_monday_weeks_without_padding
tests/test_appointment_slot_blocking.py::test_create_pending_appointment_gets_or_creates_missing_user
tests/test_appointment_slot_blocking.py::test_create_pending_appointment_handles_busy_slot_race
tests/test_appointment_slot_blocking.py::test_create_pending_custom_sketch_requires_photo
tests/test_appointment_slot_blocking.py::test_create_pending_no_sketch_appointment_does_not_require_sketch
tests/test_booking_draft_binding.py::test_normalized_draft_binding_covers_actor_bot_time_and_photo
tests/test_booking_draft_dispatcher.py::test_old_equal_booking_draft_does_not_create_new_booking
tests/test_booking_flow.py::test_booking_back_returns_admin_keyboard
tests/test_booking_flow.py::test_booking_main_menu_returns_admin_keyboard
tests/test_booking_flow.py::test_choose_sketch_opens_existing_catalog
tests/test_booking_flow.py::test_confirm_appointment_creation_creates_all_request_types[catalog_sketch-7-None]
tests/test_booking_flow.py::test_confirm_appointment_creation_creates_all_request_types[custom_sketch-None-photo]
tests/test_booking_flow.py::test_confirm_appointment_creation_creates_all_request_types[no_sketch-None-None]
tests/test_booking_flow.py::test_custom_sketch_photo_starts_appointment_date_selection
tests/test_booking_flow.py::test_custom_sketch_rejects_non_photo
tests/test_booking_flow.py::test_no_sketch_booking_starts_appointment_date_selection
tests/test_booking_flow.py::test_show_booking_menu_enters_booking_state
tests/test_booking_notice_journal.py::test_cancel_during_local_ack_keeps_only_durable_result[False-unknown]
tests/test_booking_notice_journal.py::test_cancel_during_local_ack_keeps_only_durable_result[True-api_accepted]
tests/test_booking_notice_journal.py::test_db_lock_retains_owned_proof_and_blocks_admission
tests/test_booking_notice_journal.py::test_decision_is_atomic_and_two_workers_deliver_once
tests/test_booking_notice_journal.py::test_delivery_non_proof_never_retries_and_review_is_owned[other_ack-unknown]
tests/test_booking_notice_journal.py::test_delivery_non_proof_never_retries_and_review_is_owned[placeholder-unknown]
tests/test_booking_notice_journal.py::test_delivery_non_proof_never_retries_and_review_is_owned[rejected-failed]
tests/test_booking_notice_journal.py::test_delivery_non_proof_never_retries_and_review_is_owned[unknown-unknown]
tests/test_booking_notice_journal.py::test_fresh_receipt_after_lost_local_ack_and_privacy
tests/test_booking_notice_journal.py::test_generic_drain_excludes_pending_reminders_before_limit_when_closed
tests/test_booking_notice_journal.py::test_legacy_and_duplicate_reminders_do_not_send
tests/test_booking_notice_journal.py::test_lost_claim_commit_ack_never_calls_transport
tests/test_booking_notice_journal.py::test_midnight_between_cutoff_and_commit_never_queues_early_or_old_reminders[after_insert]
tests/test_booking_notice_journal.py::test_midnight_between_cutoff_and_commit_never_queues_early_or_old_reminders[before_enqueue]
tests/test_booking_notice_journal.py::test_prewire_cutoff_rollback_defers_exact_claim_then_sends_once
tests/test_booking_notice_journal.py::test_reminder_eligible_subset_before_limit_excludes_legacy_unproven_and_previous_rows
tests/test_booking_notice_journal.py::test_reminder_origin_rechecked_after_committed_claim
tests/test_booking_notice_journal.py::test_reminder_preserves_original_recipient
tests/test_booking_notice_journal.py::test_reminder_rechecks_date_and_status_before_wire[cancelled]
tests/test_booking_notice_journal.py::test_reminder_rechecks_date_and_status_before_wire[midnight]
tests/test_booking_notice_journal.py::test_reminder_start_after_local_cutoff_and_restart_is_idempotent[12]
tests/test_booking_notice_journal.py::test_reminder_start_after_local_cutoff_and_restart_is_idempotent[16]
tests/test_booking_notice_journal.py::test_same_fence_reacquires_new_generation_and_old_claim_is_not_replayed
tests/test_booking_notice_journal.py::test_scheduler_revalidates_accepted_origin_of_persisted_pending_reminders[accepted]
tests/test_booking_notice_journal.py::test_scheduler_revalidates_accepted_origin_of_persisted_pending_reminders[bad_ack]
tests/test_booking_notice_journal.py::test_scheduler_revalidates_accepted_origin_of_persisted_pending_reminders[failed]
tests/test_booking_notice_journal.py::test_scheduler_revalidates_accepted_origin_of_persisted_pending_reminders[missing]
tests/test_booking_notice_journal.py::test_scheduler_revalidates_accepted_origin_of_persisted_pending_reminders[other_bot]
tests/test_booking_notice_journal.py::test_scheduler_revalidates_accepted_origin_of_persisted_pending_reminders[other_master]
tests/test_booking_notice_journal.py::test_scheduler_revalidates_accepted_origin_of_persisted_pending_reminders[other_owner]
tests/test_booking_notice_journal.py::test_scheduler_revalidates_accepted_origin_of_persisted_pending_reminders[unknown]
tests/test_booking_notice_journal.py::test_unexpected_error_retains_exact_proof_when_settlement_is_unavailable
tests/test_booking_notice_journal.py::test_untrusted_recipient_or_lost_authority_is_never_transmitted[invalid_recipient]
tests/test_booking_notice_journal.py::test_untrusted_recipient_or_lost_authority_is_never_transmitted[recipient_changed]
tests/test_booking_notice_journal.py::test_untrusted_recipient_or_lost_authority_is_never_transmitted[role_revoked]
tests/test_booking_notice_journal.py::test_untyped_ack_error_does_not_replace_already_durable_receipt
tests/test_booking_operation_receipt.py::test_booking_and_receipt_share_the_commit
tests/test_calendar_callback_parsing.py::test_admin_calendar_rejects_invalid_appointment_id_callback
tests/test_calendar_callback_parsing.py::test_admin_calendar_rejects_invalid_day_callback
tests/test_calendar_callback_parsing.py::test_admin_calendar_rejects_invalid_month_callback
tests/test_calendar_callback_parsing.py::test_admin_calendar_rejects_malformed_appointment_callback
tests/test_calendar_callback_parsing.py::test_client_calendar_rejects_invalid_day_callback
tests/test_calendar_callback_parsing.py::test_client_calendar_rejects_invalid_month_callback
tests/test_calendar_callback_parsing.py::test_client_calendar_rejects_malformed_month_callback
tests/test_catalog_pagination_keyboard.py::test_admin_sketch_actions_keyboard_shows_management_buttons
tests/test_catalog_pagination_keyboard.py::test_admin_sketch_edit_fields_keyboard_shows_editable_fields
tests/test_catalog_pagination_keyboard.py::test_booking_menu_shows_request_type_actions
tests/test_catalog_pagination_keyboard.py::test_custom_sketch_menu_shows_photo_action
tests/test_catalog_pagination_keyboard.py::test_duplicate_sketch_buttons_are_unique_on_same_page
tests/test_catalog_pagination_keyboard.py::test_duplicate_sketch_buttons_map_to_stable_sketch_ids
tests/test_catalog_pagination_keyboard.py::test_main_menus_show_booking_entry
tests/test_catalog_pagination_keyboard.py::test_master_menu_does_not_show_chat_with_master
tests/test_catalog_pagination_keyboard.py::test_master_menu_shows_sketches_section_instead_of_direct_add_button
tests/test_catalog_pagination_keyboard.py::test_sketch_card_does_not_show_leave_comment_button
tests/test_catalog_pagination_keyboard.py::test_sketches_keyboard_paginates_after_ten_items
tests/test_catalog_pagination_keyboard.py::test_styles_keyboard_paginates_after_ten_items
tests/test_catalog_pagination_keyboard.py::test_styles_keyboard_second_page_has_previous_button
tests/test_client_text_service.py::test_client_text_config_has_all_default_keys
tests/test_client_text_service.py::test_client_text_service_falls_back_on_positional_placeholder
tests/test_client_text_service.py::test_client_text_service_falls_back_on_too_long_rendered_text
tests/test_client_text_service.py::test_client_text_service_falls_back_on_too_long_text
tests/test_client_text_service.py::test_client_text_service_falls_back_on_unknown_placeholder
tests/test_client_text_service.py::test_client_text_service_formats_dynamic_client_messages
tests/test_client_text_service.py::test_client_text_service_formats_generic_template
tests/test_client_text_service.py::test_client_text_service_formats_master_contact
tests/test_client_text_service.py::test_client_text_service_limits_too_long_fallback_render
tests/test_client_text_service.py::test_client_text_service_supports_config_overrides
tests/test_client_text_service.py::test_client_text_service_uses_defaults
tests/test_master_contact_service.py::test_master_contact_text_handles_missing_value
tests/test_master_contact_service.py::test_master_contact_text_uses_env_value
tests/test_migrate_script.py::test_accepts_known_busy_index_sql_with_formatted_quoted_identifiers
tests/test_migrate_script.py::test_alembic_upgrade_creates_missing_db_parent_directory
tests/test_migrate_script.py::test_alembic_upgrade_handles_existing_legacy_tables
tests/test_migrate_script.py::test_baseline_legacy_sqlite_connection_creates_alembic_version
tests/test_migrate_script.py::test_baseline_legacy_sqlite_connection_stamps_request_type_revision
tests/test_migrate_script.py::test_detects_appointment_request_type_revision
tests/test_migrate_script.py::test_detects_busy_slot_revision
tests/test_migrate_script.py::test_detects_confirmed_slot_revision
tests/test_migrate_script.py::test_detects_initial_revision_for_legacy_base_schema
tests/test_migrate_script.py::test_detects_processed_updates_revision
tests/test_migrate_script.py::test_detects_weekly_day_offs_revision
tests/test_migrate_script.py::test_detects_working_hours_revision
tests/test_migrate_script.py::test_does_not_stamp_versionless_late_schema_without_exact_busy_index[corrupt]
tests/test_migrate_script.py::test_does_not_stamp_versionless_late_schema_without_exact_busy_index[missing]
tests/test_migrate_script.py::test_does_not_stamp_versionless_late_schema_without_exact_busy_index[space]
tests/test_migrate_script.py::test_does_not_stamp_versionless_late_schema_without_exact_busy_index[uppercase]
tests/test_migrate_script.py::test_ensure_sqlite_parent_dir_creates_nested_directory
tests/test_migrate_script.py::test_request_type_columns_do_not_skip_processed_updates_revision
tests/test_migrate_script.py::test_unknown_schema_is_not_stamped
tests/test_private_conversation.py::test_t11_private_entry_before_queries_output_and_state
tests/test_quality_setup.py::test_quality_gate_is_configured
tests/test_reminder_scheduler.py::test_seconds_until_next_run_converts_aware_datetime_to_bot_timezone
tests/test_reminder_scheduler.py::test_seconds_until_next_run_uses_today_before_noon
tests/test_reminder_scheduler.py::test_seconds_until_next_run_uses_tomorrow_after_noon
tests/test_security_config.py::test_get_int_env_rejects_non_integer
tests/test_security_config.py::test_get_required_env_raises_without_value
tests/test_security_config.py::test_get_required_env_returns_value
tests/test_security_config.py::test_main_runs_migrations_before_reading_config
tests/test_security_config.py::test_sql_echo_accepts_explicit_truthy_values
tests/test_security_config.py::test_sql_echo_is_disabled_by_default
tests/test_security_config.py::test_timezone_name_uses_default_for_empty_env
tests/test_security_config.py::test_user_service_admin_ids_parse_list_and_ignore_invalid_values
tests/test_security_config.py::test_webhook_path_defaults_to_webhook
tests/test_security_config.py::test_webhook_path_must_start_with_slash
tests/test_sketch_catalog_service.py::test_get_sketch_by_id_does_not_increment_missing_sketch
tests/test_sketch_catalog_service.py::test_get_sketch_by_id_does_not_increment_unavailable_sketch
tests/test_sketch_catalog_service.py::test_get_sketch_by_id_increments_views
tests/test_sqlite_foreign_keys.py::test_sqlite_foreign_keys_are_enabled_on_connect
tests/test_stale_fsm_navigation.py::test_global_main_menu_clears_state_and_shows_client_menu
tests/test_stale_fsm_navigation.py::test_stale_back_button_returns_admin_to_main_menu
tests/test_stale_fsm_navigation.py::test_stale_context_button_reports_expired_session
tests/test_start_handler.py::test_start_uses_admin_ids_for_menu_even_if_db_flag_is_false
tests/test_start_handler.py::test_start_uses_client_menu_when_admin_removed_from_env
tests/test_telegram_photo_fallbacks.py::test_admin_appointment_card_falls_back_when_client_photo_is_invalid
tests/test_telegram_photo_fallbacks.py::test_admin_calendar_card_falls_back_when_client_photo_is_invalid
tests/test_telegram_photo_fallbacks.py::test_media_group_falls_back_without_file_ids
tests/test_telegram_photo_fallbacks.py::test_selected_sketch_card_falls_back_when_photo_is_invalid
tests/test_timezone_config.py::test_bot_timezone_falls_back_when_env_is_invalid
tests/test_timezone_config.py::test_reminders_use_bot_timezone_today
tests/test_timezone_config.py::test_today_in_bot_timezone_uses_configured_timezone_boundary
tests/test_update_idempotency.py::test_update_idempotency_releases_claim_on_error
tests/test_update_idempotency.py::test_update_idempotency_skips_duplicate_update
tests/test_user_repo.py::test_get_or_create_user_handles_parallel_create_race
tests/test_user_repo.py::test_get_or_create_user_updates_existing_username
tests/test_working_hours_service.py::test_add_weekly_day_off_removes_weekly_working_hours
tests/test_working_hours_service.py::test_build_draft_rejects_invalid_interval
tests/test_working_hours_service.py::test_build_draft_rejects_step_outside_interval
tests/test_working_hours_service.py::test_build_time_texts_includes_end_time
tests/test_working_hours_service.py::test_get_day_rule_text_reports_closed_without_working_hours
tests/test_working_hours_service.py::test_get_rules_text_lists_all_rule_types
tests/test_working_hours_service.py::test_get_time_texts_for_date_returns_empty_without_working_hours
tests/test_working_hours_service.py::test_parse_weekday
tests/test_working_hours_service.py::test_remove_temporary_working_hours_handles_missing_rule
tests/test_working_hours_service.py::test_remove_weekly_working_hours_returns_success_text
tests/test_working_hours_service.py::test_set_weekly_working_hours_removes_weekly_day_off""".splitlines()
)
INVENTORY_HASH = "a77bd09c5589e3b50a0e2efcb4d5cc7550c2223da06c88f70fa46c20476aa068"
REQUIRED_BACKEND = "asyncio"
PHASES = ("setup", "call", "teardown")


@pytest.fixture(scope="module")
def anyio_backend():
    return REQUIRED_BACKEND


def pytest_addoption(parser):
    parser.addoption("--ci-result", action="store")


class QualityEvidence:
    def __init__(self, path):
        self.path = path
        self.phases = Counter()
        self.deselected = False
        self.unexpected_outcome = False

    def pytest_deselected(self, items):
        self.deselected |= bool(items)

    def pytest_collection_finish(self, session):
        actual = tuple(sorted(item.nodeid for item in session.items))
        if self.deselected or actual != EXPECTED:
            raise pytest.UsageError("CI test inventory mismatch or deselection")
        if any(item.get_closest_marker("xfail") for item in session.items):
            raise pytest.UsageError("CI does not allow expected failures")

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_call(self, item):
        if (
            item.get_closest_marker("anyio")
            and item.funcargs.get("anyio_backend") != REQUIRED_BACKEND
        ):
            pytest.fail("CI async backend must be asyncio, without a fallback")

    def pytest_runtest_logreport(self, report):
        self.phases[report.nodeid, report.when] += 1
        if not report.passed or hasattr(report, "wasxfail"):
            self.unexpected_outcome = True

    def pytest_sessionfinish(self, session, exitstatus):
        if exitstatus != pytest.ExitCode.OK:
            return
        expected = Counter((nodeid, phase) for nodeid in EXPECTED for phase in PHASES)
        if self.deselected or self.unexpected_outcome or self.phases != expected:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
            return
        receipt = {
            "backend": REQUIRED_BACKEND,
            "count": len(EXPECTED),
            "inventory_sha256": INVENTORY_HASH,
            "pytest": pytest.__version__,
        }
        try:
            with self.path.open("x", encoding="utf-8") as output:
                json.dump(receipt, output, sort_keys=True)
        except OSError:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_configure(config):
    if pytest.__version__ != "9.1.1":
        raise pytest.UsageError("unexpected pytest version for the locked CI evidence")
    digest = hashlib.sha256(("\n".join(EXPECTED) + "\n").encode()).hexdigest()
    if len(EXPECTED) != 184 or len(set(EXPECTED)) != 184 or digest != INVENTORY_HASH:
        raise pytest.UsageError("invalid pinned CI test inventory")
    supplied = config.getoption("--ci-result")
    root_value = os.environ.get("TATTOO_CI_SCRATCH")
    if not supplied or not root_value:
        raise pytest.UsageError("CI evidence requires an explicit disposable scratch")
    root = Path(root_value)
    path = Path(supplied)
    if (
        not root.is_absolute()
        or not root.is_dir()
        or root.resolve() != root
        or root.stat().st_uid != os.geteuid()
        or path != root / "test-receipt.json"
        or path.exists()
        or path.is_symlink()
    ):
        raise pytest.UsageError("unsafe or existing CI evidence path")
    config.pluginmanager.register(QualityEvidence(path), "tattoo-ci-evidence")

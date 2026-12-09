# Python test → Rust test map

Every Python test that pins agent behaviour gets a Rust counterpart or a
fixture case (PLAN.md section 7.1). Each slice updates the rows it covers, so
reviewers can see the coverage per slice. Status: `done` (counterpart exists
and passes), `pending` (planned in the named slice), `n/a` (not agent
behaviour, with the reason), `removed` (transition tooling, retired with the
Python fallback).

Fixtures live in `agent-rs/fixtures/`. Until 2026-10-25 they were generated
by `fixtures/generate.py` and `tests/unit/test_agent_rs_fixtures.py` failed
when a committed fixture no longer matched the Python code. Both were removed
with the Python fallback on 2026-10-25 (see git history); the fixtures are
Rust-owned test data since. This map is the record of the port.

## S1 — foundations

| Python behaviour / test | Rust counterpart | Status |
| --- | --- | --- |
| `json.loads` (str and bytes incl. `detect_encoding`), `json.dumps` (storage, `_bounded_actual`, OpsGate block, httpx `json=`), `repr(float)`, `format(x, "g")`, `round`, `int()`, `float()`, rich comparison, truthiness, `_json_kind`, `repr(str)`, `repr(bytes)`, `str.strip`, `len` | `nyxmon-core/src/pyjson/tests.rs` against `fixtures/pyjson.json` | done |
| `test_collector_recovery.py::test_check_batch_size_configuration_is_bounded` | `env.json` scenarios `check_batch_size` (`nyxmon-core/src/env/tests.rs`) | done |
| `test_shutdown_claims.py::test_shutdown_grace_configuration` | `env.json` scenarios `shutdown_grace_seconds` | done |
| `processing_lease_seconds` (default, invalid, clamp to 30, warn once) | `env.json` scenarios `processing_lease_seconds` | done |
| `test_notification_delivery_retry.py::test_delivery_retry_is_off_by_default`, `::test_invalid_retry_values_warn_once_and_use_the_default` | `env.json` scenarios `delivery_retry_seconds` | done |
| `global_consecutive_failures`, `global_reminder_seconds` incl. the deprecated `NYXMON_NOTIFY_REPEAT_FAILURES` warning | `env.json` scenarios `global_*` | done |
| `_notify_immediate_cooldown_seconds` | `env.json` scenarios `notify_immediate_cooldown_seconds` | done |
| `test_site_connectivity_observer.py::test_from_env_defaults`, `::test_from_env_reads_every_knob`, `::test_from_env_empty_target_list_marks_a_path_unobserved`, `::test_from_env_invalid_values_warn_once_and_use_the_default` | `env.json` scenarios `site_config`; `env/tests.rs::default_site_config_matches_documented_defaults` | done |
| `AsyncTelegramNotifier.__init__` environment (`TELEGRAM_*`, `OPSGATE_*`, `_parse_positive_int`, `_parse_bool`) | `env.json` scenarios `notifier_config` | done |
| `domain/models.py` `Check.schedule_next_check`, `NotificationState.cleared/with_streak_reset/from_row` | `nyxmon-core/src/model.rs` tests | done |
| `test_mail_tls_verify.py::test_imap_verify_false_uses_unverified_context_and_warns`, `::test_smtp_verify_false_uses_unverified_context_and_warns` (warning text, unverified context) | `nyxmon-checks/src/tls/tests.rs::mail_config_warns_only_without_verification`, `::unverified_config_accepts_any_chain_and_name` | done (executor wiring: SMTP and IMAP done in S7) |
| `ssl` `server_hostname` IDNA encoding (`str.encode("idna")`) | `tls/tests.rs::idna_encoding_matches_python` against `fixtures/idna.json` | done |
| `test_mail_tls_verify.py::*_verifies_certificate_by_default` | `tls/tests.rs::verifying_config_*` (verification itself); executor wiring in S7 | done / pending S7 |

## S3 — alerting core

All in `nyxmon-core/src/alerting_tests.rs` unless noted; the fixtures are
built by `fixtures/gen_alerting.py`.

| Python behaviour / test | Rust counterpart | Status |
| --- | --- | --- |
| `notification_policy.py:resolve_notification_policy` (per-check overrides, `warning_*` preference, bool/float/out-of-range rejection, warn once per `(check_id, key)`, non-object policy and data); `test_notification_reminders.py::test_per_check_policy_overrides_threshold_and_reminder`, `::test_malformed_per_check_policy_falls_back_to_global_default`, `::test_warning_results_use_the_warning_reminder_cadence` (policy part) | `policy_matches_fixture` against `policy.json` (warning text intentionally shows type names, not raw values: D-23; warn-once keys are FIFO-bounded: D-24, `log::tests`) | done |
| `handlers.py:_should_notify_check_result`: every branch of PLAN.md 5.3 (OK clear, force, `collector_internal`, suppression streak reset, holds incl. exhaustion and `held_since` re-arm, observe-mode annotation, delivery retry, immediate cooldown, threshold and reminder); decision parts of `test_notification_dampening.py`, `test_notification_reminders.py`, `test_notification_delivery_retry.py`, `test_notification_suppression.py::test_suppressed_result_breaks_failure_notification_streak`, `::test_a_suppressed_sample_does_not_re_arm_the_hold_budget`, `::test_a_hold_still_wins_over_a_due_delivery_retry` | `decision_matches_python` against `decision.json`; the generator fails unless the corpus executes every line of the Python function | done (handler loop, persistence and send: S9) |
| `site_dependency.py:resolve_site_dependency`, `SiteDependency.path_names`; `test_site_dependency.py` (all) | `site_dependency_matches_python` against `site_dependency.json` | done |
| `site_connectivity.py:warn_unobserved_requirements`; `test_site_connectivity_holds.py::test_a_requirement_on_an_unobserved_path_never_holds_and_warns_once` (warning part) | `site_dependency_matches_python` (`unobserved`) | done (startup wiring: S11, done) |
| `SiteConnectivitySnapshot` `hold_reason`, `observed_reason`, `dependency_recovered`, `dependency_usable` (any-of groups, unobserved members, watermarks, stale snapshot, claim 0); snapshot parts of `test_site_connectivity_holds.py` | `site_snapshot_matches_python` against `site_snapshot.json` | done (observer runtime: S4/S11) |
| `notification_suppression.py` `_lookup`, `_rule_matches`, `_finite_seconds`, `_int_or_none`, `_timeout_seconds`, `_build_auth`, `notification_suppression_details` with a stubbed fetch; `test_notification_suppression.py` rule/freshness tests (`test_suppression_active_*`, `test_stale_payload_never_suppresses`, `test_suppression_fails_open_*`, `test_hostile_freshness_values_fail_open_without_raising`, `test_active_if_rule_*`, `test_suppression_ignores_malformed_active_if`, `test_suppression_clamps_timeout`) | `suppression_rules_match_python` against `suppression_rules.json`; `list_indexes_accept_ascii_digits_only`, `suppression_ignores_a_non_object_data_column` (D-11) | done (fetch: S5; handler merge: S9) |
| `repr()`/`str()` of JSON values in warnings and suppression details | `suppression_rules_match_python` (`value_text`) | done |
| `collector.py:estimated_check_runtime_seconds`; `test_collector_recovery.py::test_runtime_estimate_*` | `lease_estimate_matches_python` against `lease.json`; one `timeout` per `dns_servers` entry: `alerting_tests.rs::dns_estimate_counts_every_listed_server` | done (lease wiring: S10) |
| `interface.py` `carry_delivery_markers`, `with_delivery_intent`, `without_delivery_markers` | `delivery_markers_match_python` against `incident_payloads.json` (`delivery_markers`) | done (store use: S2; `_merge_stale_batch_payload` and the incident messages: S10) |

## S4 — site observer core

All in `nyxmon-core/src/site/replay_tests.rs` against `fixtures/site_replay/*.json`
(built by `fixtures/gen_site.py`), unless noted. Each step compares the store,
scheduler and notifier call sequence with the payload bytes, the log lines,
the probed targets, the snapshot and the raised exception.

| Python behaviour / test | Rust counterpart | Status |
| --- | --- | --- |
| `test_site_connectivity_observer.py::test_single_failing_target_never_takes_a_path_down`, `::test_failing_needs_two_rounds_before_down`, `::test_failing_returns_to_up_without_an_incident`, `::test_three_minute_reconnect_is_silent`, `::test_a_raising_probe_counts_as_a_failed_target` | `state_machine.json` | done |
| `::test_a_failed_round_at_the_release_boundary_keeps_the_incident`, `::test_flap_during_grace_keeps_the_incident_and_needs_a_clean_grace`, `::test_ipv4_only_site_holds_internet_checks_end_to_end` (observer part) | `state_machine.json` | done |
| `::test_summary_threshold_boundary`, `::test_long_outage_alerts_once_intent_first_and_retires_on_recovery`, `::test_delivered_ongoing_alert_is_not_repeated_before_the_reminder`, `::test_reminder_follows_the_reminder_interval`, `::test_retired_alert_is_not_retried_when_a_path_flaps_back`, `::test_a_retired_alert_still_allows_a_new_attempt_after_the_reminder`, `::test_ipv6_only_outage_alerts_over_ipv4_and_summarises`, `::test_defective_observer_still_reports_itself`, `::test_a_raising_notifier_counts_as_undelivered` | `ongoing.json` | done |
| `::test_summary_is_retried_and_appended_only_once`, `::test_second_outage_while_a_summary_is_pending_reports_both`, `::test_a_summary_backlog_drains_in_size_bounded_batches`, `::test_a_failed_batch_does_not_touch_the_records_it_did_not_cover`, `::test_an_appended_record_does_not_shorten_the_retry_bound`, `::test_a_single_oversized_summary_record_is_truncated_not_dropped`, `::test_summary_records_the_number_of_held_checks`; character-budget batching | `summaries.json`; bounded oldest-prefix selection: `observer.rs::tests::summary_batch_selects_only_the_oldest_capped_prefix` | done |
| `::test_restart_during_an_outage_restores_state_and_the_attempt`, `::test_restart_during_grace_honours_the_persisted_release`, `::test_restart_after_close_continues_the_recheck`, `::test_restart_after_a_long_disable_drops_the_stale_outage`, `::test_restart_after_every_single_write_is_consistent`, `::test_a_failed_restore_never_writes_over_the_persisted_lifecycle`, `::test_an_absent_row_counts_as_restored` | `restarts.json`; malformed persisted payloads in `restore_payloads.json` | done |
| `::test_store_failures_do_not_stop_the_state_machine`, `::test_a_failed_intent_write_prevents_the_send`, `::test_the_site_incident_never_claims_an_alert`; a vanished row is recreated | `store_failures.json` | done |
| `::test_recheck_reads_the_in_flight_count_before_the_held_set`, `::test_recheck_stays_pending_while_a_pre_release_claim_is_in_flight`, `::test_recheck_skips_checks_blocked_by_another_requirement`, `::test_recheck_filters_disabled_and_already_due_checks`, `::test_a_failed_reschedule_is_retried_next_round`, `::test_observe_mode_does_not_reschedule_anything`, `::test_off_mode_does_nothing`, `::test_resolve_site_dependency_accepts_a_held_row` | `recheck.json` (completion log after the confirming write, D-26); Rust-only: `replay_tests.rs::recheck_completion_is_logged_only_after_durable_write` | done |
| `::test_observer_reports_its_unobserved_paths`; `build_payload` lists observed paths only | `replay_tests.rs::off_mode_observer_has_unobserved_paths_only_without_targets` | done |
| `_iso`, `_duration`, `_as_int` | `render.rs` unit tests and every replay message | done |
| `::test_run_restores_then_loops_until_stopped`, `::test_run_logs_and_continues_when_a_round_raises`, `::test_run_returns_immediately_when_the_feature_is_off`, `::test_default_probe_runner_reports_a_refused_connection`, `::test_held_checks_are_counted_without_the_blocking_portal`, `::test_lifecycle_against_the_real_in_memory_store` | see the S11 section | done (S11) |
| `::test_a_scheduler_without_the_async_counter_still_works` | — | n/a (the Rust store has one async `count_held_checks`; there is no blocking portal) |

## S2 — store

Rust tests live in `crates/nyxmon-store/tests/` (databases built from
`fixtures/schema/schema.sql`) unless noted.

| Python behaviour / test | Rust counterpart | Status |
| --- | --- | --- |
| `test_sqlite_repo.py::test_data_round_trip_via_repository`, `::test_data_round_trip_via_list_due_checks`, `::test_data_handles_empty_dict`, `::test_row_to_check_parses_json_data`, `::test_row_to_check_handles_null_data`, `::test_django_created_row_data_flow` | `checks.rs::claim_returns_every_column_and_stamps_the_claim`, `::data_column_decoding` (incl. D-8/D-11) | done |
| `test_sqlite_repo.py::test_reclaims_only_expired_processing_leases`, `::test_claim_completion_and_expiry_lifecycle`, `::test_due_check_claims_are_bounded`, `::test_stale_reclaims_are_oldest_first_and_bounded` | `checks.rs::reclaims_only_expired_processing_leases`, `::reclaim_without_candidates_writes_nothing`, `::claim_completion_and_expiry_lifecycle`, `::due_check_claims_are_bounded_and_ordered`, `::stale_reclaims_are_oldest_first_and_bounded` | done |
| `release_claims_async` (`test_shutdown_claims.py` store parts) | `checks.rs::release_returns_only_this_process_claims`, `::release_ignores_claims_without_a_timestamp` | done (collector side: S9) |
| `test_sqlite_repo.py::test_check_upsert_preserves_fk_children`, `::test_public_persist_accepts_uri_and_multiple_results`, `::test_row_to_check_handles_missing_data_column`, `::test_ensure_schema_adds_data_column` | — | n/a (check upserts, `file:` URIs and `_ensure_schema` DDL are not ported, PLAN.md 2.2/D-5) |
| `test_site_connectivity_persistence.py::test_acknowledgement_is_fenced_by_the_attempt_sequence`, `::test_acknowledgement_after_an_ok_cleared_the_row_changes_nothing`, `::test_sqlite_acknowledgement_is_reachable_through_the_sync_port` | `checks.rs::acknowledgement_is_fenced_by_the_attempt_sequence`, `::acknowledgement_after_an_ok_cleared_the_row_changes_nothing` | done |
| `test_site_connectivity_persistence.py::test_list_held_checks_joins_state_and_check`, `::test_sqlite_count_held_checks_is_reachable_through_the_sync_port`, `::test_reschedule_*`, `::test_counts_only_processing_claims_older_than_the_epoch` | `checks.rs::list_held_checks_joins_state_and_check`, `::reschedule_touches_only_idle_enabled_and_later_checks`, `::counts_only_processing_claims_older_than_the_epoch` | done |
| `test_site_connectivity_persistence.py::test_worker_upgrades_*`, `::test_the_upgrade_does_not_claim_a_streak_adoption`, `::test_state_reads_tolerate_a_five_column_row` | `schema.rs::deliberately_old_schema_is_reported_precisely` (Rust refuses old schemas instead) | n/a (D-5) |
| `test_sqlite_repo.py::test_result_and_notification_state_are_atomic`, `::test_state_write_failure_rolls_back_result_and_check`, `::test_stale_notification_state_is_rejected_atomically`, `::test_conflict_is_detected_on_reminder_timestamps_alone`, `::test_reminder_timestamps_round_trip_through_persist`, `::test_notification_state_is_deleted_with_its_check` | `persist.rs` (same names), `::unchanged_transition_writes_no_state_row`, `::result_row_matches_python_storage`, `::nan_in_result_data_fails_json_valid_and_rolls_back` | done |
| `test_sqlite_repo.py::test_late_completion_cannot_release_newer_claim`, `::test_late_completion_cannot_override_reclaimed_idle_backoff`, `::test_result_only_persistence_never_mutates_anchor_check`, `::test_disabled_claim_is_released_without_late_reenable`, `::test_late_completion_does_not_resurrect_deleted_check`, `::test_reclaimed_result_does_not_resurrect_deleted_check` | `persist.rs` (same names), `::result_only_persistence_for_a_deleted_check_is_dropped` | done |
| `test_site_connectivity_persistence.py::test_all_eight_fields_round_trip_through_persist`, `::test_stale_expectation_on_a_new_field_still_conflicts` | `persist.rs` (same names) | done |
| `test_site_connectivity_persistence.py::test_hold_marker_*`, `::test_a_stale_completion_marks_nothing`, `::test_a_deleted_check_marks_nothing` | `persist.rs` (same names) | done |
| `test_site_connectivity_persistence.py::test_sqlite_open_collector_incident_is_silent`, `::test_sqlite_claim_records_delivery_intent`, `::test_delivery_intent_is_committed_with_the_claim` | `incidents.rs::open_collector_incident_is_silent`, `::claim_records_delivery_intent_and_markers_are_carried`, `::delivery_intent_is_committed_with_the_claim` | done |
| `test_collector_incident_store.py::test_sqlite_collector_incident_lifecycle`, `::test_collector_incident_dedup_survives_a_restart` | `incidents.rs::collector_incident_lifecycle`, `::collector_incident_dedup_survives_a_restart`, `::reminder_interval_is_at_least_one_second`, `::undecodable_payloads_read_as_empty` | done |
| `test_collector_incident_delivery_ack.py::test_acknowledgement_clears_only_the_delivery_markers`, `::test_acknowledgement_is_fenced_by_the_attempt`, `::test_sqlite_ack_cannot_lose_a_claim_granted_while_it_runs` | `incidents.rs` (first two, `::acknowledgement_compares_with_python_equality`); `src/incidents.rs::tests::acknowledgement_cannot_lose_a_claim_granted_while_it_runs` | done |
| `sqlite_repo_test.py::test_delete_old_results_async`, `::…_with_custom_retention`, `::…_with_batch_size`, `::…_sync_wrapper`, `::test_cutoff_is_utc_on_non_utc_host`; `cleaner_test.py` session parts | `cleaner.rs` (the cutoff is computed by SQLite, no host clock involved) | done (cleaner loop: S9) |
| Agent lock (PLAN.md 3.6, D-10): `cli.py:start_agent` | `tests/unit/test_agent_lock.py`; `agent_lock.rs` (Rust↔Rust and Rust↔Python processes) | done (binary wiring: S9) |
| Busy timeout / `BEGIN IMMEDIATE` against another writer (PLAN.md 3.3, 7.1) | `concurrency.rs` | done |
| Schema verification, `--check-schema` core (PLAN.md 2.2) | `schema.rs`; `tests/unit/test_agent_rs_schema_contract.py` (Python drift + simulated migrations) | done (CLI flag: S9) |

## S8 — notifiers

Fixtures `telegram.json` (MarkdownV2 helpers, the alert text with the OpsGate
stubbed, and whole `async_notify_check_failed` calls replayed against
`httpx.MockTransport`) and `opsgate.json` (sanitizer, prompt, task_ref, ticket
payload as httpx encodes it, expiry incl. overflow), nonce and clock injected.
Rust: `nyxmon-notify/src/tests/` (`fixtures.rs` pure parts, `http.rs` the
scenarios against a local fake Telegram/OpsGate server).

| Python behaviour / test | Rust counterpart | Status |
| --- | --- | --- |
| `test_telegram_markdown_escape.py::test_escape_markdown_v2_*`, `::test_markdown_v2_to_plain_text_restores_the_source_text` | `telegram.json` `escape`/`plain_text`/`link_url`/`truncate` (`fixtures.rs::markdown_helpers_match_python`) | done |
| `test_telegram_markdown_escape.py::test_long_alert_fields_are_truncated`, `::test_alert_with_backslashes_is_valid_markdown_v2` | `telegram.json` `messages` (`fixtures.rs::alert_messages_match_contract`) | done |
| `test_telegram_markdown_escape.py::test_parse_error_is_resent_once_as_plain_text`, `::test_failed_plain_text_resend_reports_failure`, `::test_other_400_errors_are_not_resent` | `telegram.json` `http` scenarios (`http.rs::http_scenarios_match_contract`) | done |
| `test_telegram_notification.py::test_http_failure_log_omits_bot_token_and_body`, `::test_http_failure_omits_long_details` | `http` scenarios "plain text resend fails", "redaction before truncation"; `http.rs::connection_failure_is_a_failed_send_without_the_token`, `::stalled_telegram_times_out` (transport errors, token absent from every line). The token-free guarantee is shared; the Python digest helper now omits the body entirely, while Rust keeps redact-and-truncate (see PLAN.md 1.7) | done |
| `test_telegram_notification.py::test_async_send_reports_delivery`, `::test_async_send_reports_an_http_failure`, `::test_async_send_reports_a_transport_failure`, `::test_async_send_without_credentials_reports_no_attempt`, `::test_notify_check_failed_propagates_*` | `http` scenarios "delivered", "other 400 is not resent", "missing credentials"/"missing chat"/"empty token"; `http.rs::connection_failure_*`, `::broken_success_body_is_a_failed_send` | done |
| `test_telegram_notification.py::test_notify_check_failed_without_a_portal_reports_no_attempt` | — | n/a (no anyio portal in Rust) |
| `test_telegram_notification.py::test_opsgate_ticket_false_opens_no_ticket_even_with_warnings_enabled`, `test_opsgate_notification.py::test_hostile_opsgate_ticket_flag_cannot_suppress_ticket` | `messages` cases `opsgate_ticket=…`; `http` scenario "resolved internal alert opens no ticket" | done |
| `test_opsgate_notification.py::test_create_opsgate_ticket_posts_expected_payload`, `::test_create_opsgate_ticket_disabled_without_submit_config` | `opsgate.json` `payloads` (`fixtures.rs::ticket_payloads_match_python`); `http` scenarios (body, bearer header, timeout) | done |
| `test_opsgate_notification.py::test_notify_check_failed_includes_approval_link_when_ticket_created`, `::test_notify_check_failed_includes_duplicate_notice`, `::test_notify_check_failed_includes_ticket_error_notice` | `messages` ticket cases; `http` scenarios "ticket …", "duplicate ticket", "other conflict"; `http.rs::unreachable_opsgate_reports_a_ticket_error` | done |
| `test_opsgate_notification.py::test_prompt_fences_hostile_result_data_as_untrusted`, `::test_prompt_truncates_each_untrusted_value`, `::test_prompt_keeps_long_trusted_check_url_intact` (incl. `fixtures/opsgate_prompt_injection.json`) | `opsgate.json` `prompts` (`fixtures.rs::prompts_and_task_refs_match_python`) | done |
| `test_opsgate_notification.py::test_prompt_boundary_is_unpredictable` | `fixtures.rs::prompt_boundary_is_unpredictable` | done |
| `test_opsgate_notification.py::test_sanitize_untrusted_data_bounds_containers` | `opsgate.json` `sanitize`/`sanitize_text` (`fixtures.rs::sanitize_matches_python`; non-JSON `repr` fallback unreachable for JSON values) | done |
| `test_opsgate_notification.py::test_hostile_result_data_cannot_steer_ticket_permissions_or_identity`, `::test_internal_collector_alert_keeps_incident_key_task_ref` | `prompts`/`payloads` `task_ref`; `http` scenarios "hostile data …", "internal alert keys off its incident" | done |
| Handwritten hostile logging labels and sanitizer security boundaries | `tests/logging.rs::hostile_labels_remain_one_bounded_delivered_line`, `tests/sanitize.rs` (controls, Unicode, strings/keys, items/markers/collisions, depth) | done; intentional diagnostic safety difference from Python |
| `LoggingNotifier` (`--shadow` line) | `http.rs::logging_notifier_lines` | done |

Rust-only notification boundary regressions (D-22), in `http.rs`:
credential reflection from both endpoints, redaction before truncation and
submit transport errors; malformed/oversized ticket IDs and one-segment links;
extreme expiry still sends exactly one Telegram alert without a submit;
invalid/negative Telegram envelopes and the same boundary on plain-text retry.
The Rust-owned `telegram.json` contract now rejects malformed success IDs and
keeps the primary alert on expiry overflow.

## S6 — TCP + ping

Part 1 (configuration, host and address handling, IDNA, STARTTLS dialogues),
part 2 (TCP executor) and part 3 (ping, S6c) are reviewed and merged one
after another.

| Python behaviour / test | Rust counterpart | Status |
| --- | --- | --- |
| `test_tcp_config.py` (`from_dict` defaults/overrides, missing port, invalid TLS mode, timeouts, retry/cert limits, port bound message, STARTTLS command) and `test_tcp_executor.py::test_config_rejects_unknown_starttls_protocol`, `::test_config_defaults_to_generic_and_round_trips` | `config_tcp.json` cases (`nyxmon-core/src/config/tcp/tests.rs`), including non-object data, odd JSON types, `urlparse(url).hostname` and the `ValueError`/`TypeError` paths that escape the executor | done |
| `test_tcp_config.py::test_to_dict_roundtrip` | — | n/a (`to_dict` is not used by the agent) |
| `str.lower()` (final sigma, Unicode 15.1) and the NFKC netloc check of `urlsplit` | `unicode_props.json`, `config_tcp.json` URL cases | done |
| `str(host)` of non-string hosts, `ipaddress.ip_address(int)` in `anyio.connect_tcp` | `config_tcp.json` `str_values`/`ip_from_int` (`config/tcp/tests.rs`) | done |
| anyio `idna2008_resolve` (`idna.encode(host, uts46=True)`) for connecting and SNI | `config_tcp.json` `idna2008` (`nyxmon-checks/src/idna2008.rs`) | done |
| anyio Happy Eyeballs (address order, staggered attempts, "All connection attempts failed") | `nyxmon-checks/src/happy_eyeballs.rs` tests | done |
| `socket.gaierror`/`OSError` texts (`[Errno N] ...`) | `nyxmon-checks/src/pyos.rs` tests | done |
| `_is_positive_starttls_response`, `_truncate`, the IMAP/Sieve regexes, `str.isdigit` | `starttls_text.json` (`nyxmon-checks/src/starttls/tests.rs`), `unicode_props.json` (`pyjson/props.rs`) | done |
| `test_tcp_executor.py` STARTTLS dialogue tests (`test_starttls_smtp_sends_ehlo_before_starttls`, `test_starttls_imap_uses_tagged_command`, `test_starttls_protocol_rejection_is_clean`, `test_generic_starttls_can_read_greeting_first`, `test_imap_greeting_is_not_taken_as_starttls_reply`, `test_imap_untagged_bye_is_rejected`, `test_negative_greeting_is_rejected`, `test_smtp_ehlo_rejection_reports_stage`, `test_data_pipelined_after_starttls_reply_is_refused`, `test_overlong_greeting_line_is_refused`, `test_connection_closed_during_dialogue`) | `starttls_text.json` scripted dialogues (sent bytes, outcome, error data) replayed by `starttls/tests.rs`; fake-server counterparts in `tcp/tests.rs` | done |
| `test_tcp_executor.py::test_plain_tcp_success`, `::test_connection_error_returns_error`, `::test_retries_transient_connection_failure`, `::test_implicit_tls_cert_expiry_warning`, `::test_starttls_flow_succeeds`, `::test_sni_override_used_in_tls_handshake`, `::test_starttls_protocol_dialogue_succeeds`, `::test_starttls_protocol_reports_cert_expiry`, `::test_generic_starttls_against_greeting_server_fails`, `::test_starttls_protocol_rejection_is_clean`, `::test_connection_closed_during_dialogue` | `nyxmon-checks/src/tcp/tests.rs` against local plain/TLS/STARTTLS fake servers (`rcgen` certificates), with the result key order of PLAN.md 1.6, injected clock and sleep | done |
| Result shapes and edge paths not covered by Python tests: retry counts and delays, `connect_timeout`/resolver messages, `tls_timeout`, verification with a trust store, `cert_days_remaining` rounding (negative days), non-string `sni`/`starttls_command`, non-encodable hosts, config errors and escaping exceptions | `tcp/tests.rs` | done |
| D-9 server names rustls cannot represent (no SNI; `verify=true` fails closed, P3) | `tcp/tests.rs::names_rustls_cannot_send_still_connect_without_verification`, `::names_rustls_cannot_send_fail_verification`, `::a_scoped_ipv6_host_follows_the_platform_resolver` | done |
| anyio TLS close (`TLSStream.aclose`: `close_notify` exchange; deliberately replaced by a bounded best-effort close that keeps the completed outcome and adds `tls_close_error`, PLAN.md 5.12) | `tcp/tests.rs::tls_cleanup_is_bounded_and_preserves_the_measurement` | done |
| SMTP STARTTLS reply codes (consistent ASCII code per reply, complete consistent multiline rejections, PLAN.md 5.12) | `starttls/tests.rs::smtp_every_line_belongs_to_the_expected_stage`, `::a_consistent_multiline_smtp_rejection_is_read_completely` | done |
| `test_ping_executor.py::TestConfiguration` (numeric overflow, invalid values, defaults), `::TestResolution::test_target_extraction`, `::test_invalid_target_is_configuration_error` | `config_ping.json` (`nyxmon-core/src/config/ping/tests.rs`): `from_dict` + `validate` order and messages, `float()` coercions, `normalize_ping_target` (URLs, brackets, whitespace, leading `-`) | done |
| `test_ping_executor.py::TestCommandsAndParsing` (`build_ping_command` per platform, `parse_rtt_ms` incl. localized/TTL/source fallbacks) | `ping_text.json` `commands`/`rtt` (`nyxmon-core/src/ping_text/tests.rs`); `_error_detail`, `is_permission_failure`, `_packet_stats`, RTT statistics with Python's compensated `sum`, output decoding; the `re`/`str` character classes in `ping_unicode.json` | done |
| `test_ping_executor.py::TestSuccessAndLoss`, `::TestFailures` (all but `test_no_binary_found`), `::TestResolution` (hostname, DNS failure, empty resolution, DNS timeout) | `ping_text.json` `scenarios`: the Python executor with a stub runner, resolver and sleep, replayed by `nyxmon-checks/src/ping/tests.rs::scripted_runs_match_python` (result, key order, commands, process timeouts, resolver calls, sleeps) | done |
| `test_ping_executor.py::test_run_process_kills_after_timeout`; `run_process` environment, stdin, signals, decoding, start errors (`[Errno N] ...: '<path>'`) | `ping/tests.rs::the_process_runner_*`, `::start_failures_map_to_the_python_os_errors` | done |
| `test_ping_executor.py::test_no_binary_found`; `find_binary`/`shutil.which` (Rust accepts only executable regular files, D-17) | `ping/tests.rs::which_handles_unusable_entries_and_unset_path`, `::which_skips_an_executable_fifo_and_accepts_a_symlink_to_an_executable`, `::which_skips_entries_that_are_not_utf8` (P3 D-17) | done |
| `run_process` with a zero, negative, NaN or unrepresentable timeout (direct calls only; Python's `anyio.fail_after` differs, D-17) | `ping/tests.rs::the_process_runner_rejects_invalid_deadlines_before_spawn` | done |
| Fake `ping` binaries (PLAN.md 7.1: canned iputils output, permission text, a process beyond the timeout, name resolution) | `ping/tests.rs::a_fake_iputils_ping_reports_round_trip_times`, `::a_fake_ping_without_privilege_stops_at_once`, `::a_hanging_ping_is_killed_after_the_grace_period`, `::a_name_resolves_before_pinging`, `::resolver_errors_use_the_python_texts` | done |
| `test_ping_executor.py::TestRegistration` (runner registry, startup validation), `::test_runtime_estimate_covers_worst_case` | registry: S9; runtime estimate: `lease.json` (S3) | S9 / done |

## S5a — HTTP family (http, json-http, json-metrics)

S5 is delivered in two reviewed sub-steps: S5a (this section) and S5b
(suppression fetch and DNS).

| Python behaviour / test | Rust counterpart | Status |
| --- | --- | --- |
| `HttpCheckConfig.from_dict` + `validate` (`test_http_executor.py::test_invalid_config_returns_configuration_error`, `::test_malformed_config_returns_configuration_error`; `test_config_numeric_contracts.py` HTTP rows: durations, integers, bounds, zero delay) | `config_http.json` `cases` (`nyxmon-core/src/config/tests.rs`) | done |
| `JsonMetricsCheckConfig.from_dict` + `validate` (`test_json_metrics_config.py`, incl. `TestMaxBodyBytes`; `int()`/`float()` coercions, `TypeError`/`AttributeError` paths) | `config_json_metrics.json` `cases` (Python outcomes outside the finite clock domain mapped to the intended `configuration_error` by `config/tests.rs::metrics_domain`); `json_metrics/tests.rs::clock_values_outside_the_finite_domain_are_configuration_errors`; `max_body_bytes` ceiling: `config/tests.rs::max_body_bytes_is_capped_at_the_supported_ceiling`, `json_metrics/tests.rs::an_over_ceiling_body_cap_is_refused_before_any_request`, `::a_compressed_body_stays_bounded_at_the_ceiling` | done (finite clock domain and body ceiling: intentional difference) |
| json-metrics retry execution budget (intentional difference, no Python counterpart) | `json_metrics/tests.rs::retries_stop_when_the_execution_budget_is_spent`, `::retries_within_the_derived_budget_are_unchanged`, `::the_first_attempt_respects_the_execution_budget`, `::the_default_retry_fits_into_the_derived_budget`, `::the_execution_budget_matches_the_capped_scheduler_estimate`, `::registry_admits_max_rules_once_per_execution`; json-metrics estimate defaults: `alerting_tests.rs::json_metrics_estimate_counts_the_default_retry` | done |
| `_resolve_path`, `_evaluate`, `_bounded_actual`, `_build_failure_summary` (`test_json_metrics_executor.py::test_path_missing_counts_as_failure`, `::test_bracket_array_path_is_supported`, `::test_missing_path_fails_for_every_operator`, `::test_present_path_still_passes`, `::test_present_null_that_fails_has_no_missing_reason`, `::test_large_actual_is_truncated`, `::test_small_actual_is_kept_as_is`) | `metrics_eval.json` (`nyxmon-core/src/metrics_eval/tests.rs`; bool/number cases hand-edited for D-27), `metrics_eval/tests.rs::boolean_and_numeric_thresholds_fail_with_a_type_mismatch` | done (bool/number `type_mismatch`: intentional difference D-27) |
| `HttpCheckExecutor.execute` result shapes and retries (`test_http_executor.py`: success, redirect contract incl. retries and drift, 502 retry, exhausted retries, 404 no retry, non-2xx, timeout and request-error retries) | `config_http.json` `executor_cases` (Python executor on an httpx `MockTransport`) replayed against a fake server (`nyxmon-checks/src/http/tests.rs`); key order, requests and retry delays compared | done |
| `test_http_executor.py::test_body_is_never_read_and_the_stream_is_closed` | `http/tests.rs::the_final_body_is_never_read` | done |
| `JsonMetricsExecutor.execute` (`test_json_metrics_executor.py`: thresholds, severities, HTTP error, invalid config, JSON error, timeout retries, declared/streamed/decompressed body caps, error body not read) | `config_json_metrics.json` `executor_cases` replayed against a fake server (`json_metrics/tests.rs`), plus `::a_body_without_declared_length_is_capped_while_streaming`, `::an_error_response_body_is_not_read`, `::transport_errors_are_request_errors_and_retried`, `::only_complete_successful_responses_can_pass_thresholds` (304 executor case hand-edited) | done (non-2xx/206 and 2xx with `Content-Range` rejected before the body: intentional difference D-27) |
| httpx URL parsing (`_urlparse.urlparse`, `URL.raw_path`, credentials, IPv6 scopes, `idna.encode` IDNA 2008 incl. CONTEXTJ/CONTEXTO and the Bidi Rule) and redirect resolution (`_redirect_url`, `URL.join`/`urljoin`) | `httpx_url.json` (`nyxmon-checks/src/httpx_url/tests.rs`) on `nyxmon_checks::idna2008` (`idna2008_tables.json`) | done |
| httpx redirects (`_send_handling_redirects`, `_redirect_headers`, 20-redirect limit, redirect bodies closed without draining), URL credentials (`_build_request_auth`), default headers and User-Agent, per-check cookie jar (intentional difference), `Cookie` order and path matching, per-read timeouts plus the whole-attempt deadline (intentional difference), anyio Happy Eyeballs | `http_client/tests.rs` (one fake-server test per rule), `http/tests.rs::a_stalled_redirect_body_is_closed_before_following`, `::the_timeout_bounds_the_whole_attempt_not_only_each_read`, `::the_attempt_deadline_covers_every_redirect_hop`, `::cookies_never_cross_from_one_check_to_another_of_the_batch`, `::cookies_still_follow_the_redirects_of_one_check`, `::an_invalid_location_fails_even_when_redirects_are_not_followed`, `::url_errors_follow_the_httpx_classes`, `json_metrics/tests.rs::the_timeout_bounds_the_whole_attempt_including_the_body`, `::cookies_never_cross_from_one_check_to_another_of_the_batch` | done |
| httpx `Content-Encoding` decoders (`GZipDecoder` incl. header CRC, `DeflateDecoder` with raw fallback, `MultiDecoder`, unknown encodings) | `decode/tests.rs` and the gzip/deflate `executor_cases` | done |
| Retry delays (`anyio.sleep`) | recorded per fixture case (`Sleeper::recording`); `http/tests.rs::retry_delays_wait_on_the_tokio_clock` checks the real sleeper on a paused clock | done |

## S7 — SMTP (S7a) and IMAP (S7b)

| Python behaviour / test | Rust counterpart | Status |
| --- | --- | --- |
| `SmtpCheckConfig.from_dict` + `validate`, `_build_subject`, `_build_message` (incl. `test_smtp_executor.py::test_configuration_errors_surface`, `::test_invalid_numeric_config_does_not_send`, `::test_invalid_header_config_does_not_send`, `::test_message_build_errors_are_configuration_errors`, `::test_display_name_headers_send`; `test_mail_tls_verify.py::test_smtp_config_verify_defaults_true`, `::test_mail_configs_reject_non_boolean_verify` for SMTP) | `nyxmon-core/src/config/smtp/tests.rs::configuration_and_message_match_python` against `fixtures/config_smtp.json` (config, subject, Message-ID, envelope, flattened message) | done |
| `_build_subject` | `config/smtp/tests.rs::subjects_match_python` against `fixtures/smtp_text.json` | done |
| `_message_id_domain`, envelope (`getaddresses`, `smtplib.quoteaddr`) for plain addresses; other address forms are `configuration_error` (PLAN.md 1.5 D-14) | `config/smtp/tests.rs::configuration_and_message_match_python` (every corpus value Rust accepts), `::production_addresses_are_sent_as_configured`, `::unsupported_address_forms_are_configuration_errors`, `nyxmon-checks/src/smtp/tests.rs::unsupported_addresses_do_not_connect` | done (P3 for non-plain addresses) |
| `test_smtp_executor.py::test_successful_send_returns_ok` | `nyxmon-checks/src/smtp/tests.rs::delivery_matches_the_smtplib_dialogue` (full wire transcript) | done |
| `::test_retries_on_temporary_failure` | `smtp/tests.rs::temporary_greeting_is_retried_after_the_delay`, `::temporary_failures_stop_after_the_retries`, `::starttls_upgrades_and_repeats_ehlo` (454 retried) | done |
| `::test_permanent_failure_does_not_retry` | `smtp/tests.rs::permanent_sender_refusal_resets_and_is_not_retried`, `::data_rejection_is_a_response_error` | done |
| `::test_auth_error_surfaces_without_retry` | `smtp/tests.rs::authentication_tries_each_mechanism_in_smtplib_order` (CRAM-MD5, PLAIN, LOGIN) | done |
| `::test_shutdown_preserves_delivery_outcome` | `smtp/tests.rs::quit_failures_after_data_keep_the_delivery`, `::partly_refused_recipients_report_the_first_refusal_after_delivery`, `::all_refused_recipients_report_the_python_dict`, `::temporary_greeting_is_retried_after_the_delay` | done |
| `test_mail_tls_verify.py::test_smtp_implicit_tls_verifies_certificate_by_default`, `::test_smtp_starttls_verifies_certificate_by_default`, `::test_smtp_verify_false_uses_unverified_context_and_warns`, `::test_smtp_plain_mode_uses_no_tls`, `::test_smtp_certificate_failure_maps_to_tls_error`, `::test_smtp_executor_reports_tls_error_without_retry` | `smtp/tests.rs::implicit_tls_verifies_certificates_unless_disabled`, `::starttls_upgrades_and_repeats_ehlo`, `::delivery_matches_the_smtplib_dialogue` (plain, no warning) | done |
| `smtplib` reply parsing, EHLO features, `_quote_periods`, AUTH challenge decoding, error mapping of `SmtplibClient._send_blocking` | `smtp/tests.rs::ehlo_features_follow_smtplib_parsing`, `::helpers_follow_python`, `::missing_extensions_are_smtp_errors`, `::socket_failures_map_like_the_python_except_chain` | done |

### IMAP (S7b)

| Python behaviour / test | Rust counterpart | Status |
| --- | --- | --- |
| `ImapCheckConfig.from_dict` + `validate` (`test_imap_config.py`, `test_imap_configuration_validation.py::test_cleanup_requires_boolean`, `::test_numeric_configuration_is_rejected`, `test_mail_tls_verify.py::test_imap_config_verify_defaults_true_and_round_trips`, `::test_mail_configs_reject_non_boolean_verify` for IMAP) | `nyxmon-core/src/config/imap/tests.rs::configuration_matches_python` against `fixtures/config_imap.json` (list/object hosts: D-18) | done |
| `ImapCheckExecutor._normalize_host`, the UID match and INTERNALDATE conversion of `_fetch_internaldate` (`imaplib.Internaldate2tuple`, `parsedate_to_datetime` fallback), the `SEARCH` split | `config/imap/tests.rs::hosts_are_normalized_like_python`, `::internaldates_match_python`, `::search_results_split_like_python` (`fixtures/imap_text.json`), `::out_of_range_dates_are_errors` (D-18) | done |
| `test_imap_executor.py` (search and delete, no recent message with critical/warning severity, retries then success, non-retryable errors, invalid configuration), `test_imap_uid_session.py` (UID-only cleanup, EXPUNGE only with UIDPLUS, unsolicited FETCH of other UIDs), `imaplib` parsing and errors (literals, response codes, BYE, READ-ONLY, BAD/NO completions, login failure as `str`, `password_secret` quirk, non-ASCII arguments, quoting) | `nyxmon-checks/src/imap/tests.rs::dialogues_preserve_results_with_bounded_uid_batches`: 46 dialogues recorded from the real executor against scripted servers (`fixtures/imap_dialogues.json`, incl. Dovecot- and Gmail-like sessions), since 2026-11-14 edited for the intentional Rust differences of D-18 (batched UID FETCH transcripts, escaped subject quotes, `execution_error` for non-ASCII subjects and literal SEARCH data; since 2026-11-26 CAPABILITY before UID STORE, `missing_cleanup_capability_response` as `unexpected_error` and `expunge_no` as the `imap_cleanup_failed` warning), replayed with result, key order, retry delays and wire transcript; `::imaplib_quoting_and_parsing_helpers`, `::configuration_problems_do_not_connect`, `::a_silent_server_times_out`, `::a_refused_connection_is_an_unexpected_error`, `::the_cutoff_is_taken_after_the_search`, `::invalid_capability_reply_prevents_store`, `::capability_whitespace_does_not_block_cleanup`, `::failed_expunge_preserves_the_committed_observation_without_retry`, `::cleanup_preflight_cannot_keep_aged_evidence_healthy_or_delete_it` (D-18) | done |
| `test_mail_tls_verify.py::test_imap_implicit_tls_verifies_certificate_by_default`, `::test_imap_starttls_verifies_certificate_by_default`, `::test_imap_verify_false_uses_unverified_context_and_warns`, `::test_imap_plain_mode_uses_no_tls`, `::test_imap_starttls_failure_closes_connection`, `::test_imap_certificate_failure_reports_tls_error_without_retry` | `imap/tests.rs::certificate_failures_are_tls_errors_without_retry`, `::starttls_upgrades_and_asks_for_capabilities_again`, `::implicit_tls_without_verification_runs_the_session`, the `starttls_*` and plain dialogues | done |

## S5b part 1 — suppression fetch, DNS configuration and wire format

| Python behaviour / test | Rust counterpart | Status |
| --- | --- | --- |
| `notification_suppression._fetch_payload`, `_read_capped_body` (`test_notification_suppression.py::test_suppression_reads_a_small_body_through_httpx`, `::test_oversized_suppression_body_fails_open`, `::test_declared_oversized_suppression_body_fails_open`, `::test_cross_origin_redirect_drops_credentials`, `::test_same_origin_redirect_keeps_credentials`, `::test_redirect_loop_fails_open`, `::test_compressed_suppression_body_is_refused`, `::test_suppression_inactive_when_endpoint_errors`); cookies within one fetch, URL credentials, `Content-Encoding` normalisation, exact-cap bodies, BOM/UTF-16 bodies | `suppression_fetch.json` replayed by `nyxmon-checks/src/suppression_fetch/tests.rs::fetch_cases_match_python` | done (handler merge: S9) |
| `test_notification_suppression.py::test_redirect_bodies_are_never_read` | `suppression_fetch/tests.rs::redirect_bodies_are_never_read` | done |
| fetch timeout, connection failure and unusable URLs (httpx `UnsupportedProtocol`, NaN timeout); the configured timeout also bounds the whole fetch across redirects, headers and body | `suppression_fetch/tests.rs::the_timeout_bounds_each_read`, `::one_deadline_spans_redirects_headers_and_dripping_body`, `::total_deadline_closes_the_socket_while_headers_are_incomplete`, `::unusable_urls_and_timeouts_fail_open_without_a_request`, `::a_connection_failure_fails_open` | done |
| `DnsCheckConfig.from_dict` + `validate` (`test_dns_config.py`, `test_dns_config_validation.py`, `test_dns_address_normalization.py::test_validate_rejects_wrong_family`, `::test_from_dict_requires_a_list_of_strings`; `test_config_numeric_contracts.py` DNS rows), incl. the `TypeError`s of non-object data and unhashable `query_type` | `config_dns.json` `cases` (`nyxmon-core/src/config/dns/tests.rs::config_cases_match_python`) | done |
| `normalize_dns_value`, `expected_ip_error`, `_check_ip_match` (`test_dns_address_normalization.py::test_normalize_dns_value`; the comparison rules of `::test_legacy_raw_aaaa_expectation_matches`, `::test_different_address_still_mismatches`, `::test_non_ip_values_keep_exact_matching`, `::test_ip_looking_txt_values_are_compared_exactly`) | `dns_text.json` (`config/dns/tests.rs::text_helpers_match_python`) | done |
| `dns.name.from_text`/`to_text`, `dns.ipv6.inet_ntoa`, `bytes.decode()` errors, `Message.is_response`, `resolve_chaining` | `dns_text.json` (`nyxmon-checks/src/dns/wire/tests.rs`) and wire unit tests (pointers, trailing bytes, rdata lengths, chain limit, EDNS) | done |
| D-16 (non-ASCII names) | `dns/wire/tests.rs::non_ascii_names_fail_closed` | done |

## S5b part 2 — DNS executor

| Python behaviour / test | Rust counterpart | Status |
| --- | --- | --- |
| `DnsCheckExecutor.execute` with `DnspythonResolver` (`test_dns_executor.py`: success, mismatch, timeout, NXDOMAIN, invalid configuration, metadata; `test_dns_source_ip.py`, `test_dns_executor.py::test_resolver_binds_source_ip`; `test_dns_address_normalization.py::test_legacy_raw_aaaa_expectation_matches`, `::test_different_address_still_mismatches`, `::test_non_ip_values_keep_exact_matching`, `::test_ip_looking_txt_values_are_compared_exactly`, `::test_wrong_family_is_a_configuration_error`, `::test_string_expected_ips_is_a_configuration_error`): resolv.conf handling, `dns_server` override, query names, EDNS, CNAME chains, NXDOMAIN/no answer/SERVFAIL/REFUSED/YXDOMAIN, truncation and TCP fallback, ignored datagrams, record texts of every query type, TXT decode errors, integer `source_ip` | `config_dns.json` `executor_cases` (the Python executor against a scripted DNS server) replayed by `nyxmon-checks/src/dns/tests.rs::executor_cases_match_python` | done |
| `test_dns_executor.py::test_query_time_measurement` | `query_time_ms` checked as a non-negative integer (P2) | done |
| lifetime, nameserver dropping, `ignore_unexpected` | `dns/tests.rs::a_lost_query_times_out_after_the_lifetime`, `::an_unreachable_nameserver_is_dropped_and_the_next_one_answers`, `::responses_from_other_addresses_are_ignored` | done |
| Rust-only: a truncated (TC) TCP fallback reply is discarded even with a matching record; the next nameserver answers, or the error names the truncation | `dns/tests.rs::a_truncated_tcp_reply_is_discarded_and_the_next_nameserver_answers`, `::a_truncated_tcp_reply_from_the_only_nameserver_reports_truncation`, `config_dns.json` `rust_outcome` | done |
| `dns_servers` fallback (`test_dns_fallback.py`: executor and config cases, `fallback_reason`; `test_forms.py` fallback DNS servers): ordered servers, only a timeout or an unreachable server (every attempt an `OSError`/`EOFError`) asks the next one, warning and `server_failures` | `dns_fallback.json` (`executor_cases` with a fake resolver, `config_cases`) replayed by `nyxmon-checks/src/dns/tests.rs::fallback_cases_match_python` and `nyxmon-core/src/config/dns/tests.rs::dns_servers_cases_match_python`; over the wire: `dns/tests.rs::a_silent_first_server_falls_back_to_the_second_over_the_wire`, `::an_unreachable_first_server_falls_back_over_the_wire`, `::a_refused_query_does_not_fall_back` | done |
| D-16 (non-ASCII names, DoH nameservers) | `dns/tests.rs::non_ascii_names_are_a_configuration_error`, `::doh_nameservers_in_resolv_conf_are_a_configuration_error` | done |

## S9a — runner, result handler, cleaner

| Python test / function | Rust counterpart | Status |
| --- | --- | --- |
| `executors/__init__.py:ExecutorRegistry`, `async_runner.py:_preregister_executors` (`test_executor_registry.py`, `test_ping_executor.py::TestRegistration`) | `nyxmon-checks/src/registry.rs::unknown_type_message_lists_the_registration_order`, `::every_registered_type_has_an_executor` (registration order of PLAN.md 1.6; a registry is a fixed table, so register/override tests have no counterpart) | done |
| `async_runner.py:_run_one` (`test_async_runner_refactor.py::test_unknown_check_type_returns_error_result`, `::test_unknown_check_type_does_not_crash_other_checks`, `::test_executor_exception_becomes_error_result`) | `runner/tests.rs::runner_results_name_the_registered_types_and_the_exception` (unknown type, escaped exception class, panic = `panic` D-4, undecodable data D-8, log lines) | done |
| `test_async_runner_refactor.py::test_*_http_client*`, `::test_executors_cleaned_up_after_batch`, `::test_cleanup_happens_even_on_error` | — | n/a (the batch `HttpSession` opens no connection until an HTTP check uses it and holds no executor resources; dropping it is the cleanup) |
| `async_runner.py:_async_run_batch` consumer (results in completion order, one at a time) | `runner/tests.rs::results_are_handed_over_one_at_a_time_in_completion_order` | done |
| `test_runner_shutdown_stream.py::test_result_handler_failure_does_not_abort_waiting_sibling` | `runner/tests.rs::a_result_handler_failure_does_not_abort_a_waiting_sibling` | done |
| `test_runner_shutdown_stream.py::test_callback_exception_cancels_siblings_and_closes_resources`, `::test_cancellation_finishes_async_cleanup` | `runner/tests.rs::dropping_the_batch_cancels_the_running_checks` (the Rust result handler never raises; cancelling the batch drops every check) | done |
| `test_shutdown_flush.py::test_intake_stop_hands_over_finished_results_and_cancels_the_rest`, `::test_intake_stop_reports_drained_while_a_check_cannot_be_cancelled` | `runner/tests.rs::an_intake_stop_hands_over_finished_results_and_cancels_the_rest`, `::an_intake_stop_reports_drained_while_a_check_cannot_be_cancelled`, `::an_intake_stop_after_every_result_still_reports_drained`, `::a_result_finishing_after_the_cutoff_is_not_handed_over` | done |
| `handlers.py:add_check_result`, `execute_checks.result_received` (`test_notification_dampening.py`) | `results/tests.rs` against the SQLite store from the schema fixture: first/second/continued errors, OK reset, configurable threshold, reminders, reminder window, immediate cooldown, forced bypass of cooldown and suppression, deleted check, superseded claim, pruning, recovery resets the cooldown, conflict retry, contention fallback (incl. the hold marker) | done (the in-memory store tests are n/a) |
| `test_notification_reminders.py` | `results/tests.rs::reminders_are_interval_independent`, `::sample_count_alone_never_triggers_a_reminder`, `::the_deprecated_repeat_failures_variable_is_ignored_with_a_warning`, `::a_per_check_policy_overrides_threshold_and_reminder`, `::a_malformed_per_check_policy_falls_back_to_the_global_default`, `::warnings_use_the_warning_reminder_cadence`, `::a_recovered_check_starts_a_new_incident`, `::notification_state_survives_a_restart_and_retention_cleanup` | done (the schema-upgrade tests are n/a: the Rust agent runs no DDL, D-5) |
| `test_notification_delivery_retry.py` | `results/tests.rs::the_intent_is_persisted_before_the_notifier_is_called`, `::a_failed_send_leaves_the_intent_pending_and_unknown_counts_as_delivered`, `::the_acknowledgement_is_fenced_by_the_attempt_sequence`, `::an_ok_sample_clears_a_pending_intent`, `::an_ambiguous_outcome_repeats_once_then_stops`, `::the_knob_at_zero_keeps_a_failed_alert_lost_until_the_reminder`, `::acks_written_with_the_knob_off_prevent_a_later_resend`, `::the_retry_ignores_the_reminder_window`, `::an_unacknowledged_immediate_alert_is_repeated_inside_the_cooldown`, `::a_lost_acknowledgement_retries_after_a_restart` (env knob parsing: `env.json`, S1) | done |
| `test_notification_suppression.py` handler parts (`test_suppressed_result_is_persisted_without_notification`, `::test_suppressed_result_breaks_failure_notification_streak`, `::test_suppression_inactive_when_endpoint_errors`, `::test_a_hold_still_wins_over_a_due_delivery_retry`) | `results/tests.rs::a_suppressed_result_is_persisted_without_notification`, `::a_suppressed_result_breaks_the_failure_streak`, `::suppression_fails_open_without_a_payload_or_a_match`, `::collector_internal_samples_are_not_fetched_for`, `::a_raising_suppression_config_fails_the_result_handling`, `::a_hold_still_wins_over_a_due_delivery_retry` | done |
| `NotifyRaised` from the notifier (PLAN.md 4.2) | `results/tests.rs::persistence_receipt_survives_a_notifier_error`, `::receive_logs_a_raised_delivery_error_for_the_persisted_result` | done |
| `cleaner_test.py` (`TestCleanupCycle`, constructor limits, `_async_start` loop) | `cleaner/tests.rs` (fake pruner + SQLite backlog); session deletion: `nyxmon-store/tests/cleaner.rs` (S2) | done (thread/portal plumbing tests are n/a) |
| `cli.py:setup_logging` format and level names | `logging.rs` tests (the stderr format is wired with the CLI in S9b; `asctime_matches_python_logging` pins the timestamp bytes) | done |

## S9b — collector loop, CLI, startup, shutdown

| Python test / function | Rust counterpart | Status |
| --- | --- | --- |
| `collector.py:_collect_once` claim/execute part, `_async_start` loop | `collector/tests.rs::due_checks_are_claimed_executed_and_recorded_and_idle_shutdown_is_prompt`, `::a_claim_failure_is_logged_and_the_loop_continues` | done (stale recovery, lease, deadline, incidents: S10 section) |
| `test_shutdown_claims.py::test_repeated_start_is_idempotent_and_idle_shutdown_is_prompt` | `collector/tests.rs::due_checks_are_claimed_executed_and_recorded_and_idle_shutdown_is_prompt` (one `run` per collector; there is no restartable thread) | done |
| `test_shutdown_claims.py::test_failed_lease_release_does_not_hang_shutdown` | `collector/tests.rs::a_failed_lease_release_is_logged_and_does_not_hang_shutdown` | done |
| `test_shutdown_claims.py::test_release_claims_preserves_other_claims_and_alert_state` | store part: S2; late result after release: `results/tests.rs::a_superseded_result_cannot_alert_or_change_state` | done |
| `test_shutdown_claims.py::test_shutdown_grace_configuration` | `env.json` (S1) | done |
| `test_shutdown_claims.py::test_collector_rejects_start_without_bus` | — | n/a (the collector is constructed with its store and handler) |
| `test_shutdown_claims.py::test_shutdown_during_stale_recovery_keeps_results_and_alert` | `collector/reliability_tests.rs::shutdown_during_stale_recovery_keeps_results_and_alert` | done (S10) |
| `shutdown_deadline` (grace, intake stop, flush window, D-3 abort) and `test_shutdown_flush.py::test_result_queued_behind_slow_alert_is_recorded_at_shutdown` | `collector/tests.rs::shutdown_releases_an_in_flight_claim_without_a_result`, `::a_result_finishing_within_the_grace_is_recorded_promptly`, `::a_result_queued_behind_a_slow_alert_is_recorded_at_shutdown`, `::results_not_recorded_within_the_flush_window_are_given_up` | done |
| `test_startup_validation.py` | `startup.rs` tests (set reprs sorted, P2) | done |
| `cli.py:start_agent` flags, defaults, exit codes; `test_cli_logging.py` | `cli.rs` tests; `tests/binary.rs` (missing DB, old schema, `--check-schema`, usage errors, `--shadow` with `--enable-telegram`, `--batch-size 0`, `--version`, lock contention, a run against a fake HTTP server with SIGTERM, SIGTERM during an in-flight check releases the claim); library targets capped at WARNING: `logging.rs` | done |

## S13 — release pipeline

No Python agent behaviour is ported; the release checks are new.

| Behaviour | Test | Status |
| --- | --- | --- |
| tag `agent-rs-v<version>` equals the `nyxmon-agent` crate version (semver, no build metadata) | `tests/unit/test_agent_rs_release_checks.py::test_version_*`, `::test_tag_must_equal_the_crate_version`, `::test_cli_version_and_tag` | done |
| GLIBC floor 2.35 (numeric comparison, `GLIBC_PRIVATE` rejected) and glibc/libgcc-only `NEEDED` libraries | `test_agent_rs_release_checks.py::test_glibc_floor_*`; the real binary in every `agent-rs/scripts/local_release.py build` | done |
| `--version` prints `nyxmon-agent <version> (<commit>)`; `build.rs` reruns when HEAD moves (incl. the first commit after `git pack-refs`) | `crates/nyxmon-agent/tests/binary.rs::version_prints_the_package_version_and_the_git_commit`, `tests/build_script.rs`; `test_agent_rs_release_checks.py::test_version_output_must_name_version_and_commit`, `::test_cli_smoke_runs_the_binary` | done |
| deterministic archive (binary 0755 + LICENSE 0644 at the root) and `sha256sum` line | `test_agent_rs_release_checks.py::test_archive_is_deterministic_and_holds_binary_and_license`, `::test_cli_pack_writes_archive_and_sha256sum_line` | done |
| the local release runs every check (the workflow was replaced on 2026-11-18) | `test_agent_rs_release_checks.py::test_local_release_runs_every_check` (configuration), `tests/unit/test_local_release.py` (`agent-rs/scripts/local_release.py`: scripts, builder image, build and publish) | done |

## S11 — site observer runtime

Runtime tests in `crates/nyxmon-agent/src/site/tests.rs`, the holds in
`site/holds_tests.rs` (the observer runtime over the SQLite store from the
schema fixture, its snapshot injected into the result handler, a manual
clock and scripted probes), the binary in `tests/binary.rs`.

| Python test / function | Rust counterpart | Status |
| --- | --- | --- |
| `test_site_connectivity_observer.py::test_run_restores_then_loops_until_stopped`, `::test_run_logs_and_continues_when_a_round_raises`, `::test_run_returns_immediately_when_the_feature_is_off` | `site/tests.rs::run_restores_then_loops_until_stopped` (paused tokio clock), `::run_logs_and_continues_when_a_round_raises` (a persisted summary whose `attempt_at` raises), `::run_returns_immediately_when_the_feature_is_off`; D-19: `::a_restore_that_raises_stops_the_observer_with_a_log_line` | done |
| `::test_default_probe_runner_reports_a_refused_connection`; `DefaultProbeRunner` (TCP connect, `getaddrinfo`, timeout, DEBUG line) | `site/tests.rs::default_probe_runner_reports_a_refused_connection`, `::a_tcp_probe_is_bounded_by_the_per_target_timeout` | done |
| `_probe_round` (concurrency, round budget, raising probe) | `site/tests.rs::unfinished_targets_count_as_failed_after_the_round_budget` | done |
| `::test_lifecycle_against_the_real_in_memory_store`, `::test_held_checks_are_counted_without_the_blocking_portal` | `site/tests.rs::lifecycle_against_the_real_store` (SQLite store; held checks counted for the summary) | done |
| `collector.py:site_incident_notifier`, `build_incident_notification`, `_result_status`; `_send` without a notifier | `site/tests.rs::site_messages_go_through_the_process_notifier_as_the_synthetic_row`, `incident_notification.rs::the_synthetic_pair_matches_python` | done |
| `SiteStateProvider` / `handlers.py:_site_config` (snapshot and hold bounds of the observer) | `site/tests.rs::the_handler_reads_every_published_snapshot` | done |
| `collector.py:_warn_unobserved_site_requirements` | `site/tests.rs::unobserved_requirements_are_reported_once_per_check`, `holds_tests.rs::a_requirement_on_an_unobserved_path_never_holds_and_warns_once` | done |
| `test_site_connectivity_holds.py` (all except the conflict fallback): short reconnect, single failing target, long outage, flap during the grace, IPv6-only/DNS/IPv4-only outages, unobserved requirement, malformed dependency, local failure with delivery retry, recovered local failure, retry knob at zero, sample measured before the release, held samples and the threshold, staggered recheck, stale snapshot, `max_hold`, observe mode, mode off, the three restarts, stale claim | `site/holds_tests.rs` (one test per Python test, same names) | done |
| `test_site_connectivity_holds.py::test_null_site_state_never_holds` | `NullSiteState` in `results.rs`; `holds_tests.rs::mode_off_starts_no_observer_and_writes_no_metadata` | done |
| `test_site_connectivity_holds.py::test_the_conflict_fallback_marks_the_hold_with_the_completion`, `::test_the_conflict_fallback_passes_no_marker_for_an_unheld_sample` | `results/tests.rs::the_contention_fallback_keeps_the_hold_marker`, `::contention_never_discards_the_result` (S9a) | done |
| `bootstrap.py` observer wiring, `site connectivity observation is <mode>`, startup order | `tests/binary.rs::the_site_observer_probes_local_targets_and_persists_each_round` (observe mode, local probe targets, payload after each round), `::site_connectivity_off_starts_no_observer` | done |

## S10 — collector reliability

All in `crates/nyxmon-agent/src/collector/reliability_tests.rs` unless noted
(SQLite store, manual clock, a gated fake executor for wedged batches).

| Python test / function | Rust counterpart | Status |
| --- | --- | --- |
| `_merge_stale_batch_payload`, `_stale_batch_message`, `_paused_batch_message` (`build_incident_notification`: S11 section) | `nyxmon-core/src/collector_incident/tests.rs` against `collector_incidents.json` (`gen_collector.py`; payloads of every JSON type, uncaught exceptions as data) | done |
| `test_collector_recovery.py::test_one_stale_result_failure_does_not_block_other_recoveries` | `::one_stale_result_failure_does_not_block_other_recoveries` | done |
| `::test_reclaim_failure_does_not_block_due_checks` | `::a_reclaim_failure_does_not_block_due_checks` | done |
| `::test_collect_once_records_stale_and_still_executes_due_checks` | `::collect_once_records_stale_results_and_still_executes_due_checks` | done |
| `::test_disabled_reclaimed_check_does_not_emit_stale_alert` | `::a_disabled_reclaimed_check_is_released_without_a_result` | done |
| `::test_collector_stale_result_never_pages_per_check` | `::a_stale_result_never_pages_per_check` | done |
| `::test_collect_once_extends_lease_and_warns_once`, `::test_collect_once_clamps_only_derived_lease`, `::test_collect_once_reclaims_with_cached_budget_after_estimation_error` | `::collect_once_extends_the_lease_and_warns_once`, `::only_the_derived_lease_is_clamped_and_the_cap_warns_once`, `::a_failed_estimate_keeps_the_last_safe_budget`; D-20: `::a_lease_sqlite_cannot_bind_fails_the_reclaim` | done |
| `::test_batch_deadline_bounds_wedged_thread_and_rearms_after_exit`, `::test_abandoned_batch_alert_never_borrows_an_unrelated_check` | `::a_batch_past_its_deadline_is_abandoned_and_execution_rearms_after_it_exits`, `::the_paused_alert_never_borrows_an_unrelated_check` | done |
| `::test_processing_lease_configuration_logs_and_clamps`, `::test_runtime_estimate_*` | `env.json`, `lease.json` (S1, S3) | done |
| `::test_in_memory_*`, `::test_concurrent_uow_store_forks_isolate_event_sets`, `::test_recovery_handler_has_independent_uow_during_live_sqlite_batch` | SQLite reclaim/claim: `nyxmon-store` (S2) | n/a (no in-memory store or unit of work; the store actor serialises the recovery with a running batch) |
| `test_collector_incidents.py::test_legacy_stale_batch_alerts_once_and_recovers_every_check` | `::a_stale_batch_alerts_once_and_recovers_every_check` | done |
| `::test_stale_lease_never_pages_even_with_first_sample_policy` | `::a_stale_lease_never_pages_even_with_a_first_sample_policy` | done |
| `::test_stale_batch_incident_reminds_on_elapsed_time_then_resolves`, `::test_stale_batch_incident_is_deduplicated_across_a_restart` | `::the_stale_batch_incident_reminds_on_elapsed_time_then_resolves`, `::the_stale_batch_incident_is_deduplicated_across_a_restart` | done |
| `::test_wedged_batch_alerts_once_then_reminds_on_elapsed_time`, `::test_wedged_batch_resolves_and_a_later_wedge_alerts_again`, `::test_paused_incident_from_a_previous_process_is_resolved_on_startup` | `::a_wedged_batch_alerts_once_then_reminds_on_elapsed_time`, `::a_wedged_batch_resolves_and_a_later_wedge_alerts_again`, `::startup_retries_a_failed_paused_incident_close` | done |
| Rust batch task panic release and retry | `collector/tests.rs::a_panicked_batch_releases_its_unfinished_claims`, `::an_abandoned_batch_panic_keeps_claims_if_release_fails`, `::an_abandoned_batch_ended_by_the_intake_stop_releases_its_claims_at_shutdown` | done |
| `::test_stale_recovery_cannot_release_a_newer_claim`, `::test_stale_recovery_does_not_resurrect_a_deleted_check` | `::stale_recovery_cannot_release_a_newer_claim`, `::stale_recovery_does_not_resurrect_a_deleted_check` | done |
| `::test_a_failed_incident_alert_is_retried_and_not_silently_resolved`, `::test_an_undelivered_incident_is_never_resolved` | same names | done |
| `_notify_collector_incident` with a raising/panicking notifier (PLAN.md 5.8: a send that panics is `Failed`) | `::a_panicking_notifier_is_a_failed_send_and_the_collector_continues` | done |
| `::test_failed_delivery_survives_a_worker_restart`, `::test_a_crash_between_claim_and_send_retries_after_a_restart` | `::a_failed_delivery_survives_a_restart` | done |
| `::test_a_notifier_returning_false_marks_the_stale_batch_undelivered`, `::test_a_credential_less_telegram_notifier_starts_no_retry_loop`, `::test_a_notifier_returning_false_marks_the_paused_batch_undelivered` | `::a_failed_send_marks_the_stale_batch_undelivered`, `::a_notifier_that_attempted_nothing_starts_no_retry_loop` (`Delivery::Unknown`), `::a_failed_send_marks_the_paused_batch_undelivered` | done |
| `::test_a_non_granting_payload_refresh_keeps_the_retry_intent`, `::test_a_late_acknowledgement_cannot_clear_a_newer_intent` | same names | done |
| `::test_a_site_message_is_marked_undelivered_when_the_notifier_says_false` (`site_incident_notifier`) | see the S11 section (`site/tests.rs`) | done (S11) |
| `test_collector_incident_delivery_ack.py` | store-level, see S2 (`incidents.rs`) | done |
| `shutdown_deadline` / `_async_start` with an abandoned batch | `::shutdown_gives_an_abandoned_batch_the_grace_then_releases_its_claims`, `::an_abandoned_batch_finishing_within_the_grace_is_recorded` | done |

## S12 — process e2e, run-check, parity harness

Process tests in `crates/nyxmon-agent/tests/binary.rs` (the built binary
against a temporary database from the schema fixture and fake servers).

| Python test / function | Rust counterpart | Status |
| --- | --- | --- |
| `tests/e2e/test_graceful_shutdown.py::test_signal_releases_unfinished_claim_without_alert` (SIGTERM, SIGINT) | `::sigterm_during_an_in_flight_check_releases_the_claim_without_a_result` (S9b), `::sigint_during_an_in_flight_check_releases_the_claim_without_a_result` | done |
| `::test_result_finishing_during_grace_is_recorded` | `::a_result_finishing_within_the_grace_is_recorded` | done |
| `::test_hard_kill_still_reclaims_and_alerts` | `::sigkill_leaves_the_claim_and_the_next_start_reclaims_it_after_the_lease` (a second start within the lease leaves the claim; after the lease: one `stale_processing_lease` result, the incident, exactly one `stale_processing_lease_batch` alert in the `--shadow` machine line) | done |
| `::test_finished_check_persists_while_another_check_stays_in_flight`, `::test_uninterruptible_executor_does_not_hold_process_exit` | `runner/tests.rs`, `collector/tests.rs` (S9a/S9b: intake stop, abandoned batch); `shutdown_background` in `app.rs` | done |
| idle shutdown is prompt (PLAN.md 7.3) | `::an_idle_agent_shuts_down_promptly` | done |
| `tests/e2e/cleaner_e2e_test.py::test_cleaner_integration` | `::the_cleaner_deletes_expired_results_and_sessions`; batch draining and the cap: `cleaner/tests.rs` (S9a) | done |
| `tests/e2e/collector_e2e_test.py::test_agent_executes_checks`, `e2e_test.py` | `::the_agent_runs_checks_and_shuts_down_on_sigterm` (S9b) and the parity harness | done |
| `tests/e2e/test_dns_checks.py` (mocked resolver through the message bus) | `dns/tests.rs` (S5b) and the parity harness's DNS checks against a fake nameserver | done |
| offline parity harness (PLAN.md 7.4): the Python and the Rust agent on one corpus | `agent-rs/parity/run_parity.py` (`just rs-parity`, CI job `parity`); its parsers, masks and fake scripts: `tests/unit/test_agent_rs_parity.py` | removed 2026-10-25 (Python fallback retired; see git history) |
| shadow run tooling (PLAN.md 9.1): copy preparation, recorder, comparison report | `tests/unit/test_agent_rs_shadow.py` (prepare on a schema-fixture database, recorder ticks, disagreements/key differences/alert counts with and without B0/stuck claims/cleaner findings) | removed 2026-10-25 (Python fallback retired; see git history) |
| `run-check` (PLAN.md 7.4): read-only, no lock, no persistence, disabled checks run, `--imap-no-delete` | `::run_check_prints_one_result_without_writing_the_database`, `::run_check_leaves_an_untouched_database_unmodified`; `run_check.rs` unit tests; `nyxmon-store/tests/checks.rs::read_check_loads_one_row_read_only` | done |

## Later slices

| Python test file | Rust counterpart | Slice | Status |
| --- | --- | --- | --- |
| `tests/adapters/test_site_connectivity_persistence.py` (payload codec) | S4 payload codec | S4 | pending |
| `tests/unit/test_notification_dampening.py`, `test_notification_reminders.py`, `test_notification_delivery_retry.py` (decision parts) | `decision.json`, `policy.json` | S3 | pending |
| `tests/unit/test_notification_suppression.py` (details and requests) | `suppression_rules.json` | S3 | shared with Python |
| `tests/unit/test_site_dependency.py` | `site_dependency.json` | S3 | pending |
| `tests/unit/test_site_connectivity_holds.py` (snapshot) | `site_snapshot.json` | S3 | pending |
| `tests/unit/test_site_connectivity_observer.py` (state machine) | `site_replay/*.json` | S4 | pending |
| `tests/unit/test_tcp_executor.py`, `test_tcp_config.py`, `test_ping_executor.py` | see the S6 section above | S6 | done |
| `tests/unit/test_telegram_notification.py`, `test_telegram_markdown_escape.py`, `test_opsgate_notification.py` | `telegram.json`, `opsgate.json`, fake servers (section S8 above) | S8 | done |
| `tests/unit/test_site_connectivity_holds.py`, `test_site_connectivity_observer.py` (runtime) | `nyxmon-agent` site tests (section S11 above) | S11 | done |
| `tests/e2e/test_graceful_shutdown.py`, `collector_e2e_test.py`, `cleaner_e2e_test.py`, `e2e_test.py`, `test_dns_checks.py` | process e2e (`crates/nyxmon-agent/tests/`) and parity harness (S12 section above) | S12 | done |
| `tests/unit/repositories/in_memory_*` | — | — | n/a (in-memory store is not ported, PLAN.md 1.2) |
| `tests/unit/test_check_management_cli.py`, `models_test.py` (Django-side helpers) | — | — | n/a (`add-check`/`show-checks` are not ported) |
| `tests/dashboard/*`, `test_production_*.py` | — | — | n/a (Django dashboard, unchanged) |


## Bounded HTTP decoding regressions

- `decode::tests::optional_gzip_headers_are_bounded_across_frames` streams
  unterminated synthetic FNAME/FCOMMENT headers and checks retained byte bounds.
- `valid_optional_gzip_headers_still_decode` covers filename/comment/extra fields
  with one-byte, split and complete frames.
- `inflaters_stop_before_exceeding_the_output_allowance` covers high-ratio
  gzip/zlib/raw streams and checks the inflater's actual output counter.
- `each_stacked_stage_and_identity_have_cumulative_allowances` and
  `exact_output_limits_allow_trailers_and_split_frames` pin stacked and plain
  limits, exact-size completion and normal decoding.
- `http_client::tests::intermediate_decoding_and_discard_mode_obey_output_budgets`
  drives the production HTTP caller with synthetic loopback responses, including
  an intermediate stream larger than a final small response and discard mode.

- `tiny_header_frames_use_bounded_amortized_reservations` counts buffer capacity
  changes for one-byte frames rather than relying on platform timing.


## Bounded outbound waits

- `http_client::tests::redirect_bodies_cannot_delay_following_or_the_redirect_limit`
  scripts a continuously trickling 302 and an endless redirect chain. The final
  header-only HTTP check still finishes without reading a body. Existing
  redirect destination, credentials and cookie fixtures remain in force.
- `http::budget_tests::declared_and_chunked_responses_are_capped_without_echoing_content`
  checks notifier limits and generic errors; peers verify connection closure.
- `whole_call_deadline_stops_a_continuously_progressing_response` checks total
  time independently of socket progress. `exact_cap_and_small_error_responses_still_succeed`
  preserves normal and exact-cap bodies. Fixtures use ephemeral loopback peers.
- Notifier integration regressions `whole_call_deadline_bounds_progressing_notifications`
  and `progressing_notifications_within_the_total_budget_are_delivered` exercise
  delivery/log behavior; ordinary stalled reads retain their `ReadTimeout` class.
- `one_byte_chunked_frames_use_one_bounded_response_allocation` verifies the
  notifier preallocates its small cap once rather than reserving per tiny frame.

## Startup scheduling/retention domains

- `cli::scheduling_tests` rejects zero/negative values, including when cleaning is disabled.
- `cleaner::tests::invalid_retention_or_interval_never_reaches_the_pruner` and
  `nyxmon-store/tests/cleaner.rs::invalid_retention_preserves_results_and_expired_sessions`
  guard direct callers before mutation. Existing backlog/positive-interval fake-time
  tests preserve ordinary pruning and spaced cycles.
- `app::tests::invalid_programmatic_configuration_fails_before_opening_the_database`
  guards application callers before database access or task startup.

## Task supervision and probe joins

- `supervision::tests` injects collector panic, early observer/cleaner return,
  normal signal-style shutdown, intentional abort, panic during drain and a
  wedged collector using paused time. All tasks run through the application seam.
- `site::tests::probe_panics_are_internal_evidence_without_payloads` distinguishes
  panic, negative answer and round deadline while another probe completes; no
  panic sentinel enters observer outcomes or structured diagnostics.
- Existing binary SIGTERM/SIGINT tests retain successful process exit and leases.

- `app::tests::database_failure_keeps_its_diagnostic_after_task_completion`
  preserves the DB-actor cause; the D-19 restore regression now supervises the
  real observer task and requires process failure. The supervision tests also
  cover a normal observer return racing intentional shutdown.

- `supervision::tests::panic_payloads_never_reach_real_stderr` captures subprocess
  stderr with backtraces enabled for invented executor, observer, cleaner and
  main-thread panics. It uses the command startup logging installation, the real
  run-check runner and task supervisor; payloads/backtraces never escape, executor
  error results remain intact and required-task panics exit unsuccessfully.

## Definition publication regressions

- `nyxmon-store/tests/persist.rs::changed_definitions_drop_samples_and_settle_only_the_old_claim`
  checks definition edits on real temporary SQLite connections, preserved alert
  state/schedules, result-only persistence and newer-claim ownership.
- `::superseded_fallback_cannot_create_or_change_a_hold_marker` verifies the
  transition-free fallback neither stamps a hold nor creates alert state.
- `::definition_comparison_accepts_unchanged_json_with_different_spacing` checks
  decoded JSON equality across whitespace, Unicode escapes and key order.
- `nyxmon-agent/src/runner/tests.rs::a_definition_edited_during_a_probe_cannot_publish_or_notify`
  defers a synthetic executor, edits URL/data/type/interval/disabled or deletes
  through a second SQLite connection, then resumes through the real result
  handler and store. An unchanged control publishes and notifies normally.


## Round 135 — shared resolver admission

- `site::tests::http_and_site_resolution_share_cancelled_jobs_capacity` occupies
  all 16 production resolver slots with stalled closures, cancels their callers,
  then repeats real HTTP and site DNS probes against localhost. Both time out
  without bypassing admission and recover after releasing the jobs.
- `net::tests` also exercises queued and running closure ownership after cancellation.


## Round 135 — nonblocking diagnostic delivery

- `logging::tests::unread_stderr_keeps_both_workers_timers_and_sigterm_live`
  runs the real subscriber in a subprocess with an unread stderr pipe, submits
  over 32 MiB from two Tokio workers, checks loss accounting, heartbeat and probe
  timeout completion, sends SIGTERM, and verifies bounded writer shutdown.
- `logging::tests::stderr_records_are_bounded_and_cannot_forge_lines` and
  `supervision::tests::panic_payloads_never_reach_real_stderr` retain the framing
  and payload-free panic contracts with explicit asynchronous writer retirement.

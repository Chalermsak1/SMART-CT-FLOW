# Hazard log

> **Status: draft, 17 Dec 2026, prepared by the development team.** No clinical safety officer has reviewed or
> signed it, and no hospital has added its local hazards. It follows the structure of a clinical risk
> management file in the style of the NHS DCB0129 (manufacturer) and ISO 14971 approach. It is not a claim of
> conformity with either. The ratings are the developers' estimates for a prototype on synthetic data, not
> measurements. A deploying hospital would re-rate them and add its own hazards and controls (DCB0160-style).
> What the system is for is in [INTENDED_USE.md](INTENDED_USE.md).

Every software control below names the automated test that checks it. Backend tests are in `backend/app/tests/`
and run with the backend suite; `test_hazard_log.py` fails if a test named here no longer exists. A control
without a test says so.

## How risk is rated

**Severity**, the worst credible outcome for a patient:

| Severity | Meaning here |
|---|---|
| Minor | Inconvenience; no effect on care |
| Significant | A routine examination delayed; distress; no harm expected |
| Considerable | An urgent examination delayed, or an avoidable repeat scan or contrast dose; temporary harm possible |
| Major | Time-critical care delayed or an unsafe examination performed; permanent harm possible |
| Catastrophic | Death, or permanent harm to several patients |

**Likelihood** that the hazard leads to that outcome: very low, low, medium, high, very high.

**Risk** from the matrix below: 1 acceptable; 2 acceptable when further reduction is impractical; 3 undesirable,
accepted only with a clinical safety officer's agreement; 4 must be reduced; 5 unacceptable.

| Likelihood \ Severity | Minor | Significant | Considerable | Major | Catastrophic |
|---|---|---|---|---|---|
| Very high | 3 | 4 | 4 | 5 | 5 |
| High | 2 | 3 | 3 | 4 | 5 |
| Medium | 2 | 2 | 3 | 3 | 4 |
| Low | 1 | 2 | 2 | 3 | 4 |
| Very low | 1 | 1 | 2 | 2 | 3 |

*Initial* is the risk without the controls listed; *residual* is with them.

## Summary

| ID | Hazard | Severity | Initial | Residual | Status |
|---|---|---|---|---|---|
| H-01 | Emergency CT delayed while its routing waits for approval | Major | 3 | **3** | Open: A-09 |
| H-02 | Emergency routed to a room where it reaches CT later than it could | Considerable | 3 | 2 | Needs local validation |
| H-03 | An active scan interrupted, or a patient moved mid-procedure, by a re-plan | Considerable | 3 | 2 | Controlled |
| H-04 | Emergency approved onto a room that went down after the proposal | Major | 3 | 2 | Controlled |
| H-05 | A plan approved against an out-of-date schedule | Considerable | 3 | 2 | Controlled |
| H-06 | A booked patient forgotten, moved without notice, or pushed back again and again | Considerable | 3 | 2 | Controlled; A-11 |
| H-07 | Contrast given before the safety checks are done | Major | 3 | **3** | Open: A-07 |
| H-08 | Room-time predictions wrong, or their ranges too narrow | Significant | 3 | 2 | Controlled; A-02 |
| H-09 | Transfer ETA wrong: no room ready, or a room held idle | Considerable | 3 | 2 | Controlled; A-02 |
| H-10 | A pre-alert holds a room for a patient who does not come, or misreports door-to-CT | Significant | 2 | 2 | Controlled |
| H-11 | The wrong patient scanned from the worklist | Major | 3 | 2 | Open: A-08 |
| H-12 | A room shown busy or free when it is not | Significant | 2 | 2 | Controlled |
| H-13 | A critical notification is not seen | Major | 3 | **3** | Open: A-09 |
| H-14 | A change approved by someone who should not approve it | Major | 3 | **3** | Open: A-03, A-04 |
| H-15 | Shadow Mode output applied, or taken for the live plan | Considerable | 2 | 2 | Controlled |
| H-16 | Simulated or offline-demo data taken for the real department | Major | 3 | **3** | Open: A-05 |
| H-17 | The software is unavailable | Considerable | 3 | 2 | Deployer: A-09 |
| H-18 | Proposals accepted without being checked (automation bias) | Major | 3 | **3** | Open: A-04 |
| H-19 | Reported information mistaken for checked information | Major | 3 | **3** | Open: A-12 |
| H-20 | A referral reply read wrongly or saved to the wrong patient | Major | 3 | 2 | Controlled; A-12 |

Seven hazards remain at 3 and block any clinical use until their actions are closed or a clinical safety officer
accepts them.

## Hazards

### H-01 Emergency CT delayed while its routing waits for approval

- **Causes.** No approver free or present; the notification missed (H-13); the approver unsure and waiting.
- **Effect.** Door-to-CT for a stroke or pulmonary embolism lengthens while the room is not held.
- **Software controls.**
  - Registering an emergency sends a critical notification, *approve routing to CT-n* (no dedicated test), and
    the case stays in the approvers' pending list, also when another approval replaces its proposal
    (`test_emergency_routing.py::test_emergency_proposal_invalidated_by_another_approval_is_reproposed`).
  - Readiness work (IV line, screening, transport preparation) goes ahead while the routing waits
    (`test_prealert.py::test_readiness_work_runs_while_the_routing_awaits_approval`).
  - The software does not stand between the patient and the scanner. In a scanner-driven room an unplanned scan
    is followed, not blocked (`test_dicom_workflow.py::test_unscheduled_procedure_keeps_the_room_busy`).
  - A routing that waits longer than the department's time (default 3 minutes, set from 1 to 30 on the
    department rules page, audited) repeats its critical alert at each multiple of that time and asks any other
    radiologist or chief radiographer on duty to decide. Escalating never approves, rejects or changes the
    proposal; a re-preview does not restart the wait, a rejection does
    (`test_approval_escalation.py::test_an_unapproved_routing_escalates_at_the_set_time_and_each_multiple_without_deciding_it`,
    `test_approval_escalation.py::test_escalation_stops_once_the_routing_is_approved`,
    `test_approval_escalation.py::test_the_wait_restarts_after_a_rejection_but_not_after_a_re_preview`,
    `test_approval_escalation.py::test_the_department_sets_the_escalation_time_within_limits_and_it_is_audited`).
    Restarting the wait on every re-preview, or repeating the alert within one level, made these tests fail
    (mutation check, 21 Dec 2026).
  - The emergency board shows how long the routing has waited, in red with the second-approver line once past
    the department's time (`test_approval_escalation.py::test_the_board_shows_when_the_wait_started`,
    `src/components/backend/EmergencyBoard.test.tsx`).
- **Hospital controls.** The fast-track by phone stays the default; staff never wait for the software to take a
  patient to CT. The department decides who is on duty to approve, and sets its escalation time.
  - How long each emergency routing waited for its decision is recorded and reported, with the number past the
    department's time and the alerts repeated
    (`test_approval_measures.py::test_the_report_counts_each_outcome_the_emergency_waits_and_who_decided`).
- **Gaps.** The repeated alert reaches only open browsers (A-09).
- **Risk.** Major; medium → low. Residual **3**.

### H-02 Emergency routed to a room where it reaches CT later than it could

- **Causes.** Wrong room-time predictions; another emergency already queued; the solver cut short.
- **Effect.** Minutes lost in time-critical care.
- **Software controls.**
  - A clearly free room wins; when both rooms finish close together, readiness and changeover decide
    (`test_emergency_routing.py::test_case1_routes_to_machine_free_clearly_earlier`,
    `test_emergency_routing.py::test_case2_tie_broken_by_readiness_when_door_to_ct_within_tolerance`).
  - Emergencies already queued keep their place and are counted
    (`test_emergency_routing.py::test_analysis_accounts_for_emergencies_already_queued`).
  - The optimiser is never worse than the simple rule for emergencies, also when it runs out of time, and never
    starts before the room is free
    (`test_emergency_routing.py::test_cpsat_never_worse_than_greedy_for_emergencies_under_short_time_limits`,
    `test_emergency_routing.py::test_emergencies_keep_priority_when_the_first_solver_stage_times_out`,
    `test_emergency_routing.py::test_cpsat_respects_analysis_and_never_starts_before_room_is_free`).
  - The approver sees P50 and P90 door-to-CT for every room and the reasons, and can re-preview on another room
    (no dedicated test for the re-preview).
- **Evidence.** In the simulation the routing reaches CT about 1.4 minutes sooner on average than a strong
  department, but later on 42–57 of 200 days per scenario ([BENEFIT.md](BENEFIT.md)). Not measured on real data.
- **Risk.** Considerable; medium → low. Residual 2, to be confirmed by retrospective and silent evaluation.

### H-03 An active scan interrupted, or a patient moved mid-procedure, by a re-plan

- **Causes.** A re-plan or an emergency moves the patient already in the room; a room marked down mid-scan.
- **Effect.** A repeat scan or contrast dose; a patient left on the table.
- **Software controls.**
  - Plans lock started exams on their room, and an emergency waits for the active scan to finish
    (`test_active_scan_protection.py::test_plans_lock_started_exams_on_their_machine`,
    `test_active_scan_protection.py::test_emergency_waits_for_active_scan_to_finish`).
  - Marking a room down does not end the scan in it
    (`test_active_scan_protection.py::test_machine_down_does_not_abort_active_scan`).
  - A started exam cannot be cancelled or reprioritised
    (`test_active_scan_protection.py::test_started_exam_cannot_be_cancelled_or_reprioritised`).
  - A proposal never shows the next patient starting inside an active exam
    (`test_active_scan_protection.py::test_a_proposal_never_shows_the_next_patient_starting_inside_an_active_exam`).
  - A scanner's own report protects the scan it describes
    (`test_dicom_workflow.py::test_scanner_reports_drive_the_room_and_the_active_scan_is_protected`).
  - Approval is refused if a patient started on another room after the preview: here the CT-2 scanner starts a
    patient the proposal put in CT-1, and nothing is committed
    (`test_dicom_workflow.py::test_an_approval_is_refused_when_a_patient_started_in_another_room_after_the_preview`).
    Disabling the check made the test fail: the stale proposal was approved (mutation check, 21 Dec 2026).
- **Risk.** Considerable; medium → very low. Residual 2.

### H-04 Emergency approved onto a room that went down after the proposal

- **Causes.** A breakdown between the proposal and its approval.
- **Effect.** The patient is sent to a room that cannot scan.
- **Software controls.**
  - The approval is refused with a safety error naming the room
    (`test_emergency_routing.py::test_an_emergency_is_not_approved_onto_a_room_that_broke_after_the_proposal`).
  - A room that is down is not recommended
    (`test_emergency_routing.py::test_down_machine_is_not_recommended`).
  - Marking a room down proposes a downtime re-plan (`test_scenarios_engine.py::test_machine_downtime_scenario`);
    in the simulation, an emergency already routed to a room that breaks is re-routed
    (`test_benefit.py::test_an_emergency_routed_to_a_room_that_then_breaks_is_rerouted`).
- **Risk.** Major; low → very low. Residual 2.

### H-05 A plan approved against an out-of-date schedule

- **Causes.** Two approvers at once; a change between preview and approval; a double click.
- **Effect.** A schedule nobody looked at becomes active; an emergency proposal silently dropped.
- **Software controls.**
  - Approval needs the permission and the current schedule version; a second approval against the same version
    is refused as stale
    (`test_versioning_approval.py::test_approve_requires_permission_and_current_version`,
    `test_versioning_approval.py::test_concurrent_proposals_second_approval_is_stale`).
  - A repeated approval is idempotent, and a rejected plan cannot then be approved
    (`test_versioning_approval.py::test_reject_and_idempotent_approval`).
  - An emergency proposal made stale by another approval is proposed again, not lost
    (`test_emergency_routing.py::test_emergency_proposal_invalidated_by_another_approval_is_reproposed`).
  - Rolling back creates a new version; versions are never edited
    (`test_versioning_approval.py::test_rollback_creates_new_version`,
    `test_versioning_approval.py::test_assignments_and_plan_content_are_immutable`).
- **Risk.** Considerable; medium → very low. Residual 2.

### H-06 A booked patient forgotten, moved without notice, or pushed back again and again

- **Causes.** Emergencies and re-plans re-time the list; an exam created between preview and approval; a busy
  day that cannot fit. This is the risk FDA lists for triage software: other patients deprioritised.
- **Effect.** A delayed examination; a patient waiting without being told.
- **Software controls.**
  - Every patient is scheduled exactly once (`test_queue_allocation.py::test_every_patient_scheduled_once_without_conflicts`);
    an exam left in no queue after an approval gets a covering proposal
    (`test_transfers.py::test_accepted_transfer_is_not_orphaned_when_its_proposal_expires`).
  - The approver sees how many patients a proposal re-times, by how much on average and at most (no dedicated
    test).
  - The OPD or ward team of a booked patient moved by 10 minutes or more is notified
    (`test_versioning_approval.py::test_booked_patients_moved_ten_minutes_or_more_are_told`).
  - Clinical priority is changed only by a radiologist (or administrator), with a reason, and is never assigned
    automatically from referral urgency or patient category
    (`test_api_security.py::test_only_authorised_staff_set_clinical_priority_or_approve_an_emergency`,
    `test_transfers.py::test_clinical_priority_is_never_assigned_automatically`).
  - A busy day is not crammed, and a list that does not fit says when it will end
    (`test_benefit.py::test_a_busy_day_is_not_booked_so_tight_that_routine_waits_double`,
    `test_department_hours.py::test_a_day_that_does_not_fit_tells_the_approver_when_its_plan_ends`).
- **Evidence.** In the simulation, emergencies push back about as many routine patients as in a strong
  department (`test_benefit.py::test_routine_patients_delayed_by_emergencies_are_counted_against_the_same_day_without_them`,
  [BENEFIT.md](BENEFIT.md)).
- **Gaps.** No limit on how often or how far one patient is pushed back over a day (A-11).
- **Risk.** Considerable; medium → low. Residual 2.

### H-07 Contrast given before the safety checks are done

- **Causes.** The fast-track pushes the patient into the room; a readiness item marked done by mistake; the
  stroke pathway's default of not waiting for eGFR.
- **Effect.** Contrast reaction or kidney injury.
- **Software controls.**
  - The scan waits until the contrast screen, IV line and eGFR are reported; only a radiologist may waive the
    eGFR wait
    (`test_prealert.py::test_readiness_items_delay_the_scan_until_reported_and_only_a_radiologist_waives_egfr`).
  - The stroke pathway does not wait for eGFR and says so on the board
    (`test_prealert.py::test_the_stroke_pathway_does_not_wait_for_egfr_and_says_so`).
  - eGFR from a referral is read under every common LOINC code
    (`test_fhir.py::test_eGFR_is_read_under_every_common_LOINC_code`).
- **Hospital controls.** The radiographer's contrast screen before injection; the software is not the check.
  - What each pathway waits for (a kidney result; items reported, or checked against the original) is the
    department's rule, set by a radiologist and audited with the values before and after; it applies to patients
    registered after the change, and a later change never turns an item that was not awaited into "ready"
    (`test_department_rules.py::test_radiologist_changes_a_pathway_rule_and_it_applies_to_new_cases`,
    `test_department_rules.py::test_rule_change_is_audited_with_before_and_after`,
    `test_department_rules.py::test_only_department_settings_holders_edit_rules`).
  - Until the department saves its own rules the screen says the defaults are examples it must confirm
    (`test_department_rules.py::test_default_rules_reproduce_current_behaviour`).
- **Gaps.** The defaults, including the stroke pathway's, are our assumption until the hospital confirms them (A-07).
- **Risk.** Major; medium → low. Residual **3**.

### H-08 Room-time predictions wrong, or their ranges too narrow

- **Causes.** A department unlike the synthetic one; drift (new protocols, staff, scanners); too few completed
  scans to calibrate.
- **Effect.** Plans too tight or too loose; delays and overtime; staff trusting times that are wrong.
- **Software controls.**
  - Predictions come with P80/P90 ranges, and their accuracy is reported: typical error, bias, coverage
    (`test_predictions.py::test_accuracy_reports_how_the_active_model_is_calibrated`).
  - Live recalibration from completed scans (`test_predictions.py::test_live_recalibration_is_idempotent`), and
    an import of the department's own room times checked on its later 30% before it is applied
    (`test_local_calibration.py::test_preview_recovers_a_departments_own_durations_on_a_later_holdout`).
  - The day plan keeps a margin and never books tighter than P50 × 1.15
    (`test_queue_allocation.py::test_day_plan_turns_spare_hours_into_slack_but_never_plans_past_the_target`).
- **Evidence.** In the simulation, if real durations run 20% longer than predicted, routine waits become longer
  than in a strong department ([BENEFIT.md](BENEFIT.md)).
- **Gaps.** Accuracy is reported but never alerts, and not per room, protocol or time of day (A-02).
- **Risk.** Significant; high → medium. Residual 2.

### H-09 Transfer ETA wrong: no room ready, or a room held idle

- **Causes.** No vehicle tracking; traffic; departure later than announced.
- **Effect.** A transfer patient waits for a room, or a room waits empty while others queue.
- **Software controls.**
  - CT-ready time is arrival plus the department's own preparation
    (`test_predictions.py::test_eta_ct_ready_is_arrival_plus_internal_prep`), and each ETA says where its speed
    comes from (`test_empirical_profiles.py::test_eta_note_names_the_source_of_its_base_speed`).
  - An ETA update re-plans (`test_scenarios_engine.py::test_delayed_transfer_scenario_updates_eta`); manual ETA
    updates, manual arrival and cancellation with a reason are supported, with happened-at separated from
    recorded-at (`test_transfers.py::test_transfer_manual_eta_manual_arrival_and_cancel`,
    `test_transfers.py::test_happened_at_is_separated_from_recorded_at`); an accepted
    transfer is never left out of the queue
    (`test_transfers.py::test_accepted_transfer_is_not_orphaned_when_its_proposal_expires`).
- **Gaps.** The ETA model is not calibrated: in the simulation its P80 held for 71% of transfers (A-02). No GPS.
- **Risk.** Considerable; medium → low. Residual 2.

### H-10 A pre-alert holds a room for a patient who does not come, or misreports door-to-CT

- **Software controls.**
  - Standing an alert down releases the held room (`test_prealert.py::test_standing_down_a_prealert_releases_the_held_room`).
  - Door-to-CT is measured from the actual arrival, never the announced time
    (`test_prealert.py::test_an_approved_prealert_holds_the_room_and_door_to_ct_starts_at_the_actual_arrival`,
    `test_prealert.py::test_eta_updates_and_the_manual_arrival`).
  - A held room goes to the emergency once it is ready, not to a routine patient
    (`test_prealert.py::test_a_held_room_goes_to_the_emergency_once_it_is_ready_not_to_a_routine_patient`).
- **Risk.** Significant; medium → low. Residual 2.

### H-11 The wrong patient scanned from the worklist

- **Causes.** The worklist shows a plan that was never approved; the pseudonym confused with another patient;
  a room released for the wrong patient.
- **Effect.** Radiation and contrast for the wrong patient; a missed scan for the right one.
- **Software controls.**
  - The worklist serves the approved schedule only (`test_dicom_workflow.py::test_worklist_serves_the_approved_schedule_only`)
    and carries the pseudonym only (`test_dicom.py::test_worklist_item_carries_the_schedule_and_only_the_pseudonym`).
  - A room is released only for the patient actually in it; a released patient goes back to the queue
    (`test_room_release.py::test_a_scan_the_scanner_never_closed_is_flagged_and_can_be_released`,
    `test_room_release.py::test_released_unscanned_patient_goes_back_to_the_queue`).
- **Hospital controls.** Positive patient identification at the scanner by the hospital's own procedure.
- **Gaps.** A clinical worklist needs real demographics from the RIS, which this prototype does not have; how
  identity reaches the scanner is not designed (A-08).
- **Risk.** Major; low → very low with A-08. Residual 2 once A-08 is done.

### H-12 A room shown busy or free when it is not

- **Causes.** The scanner never reports the end of a procedure; a message lost or malformed.
- **Software controls.**
  - An unclosed procedure is flagged after its P90 plus 10 minutes and staff can release it
    (`test_room_release.py::test_a_scan_the_scanner_never_closed_is_flagged_and_can_be_released`).
  - Discontinued scans go back to staff; unplanned procedures keep the room busy; the next procedure closes a
    room still in turnover; malformed messages get DICOM error codes
    (`test_dicom_workflow.py::test_discontinued_scan_goes_back_to_staff`,
    `test_dicom_workflow.py::test_unscheduled_procedure_keeps_the_room_busy`,
    `test_dicom_workflow.py::test_next_procedure_closes_a_room_still_in_turnover`,
    `test_dicom_workflow.py::test_mpps_errors_use_dimse_status_codes`).
  - In production only listed scanners may connect (`test_dicom_workflow.py::test_production_requires_a_scanner_allow_list`).
- **Risk.** Significant; medium → low. Residual 2.

### H-13 A critical notification is not seen

- **Causes.** The browser closed; the WebSocket or Redis down; too many notifications.
- **Effect.** An emergency waits for approval (H-01); a moved patient is not told (H-06).
- **Software controls.**
  - Notifications are stored and retried with back-off, then marked undelivered
    (`test_notifications_ws.py::test_retry_with_backoff_then_undelivered_without_clients`); duplicates update in
    place instead of piling up (`test_notifications_ws.py::test_dedup_and_update_in_place`); each role gets its
    own audience (`test_notifications_ws.py::test_audience_filtering_and_read_state`).
  - If Redis fails, delivery falls back to the local process
    (`test_ws_hub.py::test_redis_publish_failure_falls_back_to_local_delivery`; runs only with a disposable
    Redis, `SMARTCT_TEST_REDIS_URL`, and is skipped in the default run).
  - The header shows whether the server is connected (no dedicated test).
  - An emergency routing left waiting repeats its alert at the department's set time (H-01).
- **Gaps.** No channel outside the browser (phone, pager) (A-09).
- **Risk.** Major; medium → low. Residual **3**.

### H-14 A change approved by someone who should not approve it

- **Causes.** Roles broader than the department's policy; a shared or unattended session; a stolen token.
- **Software controls.**
  - Role-based permissions, with denials audited (`test_api_security.py::test_role_permissions`); clinical
    priority and emergency approval refused to other roles
    (`test_api_security.py::test_only_authorised_staff_set_clinical_priority_or_approve_an_emergency`).
  - Every decision audited with user and role in an append-only audit trail that blocks ORM and SQL updates/deletes
    (`test_api_security.py::test_audit_trail_records_decisions`,
    `test_api_security.py::test_audit_log_is_append_only_across_orm_sql_and_api`; on PostgreSQL, whether the database
    was migrated or created, `test_schema_upgrade.py::test_audit_log_is_append_only_on_postgres_whether_migrated_or_created`,
    which runs only against a disposable PostgreSQL and was run on 20 Dec 2026);
    referral acceptance is restricted to receiving-hospital staff and requires a named deciding physician
    (`test_transfers.py::test_only_receiving_hospital_staff_may_accept_and_must_name_deciding_physician`);
    analysts see no clinical fields (`test_api_security.py::test_clinical_fields_redacted_for_analyst`).
  - The session cookie is out of reach of page scripts, changes need its CSRF token, the WebSocket refuses
    tokens in the URL and invalid tokens
    (`test_cookie_session.py::test_cookie_login_keeps_the_token_out_of_reach_of_page_scripts`,
    `test_cookie_session.py::test_changes_through_the_cookie_need_the_sessions_csrf_token`,
    `test_notifications_ws.py::test_websocket_refuses_token_in_url`,
    `test_notifications_ws.py::test_websocket_rejects_invalid_token`).
  - A production server refuses to start with the published demo password or without a token secret of at
    least 32 characters; secrets come from the environment
    (`test_api_security.py::test_production_refuses_the_published_password_and_a_missing_or_short_secret`).
  - Signing out ends every session of that user on the server, by bearer token or cookie: a copied cookie or a token
    left on a shared computer stops working (`test_signout.py::test_logout_revokes_the_token_everywhere`,
    `test_signout.py::test_cookie_logout_revokes_the_cookie_session`). The sign-out is audited
    (`test_signout.py::test_logout_is_audited`).
  - Shared computers sign themselves out after a period without activity that the department sets (5–120 minutes,
    default 15), with a one-minute warning
    (`test_signout.py::test_idle_signout_setting_is_bounded_audited_and_sent_to_every_user`, `useIdleSignOut.test.ts`).
- **Gaps.** A session that is never signed out stays valid for up to 8 hours; no second factor for approvers
  (A-03). The radiographer role and the administrator can approve, whatever the department's policy (A-04).
- **Risk.** Major; medium → low. Residual **3**.

### H-15 Shadow Mode output applied, or taken for the live plan

- **Software controls.** Shadow runs read the live state without changing it, any write is blocked, and a result
  cannot be marked committed (`test_shadow_mode.py::test_shadow_runs_do_not_modify_operations`,
  `test_shadow_mode.py::test_guard_blocks_writes`, `test_shadow_mode.py::test_shadow_results_cannot_be_marked_committed`).
- **Risk.** Considerable; low → very low. Residual 2.

### H-16 Simulated or offline-demo data taken for the real department

- **Causes.** The prototype runs on a simulated clock; when the server cannot be reached the interface falls
  back to an offline demo generated in the browser; simulation controls are in the same interface.
- **Effect.** Staff act on a queue that is not their department's.
- **Software controls.** The interface labels the offline demo (checked by `e2e/demo.e2e.mjs`), shows a
  *Synthetic data* badge and says the server runs a simulated clock.
  - A clinical build (`npm run build:clinical` with `SMARTCT_CLINICAL_MODE=true` on the server) has no offline demo,
    no simulation or traffic controls, no demo accounts and no Digital Twin tab; when the server cannot be reached
    it says so instead of showing a demo (`src/lib/build.test.tsx`). The server refuses the clock, scenario and
    traffic controls (`test_clinical_mode.py::test_simulation_controls_refused_in_clinical_mode`,
    `test_clinical_mode.py::test_traffic_report_refused_in_clinical_mode`), will not start with the published
    password, and runs the clock at real speed
    (`test_clinical_mode.py::test_clinical_mode_refuses_the_published_password_and_runs_the_clock_at_real_speed`).
- **Gaps.** The clinical build still runs the synthetic day: patients, arrivals and scan ends are simulated, and the
  clock is the simulated clock running at real speed. Running on the real clock with events entered by staff or
  reported by the scanners is Stage 2 (A-05).
- **Risk.** Major; medium → low for the controls and the offline demo. Residual **3** until A-05 is finished.

### H-17 The software is unavailable

- **Causes.** Server, database or network failure; an update.
- **Software controls.** It does not control scanners, so scanning goes on without it; state is kept in the
  database and the plan is versioned.
- **Software controls (added).** A printable downtime list: each room's approved queue in order, the incoming
  referrals and pre-alerts with ETA and its source, blank columns for arrival, scan start and initials, stamped
  with the time it was printed. It prints from the last list the browser received, so it still works when the
  server has just gone down (`src/components/backend/DowntimeSheet.test.tsx`).
- **Hospital controls.** A downtime procedure: the paper or RIS list, and the phone fast-track (A-09). Printing the
  list at the start of each shift, and who keeps it, is the department's decision.
- **Risk.** Considerable; medium → low with A-09. Residual 2.

### H-18 Proposals accepted without being checked (automation bias)

- **Causes.** Time pressure; proposals that are usually right; a busy approver.
- **Effect.** A wrong routing or a harmful re-plan approved. Wrong advice is followed often enough to matter: in
  one systematic review, incorrect decision support raised commission errors by 26% (Goddard et al., JAMIA 2012).
- **Software controls.**
  - Nothing changes until an explicit approval; each emergency needs its own
    (`test_versioning_approval.py::test_optimizer_only_proposes_until_approved`,
    `test_scenarios_engine.py::test_multi_emergency_each_requires_approval`).
  - The reasons, the per-room options and their uncertainty are shown, and rejecting needs a reason (no
    dedicated test).
  - What happens to each proposal is recorded and reported for the day, in counts and minutes with no patient
    identifiers: approved, rejected, rolled back, replaced before a decision or still waiting, by kind and by the
    role that decided; rooms staff forced away from the software's pick; and approvals made within 10 seconds of
    the proposal, shown as a prompt to look rather than as proof that a proposal was not checked
    (`test_approval_measures.py::test_exact_counts_and_waits_on_hand_built_rows`,
    `test_approval_measures.py::test_a_room_forced_away_from_the_software_pick_is_recorded_as_an_override`,
    `test_approval_measures.py::test_an_approval_within_seconds_of_its_proposal_is_counted_as_quick`,
    `test_approval_measures.py::test_the_report_needs_the_analytics_permission`,
    `src/components/backend/ApprovalMeasuresPanel.test.tsx`).
- **Hospital controls.** The department reviews the approval measures at its safety meeting.
- **Gaps.** The measures show patterns, not whether a given proposal was checked. Who may approve is not yet the
  department's choice (A-04).
- **Risk.** Major; medium → medium. Residual **3**.

### H-19 Reported information mistaken for checked information

- **Causes.** An answer passed on by phone, LINE or the crew is taken as the referral paper's; "not known" read
  as "no"; a correction after arrival missed.
- **Effect.** Contrast given to a patient with a reaction or kidney disease nobody confirmed.
- **Software controls.**
  - Every readiness item starts as *Not known*, and an answer of "not known" is kept as such, never stored or
    shown as "no" (`test_readiness_facts.py::test_every_item_starts_not_known`,
    `test_readiness_facts.py::test_unknown_answer_stays_not_known_and_never_no`).
  - Each item says whether it was reported (by which channel, who entered it, when it happened and when it was
    entered) or checked against the original, and who checked it
    (`test_readiness_facts.py::test_report_then_check_moves_reported_to_checked_and_records_who`).
  - A checked item is never overwritten by a later report; a difference keeps both values, uses the original's,
    and alerts the radiologists (`test_readiness_facts.py::test_report_never_overwrites_a_checked_value`,
    `test_readiness_facts.py::test_differs_keeps_both_values_and_notifies_radiologists`).
  - A "yes" to a contrast reaction or kidney disease keeps the contrast screen open until a radiologist
    acknowledges it (`test_readiness_facts.py::test_yes_answer_holds_screening_until_radiologist_acknowledges`).
  - The department can require items to be checked against the original before they count
    (`test_readiness_facts.py::test_hold_until_checked_keeps_tasks_pending_until_checked`); the card never
    undoes or overrides a task a person completed or waived
    (`test_readiness_facts.py::test_sync_never_overrides_a_task_completed_by_a_person`).
  - Only nurses, radiographers and radiologists check; only radiologists acknowledge and decide
    (`test_readiness_facts.py::test_nurse_checks_but_cannot_decide_and_coordinator_reports_but_cannot_check`);
    every change is in the append-only audit
    (`test_readiness_facts.py::test_case_audit_lists_every_fact_change_in_order`), and a case's history shows only
    rows written since that case existed, so a new case that reuses a reset day's id never shows the old case's
    reports (`test_readiness_facts.py::test_a_new_day_never_lends_a_wiped_cases_history_to_a_new_case`).
  - Disabling, one at a time, the no-overwrite rule, keeping both values, "not known" never becoming "no", the
    acknowledgement hold, the checked-only rule and leaving people's tasks alone made each one's test fail
    (mutation check, 20 Dec 2026).
  - States are shown with words and an icon, never colour alone (`CaseDialog.test.tsx`).
- **Hospital controls.** The radiographer's contrast screen before injection; the software is not the check.
- **Gaps.** Whether staff read the states correctly under pressure is untested (A-12).
- **Risk.** Major; medium → low with A-12. Residual **3** until A-12.

### H-20 A referral reply read wrongly or saved to the wrong patient

- **Causes.** A reply pasted into the wrong case; a line left with its choices read as an answer; a typo read as a
  value.
- **Effect.** Another patient's answers, or a wrong value, on the readiness card.
- **Software controls.**
  - The reply is read by fixed rules, never by AI, and the referral code on its first line must match the case:
    otherwise nothing is saved (`test_handshake.py::test_reply_for_another_patient_is_refused_and_nothing_saved`,
    `test_reply_parser.py::test_no_code_or_garbage_reads_as_nothing`).
  - A line still showing its choices, or an impossible number, is left blank rather than guessed
    (`test_reply_parser.py::test_a_line_left_as_choices_is_not_an_answer`,
    `test_reply_parser.py::test_impossible_numbers_are_left_blank_not_clamped`).
  - Reading saves nothing; each item read is shown beside its tick box (ticked by default; an item that could not
    be read cannot be ticked) and only the items left ticked are saved, as *reported by LINE*, never as checked
    (`test_handshake.py::test_preview_reads_without_saving`,
    `test_handshake.py::test_only_confirmed_fields_are_saved_as_reported_from_line`,
    `test_handshake.py::test_confirming_a_field_that_could_not_be_read_is_refused`).
  - The message names the patient only by the referral code
    (`test_handshake.py::test_message_uses_referral_code_not_patient_identity`).
  - Disabling the code match, or saving every read item instead of the ticked ones, made the tests above fail
    (mutation check, 20 Dec 2026).
- **Hospital controls.** The check against the original document on arrival (H-19).
- **Gaps.** Real replies may not follow the form; how often is unknown until the observation month
  ([OBSERVATION_PROTOCOL.md](OBSERVATION_PROTOCOL.md)) and the usability test (A-12).
- **Risk.** Major; medium → low. Residual 2.

## Open actions

| ID | Action | Hazards | Owner |
|---|---|---|---|
| A-02 | Alert when prediction error, bias or P80/P90 coverage drifts, per room, protocol and time of day; calibrate the transfer ETA model | H-08, H-09 | Developer |
| A-03 | Shorter sessions and a second factor for approvers (server-side sign-out and idle sign-out are done) | H-14 | Developer |
| A-04 | Let the department choose which roles, or named people, may approve | H-14, H-18 | Developer, hospital |
| A-05 | Run the clinical build on the real clock with events from staff and scanners (the build without the offline demo, simulation controls and demo accounts is done) | H-16 | Developer |
| A-07 | The hospital confirms the readiness rules, including the stroke pathway's eGFR default, on the department rules page (the page exists; the confirmation is the hospital's) | H-07 | Hospital |
| A-08 | Design how patient identity reaches the scanner through the RIS worklist | H-11 | Developer, hospital |
| A-09 | A written downtime procedure and an alert channel outside the browser, owned by the department (the printable list it can use exists) | H-13, H-17 | Hospital |
| A-11 | Decide whether to limit how often and how far one booked patient is pushed back in a day | H-06 | Developer, hospital |
| A-12 | Usability test round 2 with no safety errors ([USABILITY_TEST.md](USABILITY_TEST.md)): no "not known" saved as "no", no unchecked item marked checked, no wrong patient, no reply item saved without being read (if it happens, untick by default) | H-19, H-20 | Developer, hospital |

## Review

| Date | Change | By |
|---|---|---|
| 17 Dec 2026 | First draft; tests added for H-04, H-06 and H-14 (two) | Development team |
| 20 Dec 2026 | H-19 and H-20 added (readiness card, referral reply); A-03, A-05 narrowed; A-07, A-09 updated; H-07, H-14, H-16, H-17 controls added | Development team |
| 21 Dec 2026 | H-03: the test for the refused stale approval added, so its action is closed (its number is not reused) | Development team |
| 21 Dec 2026 | H-01, H-13: escalation of an emergency routing waiting for approval (repeated alert, second approver, board timer) added, closing that action. Residual ratings unchanged while A-09 is open | Development team |
| 21 Dec 2026 | H-01, H-18: decisions recorded and reported (outcomes, roles, overrides, emergency waits, quick approvals), closing that action. H-18 stays at 3 until who may approve is the department's choice (A-04) | Development team |

Next review: when an open action closes, when a feature changes a hazard's causes or controls, and before any
use outside the synthetic demo. A hospital's clinical safety officer signs the version it accepts.

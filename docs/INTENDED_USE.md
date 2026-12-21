# Intended use

> **Status: draft, 17 Dec 2026.** Written by the development team of a hackathon prototype. It has not been
> reviewed by a clinical safety officer, a hospital or a regulator. Smart CT Flow is **not a clinically validated
> medical device**, has no regulatory clearance or registration anywhere, and must not be used in patient care.
> Everything it shows is synthetic or pseudonymised. This page says what a clinical version would be for, so that
> the [hazard log](HAZARD_LOG.md) and any future evaluation have something definite to be measured against.

## Intended purpose

Smart CT Flow is operational planning software for a hospital CT department with two or more scanners. It:

1. proposes the order and room of booked CT examinations, from predicted room times with P80/P90 ranges;
2. for an emergency patient whose **clinical urgency has already been set by clinical staff**, proposes a room
   and time that minimise the predicted door-to-CT time, and holds the room once that is approved;
3. plans inter-hospital transfers announced by staff from an estimated arrival time;
4. tells staff when the plan changes, and the OPD and ward teams when a booked patient's appointment moves by
   10 minutes or more, and shows the day against the department's targets.

Every proposal is a suggestion. Authorised staff approve, change or reject it before it changes the schedule,
and the scanners are never controlled by it.

## Users

| Role in the system | What they do with it |
|---|---|
| Radiologist | Approves schedule changes and emergency routing; sets clinical priority (with a reason); waives the eGFR check when clinically justified; sets department hours and targets |
| Radiologic technologist (radiographer) | Runs the queue and rooms, marks a room down, approves schedule changes and emergency routing |
| Nurse | Updates preparation (IV line, screening) and the queue |
| ER staff | Registers emergencies and pre-alerts, records arrival, stands an alert down |
| Transfer coordinator | Registers and updates inter-hospital transfers |
| Analyst | Runs analyses, Shadow Mode and model training on pseudonymised, non-clinical data (clinical fields are redacted) |
| Administrator | All permissions; intended for set-up, not for clinical decisions |

Who may approve is fixed in the code today (radiologist, radiologic technologist and administrator). A
department would choose its own approvers before use (hazard log, action A-04).

## Setting

- A hospital CT department with two or more CT rooms (CT-1 and CT-2; more can be added) and daytime sessions,
  by default 08:00–20:00.
- Emergencies from the emergency department, from ambulance crews (pre-alert, 1669) and from referring hospitals.
- Intended for departments in Thailand first: Buddhist-era dates, Thai labels and the 1669 pre-alert source are
  supported. Nothing here has been checked against any particular hospital's procedures.

Not intended for: other imaging modalities, out-of-hours single-radiographer operation, pre-hospital decisions
(where an ambulance should go), or use without the department's own fast-track and downtime procedures.

## Inputs and outputs

| Inputs | Outputs |
|---|---|
| Booked examinations: protocol, contrast, category (OPD, IPD, ER, transfer), mobility, weight | Proposed schedules, with the patients each one re-times and by how much |
| Readiness: IV line, contrast safety screen, kidney function (eGFR); on the readiness card, each item with who reported it, by which channel, and whether it was checked against the original | Emergency routing proposals: room, door-to-CT P50/P90 for each room, the reasons |
| A referral reply pasted by staff (the reply form) | The referral message for staff to copy into their own channel; the reply's items for staff to confirm one by one |
| Emergencies typed by staff: type (stroke, trauma, pulmonary embolism, acute abdomen), source, expected arrival | Room-time predictions with P50/P80/P90 ranges |
| Transfer requests and staff-typed ETA updates | Transfer CT-ready time estimates, labelled with where their speed comes from |
| Room status; optionally the scanner's own reports (DICOM MPPS) | Notifications to staff, and to the OPD or ward team of a booked patient whose appointment moved |
| Optionally the department's past room times, as an aggregate import with no identifiers | A DICOM Modality Worklist of the approved schedule; what-if analyses; Shadow Mode comparisons |

## What it does not do

- **It does not diagnose, read images or decide clinical urgency.** The emergency type is chosen by staff;
  clinical priority (1–3) is set only by a radiologist (or administrator), with a reason, and audited.
- **It does not decide contrast safety.** It shows the readiness checklist and waits for it; only a radiologist
  may waive the eGFR check. What each pathway waits for is the department's rule, set by a radiologist on the
  rules page; the defaults (including the stroke pathway's scan without waiting for eGFR) are shown as examples
  until the hospital confirms them (hazard log, action A-07). The readiness card never judges a value (no eGFR
  threshold); it records what was reported, by whom and how, and whether it was checked against the original.
- **It does not accept referrals or read them with AI.** Acceptance is recorded by the receiving hospital's
  staff, naming the accepting physician. The referral message is built from fixed text and the department's
  rules and sent by a person through the channel the hospitals already use; no LINE, HOSxP, RIS or PACS
  interface is assumed. A pasted reply is read by fixed rules, saved only for the items a person confirms, and
  counts as reported, never as checked. Referral documents are not assumed to be digitised: the original is
  checked on paper when the patient arrives.
- **It does not decide whether imaging done elsewhere is repeated.** A radiologist decides, with a reason to
  repeat.
- **It does not control scanners** and never interrupts an active scan. Staff can always scan without it.
- **It does not identify patients.** It works with pseudonyms; identifying the patient at the scanner stays
  with the department's own procedure.
- **It does not track ambulances or vehicles.** No GPS, EMS, traffic or ambulance system is connected; ETAs are
  typed by staff or estimated from road distance.
- **It is not integrated with a hospital information system.** The FHIR R4 interface is tested against a local
  HAPI FHIR server with synthetic Synthea patients; the DICOM worklist and MPPS are tested with three
  open-source toolkits, never with a real scanner ([DICOM.md](DICOM.md), [DATA_SOURCES.md](DATA_SOURCES.md)).
- **It does not apply changes on its own.** Nothing reaches the schedule without an approval, and Shadow Mode
  never commits anything.
- **Its measured benefit is from a simulation** of synthetic days, not from a hospital ([BENEFIT.md](BENEFIT.md)).
  Against a department that has already made the changes possible without software, the gain is mainly in
  overtime and routine waits; emergency door-to-CT improves by about 1.4 minutes and is worse on 21–29% of days.

## Human oversight

- **An approval gate for every change.** A proposal carries the schedule version it was computed from; it is
  refused if the schedule changed since (409), or if an emergency's room has gone down since (422).
- **What the approver sees.** The reasons, the options for each room with P50/P90, and the patients re-timed
  with the average and largest delay. The booking plan for a new day also says when a list does not fit by the
  target end and when it will end.
- **Override.** Reject with a reason, re-preview an emergency on another room, change a priority with a
  reason, roll back to an earlier version (which becomes a new version).
- **Audit.** Every decision is recorded with the user and role.
- **Over-reliance.** Wrong advice from decision support is followed often enough to matter (in one systematic
  review, incorrect advice raised commission errors by 26%: Goddard et al., JAMIA 2012). Approval alone does not
  remove that risk; acceptance and override rates should be monitored (hazard log, action A-06).

## Regulatory position: not determined

We have not asked any regulator for a determination. Our reading, from public sources, as of Dec 2026:

- **Thailand.** The Medical Device Act B.E. 2551 (2008), amended by Act No. 2 B.E. 2562 (2019), covers software
  with a medical purpose. The Thai FDA has published screening criteria for software and AI that may be medical
  devices (31 Oct 2023), examples of non-devices (6 Nov 2023) and SaMD risk-classification criteria (3 Apr 2024,
  [Thai FDA](https://medical.fda.moph.go.th/samd-head/riskclass_samd)). Pure scheduling is probably not a
  medical device. Routing emergencies with time-critical conditions such as stroke could be, possibly in Class 2
  or 3, which would need notification and, from 20 June 2026, UDI labelling. A screening opinion from the Thai
  FDA Medical Device Control Division is needed before any clinical use.
- **Thai draft AI Act.** ETDA's draft (consultation July–August 2026) lists healthcare as high-risk and proposes
  strict liability. It is not enacted.
- **Personal data.** Health data is sensitive personal data under the PDPA B.E. 2562. See
  [DATA_REQUEST.md](DATA_REQUEST.md).
- **Elsewhere.** US law excludes software for the administrative support of a health care facility from the
  device definition, but software that prioritises time-critical patients resembles FDA's radiological
  computer-aided triage and notification (CADt) device type. The EU would need an MDR Rule 11 and AI Act
  assessment. Neither has been done.

## Before any use with real patients

In this order:

1. A regulatory screening opinion, and the hospital's approval, including its ethics committee for any study.
2. A clinical safety officer appointed by the developer, and one by the hospital. The [hazard log](HAZARD_LOG.md)
   reviewed and re-rated, and local hazards added by the hospital.
3. The hazard log's open actions closed, in particular running the clinical build on the real clock (A-05; the
   build without the offline demo, simulation controls and demo accounts exists), escalation of unapproved
   emergency routings (A-01), configurable approvers (A-04) and a usability test with no safety errors (A-12).
   Before that, a month of paper observation of real referrals ([OBSERVATION_PROTOCOL.md](OBSERVATION_PROTOCOL.md))
   checks whether the readiness card answers a real gap.
4. Integration with the hospital's RIS/HIS and scanners built and validated. None exists today.
5. Retrospective validation on the hospital's own data ([DATA_REQUEST.md](DATA_REQUEST.md)), reported to
   TRIPOD+AI.
6. A silent (shadow) study in the live department with go/no-go criteria agreed in advance; nothing committed and
   nothing shown to the staff making decisions.
7. An early live evaluation with human approval, reported to DECIDE-AI, monitoring acceptance and override,
   prediction coverage, door-to-CT and routine waits.

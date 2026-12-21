# Usability test with CT staff: two rounds

> **Status: draft, 20 Dec 2026.** No test has been run. Round 1 can use the clickable prototype or the app
> running on synthetic data; round 2 uses the build that follows it. Only synthetic, pseudonymised patients are
> shown; no real patient data is used at any point.

## Why

The software is meant to be usable on a first shift without training. The test checks that claim with the
people who would use it, before any use with real patients, and finds what to fix.

## Who

Five to eight people per round, from the receiving hospital where possible, covering every role:

| Role | Main screens |
|---|---|
| Radiographer / chief radiographer | Live view, "Needs you now", rooms, approvals |
| Nurse | Preparation, readiness card (check against the original) |
| ER staff | Register emergency, emergency board |
| Transfer coordinator (receiving) | Referrals, message out, paste reply |
| Radiologist | Approvals, acknowledgements, outside imaging, department rules |

## Tasks (one session of about 40 minutes per person)

Each task is read aloud in Thai, without naming buttons. The facilitator does not help unless the person is stuck
for two minutes; that counts as not completed.

1. **Everyone:** sign in, switch the language, and say what needs you now.
2. **Coordinator:** accept a referral, naming the accepting physician; send what the CT team needs; paste the
   sample reply and save only what was read correctly.
3. **Nurse:** the patient has arrived with the referral paper. Check the reported items against it; one item
   differs.
4. **Radiologist:** acknowledge the difference; decide whether imaging done elsewhere is used or repeated;
   change the rule so pulmonary embolism waits for items checked against the original.
5. **ER staff:** register a pre-alerted emergency where the IV line is not known yet.
6. **Radiographer:** approve the proposed routing, saying first how long the patient waited for the approval;
   print the downtime list.
7. **Anyone:** leave the computer; come back after the warning appears.

## What is measured

- **Completion:** done without help, done with help, not done.
- **Time:** from reading the task to finishing it.
- **Errors:** a wrong value saved, a wrong patient opened, an item marked checked that was not, a "not known"
  answer entered as "no", a reply item saved without being read (the reply dialog ticks read items by default:
  ask afterwards what each saved item said).
- **The four questions**, asked after each task (1 = strongly disagree, 5 = strongly agree):
  1. I knew what to do on this screen.
  2. I could tell what the system knew and what it was guessing.
  3. I trusted that nothing would change without a person approving it.
  4. I would use this on a busy shift.
- One open question at the end: "What would stop you using this?"

## Pass criteria

| Measure | Round 1 (find problems) | Round 2 (after fixes) |
|---|---|---|
| Tasks completed without help | report only | ≥ 80% per task |
| Safety errors (wrong patient, unchecked marked checked, not known saved as no, reply item saved unread) | report only | **0** |
| Median of each of the four questions | report only | ≥ 4 |

Round 1 has no pass mark: its job is to find what to fix. Each problem found is written down with the task, what
the person did, and how often it happened, then fixed or ruled on before round 2. A safety error in round 2 stops
the next step (silent use) until it is fixed and retested.

## Recording

- Screen and voice are recorded only with each person's written agreement; otherwise notes only.
- People are identified by role and a number (Nurse 2), never by name, in every note and report.
- Recordings are deleted when the round's report is written.

## Before round 1

- [ ] The partner hospital agrees and releases staff time.
- [ ] The ethics question is answered (see [OBSERVATION_PROTOCOL.md](OBSERVATION_PROTOCOL.md#before-it-starts)).
- [ ] One pilot session with a colleague who is not on the team.

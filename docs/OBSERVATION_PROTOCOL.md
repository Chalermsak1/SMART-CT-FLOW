# Observation protocol: one month of real referrals, on paper

> **Status: draft, 20 Dec 2026.** Nothing has been observed yet. This protocol needs a partner hospital, its
> agreement and, where the hospital requires it, its ethics committee's approval before it starts. No software is
> used during the observation and no patient-identifying information is written down.

## Why

The readiness card and the referral message assume that the CT team often lacks, at arrival, information the
referring hospital already had: a previous contrast reaction, kidney disease, an eGFR result, the IV line, the
weight, and whether CT was already done. That assumption comes from interviews and the literature, not from
measurement. Before the software is used with real patients, one month of paper observation answers:

1. For each readiness item, how often was it **known by the referring hospital and passed on**, **known but not
   passed on** (it was in the referral paper or the crew knew, but the CT team did not have it before arrival),
   or **never measured**?
2. How long is it from the receiving hospital's acceptance to the patient's arrival, and how much notice does the
   CT team get?
3. Which channels carry the information (phone, LINE, radio, referral paper, MOPH Refer, the ambulance crew)?
4. How often is imaging done elsewhere repeated, and why?

If the first answer is "almost always passed on", the readiness card and the message are not worth building
further and the project should say so.

## Who and where

- **Where:** the CT department and the emergency department of one partner hospital (the receiving hospital).
- **Who fills the form:** the CT radiographer or nurse on duty receiving the referral, once per referral that ends
  in a CT; a named person on each shift is responsible for the forms.
- **Who reads the forms:** the study team, on the hospital premises; forms stay in a locked box in the department.
- **Duration:** one calendar month, all shifts, so nights and weekends are included.

## The form (one per referral, no names, no hospital numbers)

Top of the form:

| Field | How |
|---|---|
| Form number | pre-printed, consecutive (the only identifier) |
| Date | day of the month only |
| Pathway | stroke / trauma / PE / acute abdomen / other referral |
| Referring hospital | category only: community hospital / general hospital / other |
| Time referral first heard of by CT | HH:MM, as happened |
| Time accepted (and by whom: role only) | HH:MM |
| Time the patient arrived at the door | HH:MM |
| Time scan started | HH:MM |

One row per readiness item:

| Item | Known and passed on before arrival | Known but not passed on | Never measured | Channel it came by | Time CT learned it |
|---|---|---|---|---|---|
| Previous contrast reaction | ☐ | ☐ | ☐ | | |
| Kidney disease / dialysis / acute kidney injury | ☐ | ☐ | ☐ | | |
| eGFR (and its date) | ☐ | ☐ | ☐ | | |
| IV line (size and site) | ☐ | ☐ | ☐ | | |
| Weight | ☐ | ☐ | ☐ | | |
| Imaging done elsewhere (CD / Imaging Hub) | ☐ | ☐ | ☐ | | |

"Known but not passed on" is decided **after arrival**, from the referral paper or by asking the crew. Exactly one
box per row. "Not asked" is not a box: if nobody asked, the item was not passed on, and the free-text line says why.

Bottom of the form: whether imaging done elsewhere was used or repeated (and the reason in a few words), and one
free-text line: "What would have helped today?"

## Summary (what the study team reports)

- Per item: the share of referrals in each of the three columns, with n and a 95% confidence interval.
- Acceptance → arrival and "first heard" → arrival: median and 90th percentile in minutes, with n, per pathway
  where n ≥ 5 (the same rule the software's referral measures use).
- Channels: counts per item.
- Imaging done elsewhere: used / repeated counts and the reasons as written.
- The free-text answers, grouped by theme, quoted without anything that could identify a patient or a person.

These numbers are the baseline for the software's own referral measures (`GET /api/v1/analytics/referral-measures`),
which report the same quantities from the times entered in the system.

## What it does not do

- It does not change care: the team works as usual and only fills the form.
- It does not record diagnoses, findings, outcomes, names, hospital numbers or dates of birth.
- It does not judge the referring hospitals; results are reported by hospital category, never by name.

## Before it starts

- [ ] The partner hospital agrees, and names a responsible person in the CT department.
- [ ] The hospital's ethics committee says whether this is a service evaluation or needs review; the study team
      follows its answer.
- [ ] The form is tried on five referrals and corrected before the month starts.

# Open data used for realism and interoperability checks

Smart CT Flow stays a **synthetic** system: every patient, hospital and traffic event it shows is generated.
Open datasets are used in two ways only:

1. **Aggregate profiles** that shape the synthetic generator (committed as small JSON files in
   `backend/app/simulation/profile_data/`, with provenance and checksums). No record-level data is stored.
2. **Connectivity checks** that run the system's interfaces against independent open-source tools and
   public test data. These run on demand and nothing from them is stored in the repository.

Raw downloads go to `backend/.cache/datasets/` (ignored by git and Docker). The offline tooling needs
`pip install -r backend/requirements-data.txt` (pandas, pyosmium); the runtime does not.

`SMARTCT_SYNTHETIC_PROFILE=builtin` switches the profiles off and restores the original hand-set assumptions
exactly (regression-tested).

## Summary

| Source | Used for | Result | Command |
|---|---|---|---|
| NHAMCS 2016–2019 (CDC/NCHS) | emergency arrival time of day, weekday, type mix, ages; emergency forecast shape | profile from 7,724 adult ED CT visits (1,958 high-acuity) | `python scripts/derive_nhamcs_profile.py` |
| OpenStreetMap + OSRM | transfer route length (detour) and free-flow speed; ETA base speed | 212 hospitals, 1,500 routed pairs | `python scripts/derive_road_profile.py --osrm-version …` |
| Synthea + HAPI FHIR | FHIR R4 in both directions | outbound resources of a live day (38–39) with 0 validator errors; 12/12 Synthea referrals accepted, no identifier echoed | `python scripts/fhir_interop_check.py` |
| 4TU "Sepsis Cases" event log | XES/CSV import for bottleneck analysis | 1,050 cases, 15,214 events, 0 skipped | `python scripts/mine_event_log.py --sepsis` |

## NHAMCS — emergency demand profile

- **What**: National Hospital Ambulatory Medical Care Survey, emergency-department public-use files
  2016–2019 (pre-pandemic; ICD-10-CM throughout), CDC / National Center for Health Statistics. Stata files
  from `ftp.cdc.gov/pub/health_statistics/nchs/dataset_documentation/NHAMCS/stata/`; SHA-256 of each zip is
  recorded in the profile.
- **Terms**: public-use files under NCHS data-use restrictions (statistical analysis only, no attempt to
  identify people or facilities, no linkage). Only weighted aggregate shares are kept.
- **Method** (`app/datasets/nhamcs.py`): adult visits with a CT ordered or provided; the emergency subset is
  triage level immediate/emergent. Survey weights (`PATWT`) are averaged over the four years. Pathways are
  classified by **what was scanned**, not by final diagnosis, because final diagnoses undercount imaging
  demand:

  | Pathway | Rule | Share | Confirmed by diagnosis |
  |---|---|---|---|
  | trauma | injury-related visit, any region | 37.0% | 45.0% |
  | stroke | head CT only, no injury | 31.7% | 18.3% |
  | acute abdomen | abdomen/pelvis CT, no injury | 23.2% | 29.8% |
  | pulmonary embolism | contrast chest CT, no abdomen, no injury | 8.2% | 4.2% |

  9.9% of high-acuity CT visits fall outside these four pathways and are not modelled. The built-in mix
  had been 35 / 25 / 20 / 20 (stroke / trauma / PE / abdomen).
- **Shape**: arrivals peak 14:00–16:00 and bottom out around 04:00; Monday and Friday are the busiest days (×1.13)
  and Sunday the quietest (×0.86); 51% of patients are 60 or older.
- **Reliability**: cells with fewer than 30 sample records are flagged (NCHS standard): 04:00 (n=19) and
  05:00 (n=29), both outside the simulated operating day. Survey-design variance is not computed.
- **Effect**: on 20 seeded Digital-Twin days the smart policy's door-to-CT moved from 9.7 to 9.9 min and the
  average wait from 10.4 to 10.2 min: the inputs are more realistic, the conclusions do not change.
- **Limits**: US emergency departments, not the deploying hospital or country. Shapes only; daily volumes
  stay scenario parameters.

## OpenStreetMap + OSRM — transfer roads

- **What**: BBBike's Bangkok metropolitan extract of OpenStreetMap (12 Dec 2026, SHA-256 in the profile),
  routed locally with OSRM v26.11.0 (car profile). Hospital locations are `amenity=hospital` nodes and
  building outlines, de-duplicated within 200 m. The region is an example and a parameter.
- **Terms**: map data © OpenStreetMap contributors, ODbL 1.0. The profile holds derived statistics only and
  carries the attribution.
- **Result** (500 pairs per band, none flagged):

  | Straight-line distance | Road detour P10 / P50 / P90 |
  |---|---|
  | 5–20 km | 1.17 / 1.40 / 1.68 |
  | 20–40 km | 1.18 / 1.32 / 1.55 |
  | 40–70 km | 1.18 / 1.29 / 1.44 |

  | Road distance | Free-flow speed P10 / P50 / P90 |
  |---|---|
  | 5–25 km | 42 / 52 / 62 km/h |
  | 25–50 km | 55 / 63 / 72 km/h |
  | 50–100 km | 61 / 70 / 77 km/h |

- **Finding**: the synthetic transfers (48.8 km apart on the map) were drawn nearly straight (51 km, ×1.05)
  at 51 km/h. By road a trip of that span is ≈30% longer (63 km) at ≈70 km/h free-flow, so the median
  free-flow trip moves from 61 to 55 min (400 seeded routes, before synthetic congestion and incidents).
  Routes are now drawn at road length, the base speed is the free-flow speed for that distance, and the
  ETA predictor starts from the same routing estimate (as a deployment would, by asking its
  routing engine).
- **Limits**: free-flow routing has no traffic. Congestion stretches and incidents stay synthetic; real
  daytime speeds are lower. The live system's hospitals stay on the synthetic map: there is no real
  geography, GPS or traffic feed.

## Synthea + HAPI FHIR — FHIR R4 interoperability

- **Tools**: Synthea (synthetic patient generator, `master-branch-latest`, run with Java 17 in Docker, seed
  20261214, adults 25–90) and the HAPI FHIR JPA server 9.0.0 (`hapiproject/hapi`), both local.
- **Outbound**: every resource type this API produces (CapabilityStatement, Patient, ServiceRequest, Task,
  Encounter, Observation, AuditEvent) is sent to HAPI's `$validate`: 38–39 resources per run, depending on
  the day's state, with **0 errors** after the Task fix below. Warnings
  are best-practice notes (no narrative, no Observation performer) and code systems a stock HAPI cannot look
  up (LOINC is not loaded; `urn:smartct:*` codes are local by design).
- **Inbound**: unmodified Synthea Patients (names, birth dates, addresses, SSN/MRN identifiers, US Core
  extensions) plus their latest weight and eGFR results are wrapped in referral transaction Bundles and posted
  to `/fhir/r4`. HAPI confirms every input is valid R4 (it skips the US Core profiles, which a stock server
  does not install). 12/12 referrals create transfers; age band, weight and eGFR are mapped; no direct
  identifier appears in any API response.
- **Gaps found and fixed**:
  - eGFR was read only under LOINC 62238-1; Synthea, like many labs, sends 33914-3 (MDRD). All five common
    eGFR codes are now accepted (98979-8, 62238-1, 33914-3, 48642-3, 48643-1).
  - Senders send `birthDate`, not the app's age-band extension, so every referral was filed as 50–59. The
    band is now derived from the birth date on the service day; the birth date is not kept.
  - Rejected bundles were logged raw, including names and SSN. They are now logged with Patient identity
    removed.
  - Task `lastModified` was the database's wall-clock write time while `authoredOn` was simulated time, so
    whenever the simulation ran ahead of real time HAPI rejected the Task (invariant inv-1, lastModified ≥
    authoredOn). An earlier run had passed only because the clocks happened to be in the other order.
    `lastModified` is now the transfer's latest workflow event on the simulated timeline, and the in-repo
    validator checks inv-1 too.
- **Not covered**: real hospitals mostly exchange HL7 v2 messages and DICOM Modality Worklist / MPPS, which
  this system does not implement; no certification or conformance-testing service was used.

## 4TU "Sepsis Cases" — event-log import

- **What**: a real, anonymised hospital event log (Mannhardt 2016, doi:10.4121/uuid:915d2bfb-7e84-49ad-a286-dc35f063a460),
  4TU.ResearchData terms of use. Downloaded on demand, MD5-checked against the published value, never
  redistributed.
- **Why**: a hospital's RIS/HIS export would reach the bottleneck analysis as an event log. The new importer
  (`app/integrations/eventlog.py`) reads XES (plain or gzipped) and CSV, discovers variants and transition
  times, and scores stages between mapped activities with the same rule as the live process mining.
- **Result**: the whole log is read (1,050 cases, 15,214 events, 16 activities, 846 variants, 0 events
  skipped). It shows typical export quirks: lab results stamped at identical times (batch entry), and long
  tails (registration to IV antibiotics P50 114 min, P90 253 min, against a 60-minute hour-1 bundle
  target). Timestamps in this log were randomised by its publisher, but intervals within a case are real.

## Not used, and why

- **MIMIC-IV / MIMIC-IV-ED / MIMIC-IV-Note** (PhysioNet): credentialed access with individual training and a
  data use agreement, and PhysioNet's 2025 guidance forbids sending the data to online AI services. An
  extractor could be written for you to run locally on your own credentialed copy, producing only
  aggregates; it has not been written or run.
- **TCIA** CT collections: images and DICOM headers mostly from cancer cohorts; series metadata has no
  room-level times, and acquisition times depend on each collection's de-identification. Little value for
  queue timing.

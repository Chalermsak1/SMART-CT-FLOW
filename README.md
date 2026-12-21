<p align="center">
  <img src="docs/images/banner.svg" width="100%" alt="Smart CT Flow: AI-assisted CT department orchestration. Predict room time, plan the day and route emergencies, with every schedule change approved by clinical staff. An animated card shows the idea: the AI suggests routing a stroke to CT-2, waits for a person, then shows Approved by staff. Synthetic data only; a prototype, not a medical device.">
</p>

<p align="center">
  <a href="https://github.com/Chalermsak1/SMART-CT-FLOW/actions/workflows/ci.yml"><img alt="CI status" src="https://github.com/Chalermsak1/SMART-CT-FLOW/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-0B6BCB?logo=python&logoColor=white">
  <img alt="FastAPI backend" src="https://img.shields.io/badge/FastAPI-backend-0B8793?logo=fastapi&logoColor=white">
  <img alt="React 19 and TypeScript" src="https://img.shields.io/badge/React_19-TypeScript-0B6BCB?logo=react&logoColor=white">
  <img alt="Scheduler: OR-Tools CP-SAT" src="https://img.shields.io/badge/scheduler-OR--Tools_CP--SAT-0B8793">
  <img alt="DICOM Modality Worklist and MPPS" src="https://img.shields.io/badge/DICOM-MWL_%C2%B7_MPPS-0B6BCB">
  <img alt="HL7 FHIR R4 mock adapter" src="https://img.shields.io/badge/HL7_FHIR_R4-mock_adapter-64748B">
  <br>
  <img alt="Data: synthetic only" src="https://img.shields.io/badge/data-synthetic_only-7C3AED">
  <img alt="Schedule changes: human-approved" src="https://img.shields.io/badge/schedule_changes-human--approved-15803D">
  <img alt="Status: prototype, not a medical device" src="https://img.shields.io/badge/status-prototype_%C2%B7_not_a_medical_device-BE123C">
</p>

<p align="center">
  <a href="#-in-one-minute">In one minute</a> ·
  <a href="#-the-problem">The problem</a> ·
  <a href="#-what-it-does">What it does</a> ·
  <a href="#-when-an-emergency-comes-in">Emergencies</a> ·
  <a href="#-when-another-hospital-sends-a-patient">Referrals</a> ·
  <a href="#-meet-the-care-team">Care team</a> ·
  <a href="#-see-it-in-action">Screenshots</a> ·
  <a href="#-what-the-simulation-shows">Evidence</a> ·
  <a href="#-words-we-use">Words we use</a> ·
  <a href="#-quick-start">Quick start</a>
</p>

> [!WARNING]
> **Synthetic data only. Not a medical device.** Every patient, hospital, route and time in this project is
> made up by a computer (synthetic) and labelled with codes instead of names (pseudonymised). Clinical
> priorities and every schedule change must be set or approved by authorised staff. There is **no** real GPS,
> hospital information system (HIS), traffic feed, chat-app connection or certified HL7 FHIR integration: the
> FHIR R4 endpoints are a mock adapter that produces FHIR-shaped resources for demonstration. The DICOM
> worklist / MPPS gateway speaks standard DICOM and was tested with the dcm4che, dcmtk and pynetdicom toolkits,
> **not with a real CT scanner**. This prototype is not clinically validated.

## 🧭 In one minute

A **CT scanner** takes detailed X-ray pictures of the inside of the body. A hospital's CT department has to fit
two kinds of patients through its scanners at the same time: the ones **booked in advance**, and the ones
**nobody booked**: a stroke from the emergency room, an ambulance on its way, a patient sent from another
hospital.

**Smart CT Flow** is a prototype web app that helps the CT team keep that day under control. It:

- **estimates how long each patient will really need the scanner room**, as a range ("usually about 12 minutes,
  rarely more than 16"), instead of giving everyone the same 15-minute slot;
- **proposes the order of the day** and which of the two rooms each patient goes to;
- **for an emergency, shows which room can take the patient sooner** and exactly who would have to wait, and by
  how long;
- **for a patient sent from another hospital, keeps one clear record** of what is already known about them, who
  said it, and whether anyone has checked it against the original paperwork.

**The software suggests; people decide.** Nothing in the schedule changes until an authorised person approves it,
a scan that has started is never interrupted, and the AI never accepts a referral or makes a clinical decision.

| ✅ It is | ❌ It is not |
|---|---|
| A working web app and server, tested end to end in a browser | Used with real patients, or a medical device |
| A safe place to try ideas on made-up patients | Connected to LINE, HOSxP, RIS, PACS or a real CT scanner |
| An assistant that proposes and explains | A system that decides or changes anything on its own |

<details>
<summary><b>🇹🇭 สรุปภาษาไทย</b></summary>
<br>

**Smart CT Flow** คือต้นแบบระบบช่วยบริหารงานห้อง CT สองห้อง (ประมาณ 95 รายต่อวัน) พัฒนาในงานแฮกกาธอน
ใช้ข้อมูลสังเคราะห์ทั้งหมด และ**ไม่ใช่อุปกรณ์การแพทย์**

- **คาดการณ์เวลาใช้ห้อง** ของผู้ป่วยแต่ละรายเป็นช่วงเวลา (เช่น "ปกติประมาณ 12 นาที ไม่ค่อยเกิน 16 นาที") แทนการให้ทุกคนใช้ช่องเวลาเท่ากัน 15 นาที
- **เสนอแผนคิวทั้งวัน** แต่ทุกการเปลี่ยนแผนต้องให้หัวหน้านักรังสีการแพทย์หรือรังสีแพทย์อนุมัติก่อนเสมอ
- **ผู้ป่วยฉุกเฉิน** (เช่น ผู้ป่วยโรคหลอดเลือดสมองที่รถพยาบาลแจ้งล่วงหน้า): ระบบเปรียบเทียบว่าห้อง CT ใดพร้อมเร็วกว่า
  แสดงว่าผู้ป่วยรายใดจะต้องรอนานขึ้นเท่าไร และ**ไม่หยุดการสแกนที่กำลังทำอยู่**
- **ผู้ป่วยส่งต่อจากโรงพยาบาลอื่น**: ระบบเตรียมข้อความขอข้อมูล (น้ำหนัก, ค่าการทำงานของไต eGFR, ประวัติแพ้สารทึบรังสี, สายน้ำเกลือ IV)
  ให้คัดลอกไปส่งทางช่องทางที่ใช้อยู่แล้ว เช่น LINE หรือโทรศัพท์ แล้ววางคำตอบกลับเข้ามา โดยเจ้าหน้าที่เป็นผู้ติ๊กยืนยันทีละรายการ
  ระบบ**ไม่ได้เชื่อมต่อ** LINE, HOSxP, RIS หรือ PACS และ AI ไม่รับผู้ป่วยหรือตัดสินใจทางคลินิกแทนคน
- **การ์ดความพร้อม (readiness card)**: ข้อมูลแต่ละรายการมีสามสถานะ คือ *ไม่ทราบ*, *มีผู้แจ้ง* (บอกว่าใครแจ้งและแจ้งทางไหน)
  และ *ตรวจสอบแล้ว* กับเอกสารต้นฉบับเมื่อผู้ป่วยมาถึง หากไม่ตรงกัน รังสีแพทย์เป็นผู้ตัดสินใจ และ "ไม่ทราบ" จะไม่ถูกนับเป็น "ไม่มี"
- แต่ละบทบาทเห็นและทำได้เฉพาะส่วนของตน ทุกการกระทำถูกบันทึกไว้ในบันทึกที่แก้ไขหรือลบไม่ได้ และหน้าจอหลักใช้ได้ทั้งภาษาไทยและอังกฤษ
- ผลจากการจำลองด้วยคอมพิวเตอร์ (ไม่ใช่การวัดในโรงพยาบาลจริง): เมื่อเทียบกับแผนกที่ปรับกระบวนการดีแล้ว เวลารอเฉลี่ยสั้นลงประมาณ 4 นาที
  และงานล่วงเวลาในวันปกติแทบหมดไป ส่วนประโยชน์เมื่อเทียบกับแผนกทั่วไปนั้น ส่วนใหญ่มาจากการปรับวิธีทำงาน ไม่ใช่จากตัวซอฟต์แวร์
- ขั้นต่อไปต้องทำร่วมกับโรงพยาบาลจริง: สังเกตการส่งต่อผู้ป่วยจริงหนึ่งเดือน, ศึกษาข้อมูลย้อนหลัง, ทดสอบการใช้งานกับเจ้าหน้าที่ และขออนุมัติจริยธรรมการวิจัย

</details>

## 🩺 The problem

Picture a CT department with two scanners and about 95 booked patients a day. The same three things go wrong
again and again:

1. **Fixed slots do not fit real patients.** Bookings usually give everyone the same slot, often 15 minutes. A
   patient who walks in alone can be done well inside it; a patient from intensive care, with lines and a
   ventilator, can need two or three. The list drifts, waits grow, and the day runs late.
2. **The scanner waits for things that could happen outside it.** When an IV line is placed, or the safety
   questions are asked, *inside* the scanner room, an expensive machine stands idle.
3. **Urgent patients arrive by phone.** A stroke 20 minutes away, a trauma, a patient sent from another hospital.
   Staff juggle calls to decide which room, who gets pushed back, and whether the patient is ready: *Is there an
   IV line? What is the kidney function? Any allergy to contrast dye?* The answers come by phone, chat and paper,
   and on arrival it is hard to tell what was actually confirmed and what was assumed.

The result: long waits, overtime, and an emergency that can end up waiting for a free room.

## 💡 What it does

| | In plain words | Who decides |
|---|---|---|
| ⏱️ **Predicts room time** | Estimates how long each patient will occupy the room, as a range (P50 / P80 / P90: see [Words we use](#-words-we-use)), from the type of scan, contrast, mobility and room. It keeps learning from finished scans. | — |
| 📅 **Plans the day** | Proposes each patient's room and order, using those estimates instead of fixed slots. A mathematical solver (OR-Tools CP-SAT) tries many orders and keeps the best. | The chief radiographer or a radiologist approves every version |
| 🚑 **Routes emergencies** | Compares the two rooms for a stroke, trauma or pre-alerted ambulance, shows who would be delayed, holds the room and tracks the checklist (IV line, contrast questions, kidney test). | A radiologist or the chief radiographer approves; a scan in progress is never stopped |
| 🏥 **Prepares referrals** | Writes the message asking the other hospital for what the CT team needs, reads the pasted reply with fixed rules, and keeps a readiness card per patient. | Staff tick each item; the radiologist decides when something does not match |
| 🩻 **Talks to scanners** | Speaks DICOM, the standard language of CT scanners, so a scanner can report "started" and "finished" by itself (tested with simulators, not a real scanner). | — |
| 🔬 **Shows its evidence** | A digital twin compares it with traditional departments on the same made-up patients. Shadow Mode runs beside real work and only reports what it would have done. | — |
| 🖨️ **Works on a bad day** | A printable patient list for when the computers are down, Thai and English screens, and automatic sign-out on shared computers. | — |

## 🚑 When an emergency comes in

An ambulance calls ahead: a possible stroke, about 20 minutes away. Smart CT Flow compares the two rooms. Which
one can start the scan sooner *without stopping anyone's scan in progress*? Which booked patients would be pushed
back, and by how much? It shows its answer and its reasons, and then **it waits**. A radiologist or the chief
radiographer reads the proposal and approves or rejects it. Once approved, the room is held for the arrival, the
CT team is briefed, and the checklist is ticked off while the ambulance is still on the road.

If nobody decides within the department's set time (3 minutes unless the department changes it), the alert
repeats and asks any other radiologist or chief radiographer on duty to decide, and the board shows how long the
routing has waited. The software still decides nothing itself. The department can also see, each day, how
proposals were decided and how long emergencies waited for a decision.

<p align="center">
  <img src="docs/images/emergency-story.svg" width="100%" alt="Animated cartoon of the emergency path in four steps over a timeline from 20 minutes before arrival to the ambulance arriving. 1, 20 minutes before arrival: an ambulance brings a stroke patient and pre-alerts the department. 2, seconds later: a robot helper suggests CT-2 because it is free sooner and no scan has to stop. 3, about a minute later: a radiologist presses Approve; nothing changes until a person approves. 4, when the ambulance arrives: a smiling CT scanner, CT-2, is held and ready while the scan in CT-1 continues.">
</p>

## 🏥 When another hospital sends a patient

Patients referred from another hospital bring a different problem: **information**. Before a scan with contrast dye,
the CT team needs a few facts: the patient's **weight**, **kidney function** (eGFR), any **past reaction to contrast**,
and whether an **IV line** is in place. Today these arrive by phone, chat and paper, and when the patient arrives
nobody can be sure what was confirmed and what was only assumed.

Smart CT Flow assumes **no connection to any other hospital's system**: it works with the channels people
already use.

<p align="center">
  <img src="docs/images/referral-journey.svg" width="100%" alt="Animated cartoon of a synthetic referral in five steps. 1: the referral is accepted by phone, with the accepting doctor named. 2: a ready-made message asking for weight, kidney function, contrast allergy and IV line is copied into the chat staff already use; nothing is sent by the system. 3: the reply is pasted in, read by fixed rules with no AI, and a person ticks only the items they have read; the IV line stays not known. 4: the readiness card shows each item as not known, reported or checked, with who said it and how. 5: on arrival the items are compared with the paper original: the allergy matches, the weight differs, and the radiologist decides. A legend explains the three answers: not known, reported, checked.">
</p>

1. **Accepted by phone, as today.** The receiving hospital records the acceptance and names the doctor who
   accepted.
2. **Ask for what we need.** The app writes a short message in Thai listing exactly what the CT team needs for
   this patient's scan. Staff copy it into the chat or call they already use; **the app sends nothing itself**.
3. **Paste the reply.** The answer is pasted back in, so nobody types it again. Fixed rules (not AI) pick out the
   answers, and a person **ticks only the items they have actually read**. Anything left blank stays *not known*.
4. **One card for everyone.** Each item on the patient's readiness card has one of three answers:
   *Not known* (nobody has said yet), *Reported* (someone said so: who, how and when is recorded) or *Checked*
   (compared with the original). **"Not known" is never treated as "no"**: an unanswered allergy question stays a
   question.
5. **Check on arrival.** When the patient arrives with the paper originals, a nurse or radiographer compares each
   item. If something differs, both values are kept and the **radiologist decides**. The radiologist also decides
   whether a scan already done elsewhere can be used or must be repeated (a reason is required to repeat).

The other hospital's staff see their referral's status, but never the CT department's working record (Thailand's
personal data law, PDPA: each person sees only what they need). The department can set its own rules (for
example, whether a stroke scan waits for a kidney result) on a rules page for the radiologist, and see simple
referral measures (how often information was missing or differed on arrival) computed from counts only.

## 🤝 Meet the care team

<p align="center">
  <img src="docs/images/care-team.svg" width="100%" alt="Animated cartoon of the care team, one character per synthetic demo account, who take turns to say what they do in a speech bubble. Chief radiographer (radtech) with a tablet: I run the queue and approve the day's plan. Radiologist with a CT film: I decide priorities and emergencies. ER staff waving: I raise emergencies; someone else approves. Nurse with an IV bag: I check what was said against the paper. Transfer coordinator (coordinator.b) with a headset: I send what we need and paste the reply in. Analyst with a laptop chart: I read the numbers, never patient details. Administrator (admin) with a security shield: I manage accounts and keep the audit.">
</p>

Each role has its own synthetic demo account, and **the server itself enforces** what each role may do; buttons a
role may not use are disabled with an explanation.

| Role (demo account) | Can | Cannot |
|---|---|---|
| Chief radiographer (`radtech`) | run the queue, approve schedules and emergency routing, record and check readiness | — |
| Radiologist (`radiologist`) | set clinical priority, approve emergency routing, decide on differences and on imaging done elsewhere | — |
| ER staff (`er.staff`) | register an emergency, report readiness from the ambulance or ER | approve it |
| Nurse (`nurse`) | prep-bay tasks, record readiness and check it against the paper original | approve schedules, make clinical decisions |
| Transfer coordinator (`coordinator.b` receiving, `coordinator.a` referring) | create, accept and track referrals; send the message and paste the reply (receiving side) | approve schedules; the referring side never sees the CT department's case record |
| Analyst (`analyst`) | pseudonymised numbers, Shadow Mode, model training | see clinical details |
| Administrator (`admin`) | everything in the demo, including accounts and the audit trail | — |

Passwords and more detail: [Demo accounts](#-demo-accounts-synthetic).

## 🔒 Promises the software keeps

These are rules the **server** enforces, not just what the screens show, and automated tests check each one (the
[hazard log](docs/HAZARD_LOG.md) names the tests behind every safety control).

- **A scan that has started is never interrupted.** Emergencies wait for the room to finish, or take the other room.
- **Nothing in the schedule changes until an authorised person approves it.** Every version is kept and an older
  one can be restored.
- **Shadow Mode never changes the real schedule.** It only reports what it would have done.
- **The AI never accepts a referral or makes a clinical decision.** Replies are read by fixed rules and a person
  confirms each item.
- **"Not known" is never turned into "no".**
- **Every action is recorded** (who, what, when it really happened and when it was typed in) in an audit trail that
  cannot be edited or deleted, not even directly in the database.
- **Each role sees only what it needs**, and another hospital never sees the CT department's record of its patient.
- **Signing out ends the session on the server**, and an idle shared computer signs itself out (15 minutes by
  default, set by the department).

## 📸 See it in action

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/demo-emergency-still.webp">
    <img src="docs/images/demo-emergency.webp" width="100%" alt="Screen recording of the running app with synthetic data: the chief radiographer opens Inject Emergency and chooses Code Stroke, pre-alert, 20 minutes; the routing preview compares CT-1 and CT-2 and recommends one; Propose Re-Route opens the approval dialog listing the re-timed patients and readiness items; Approve and Commit holds the room, and the Emergency board shows ER-003 with its room held.">
  </picture>
  <br><sub><b>▶ A code stroke pre-alert in the real app</b> (synthetic data): register it, compare the rooms, approve, and the room is held. The wait for the solver is shown 4× faster; everything else plays in real time.</sub>
</p>

<p align="center">
  <img src="docs/images/live-orchestrator.webp" width="100%" alt="Live Orchestrator: KPI cards for daily progress, average wait, machine utilisation and bottleneck status, then CT-1 and CT-2 cards with the current pseudonymised patient, a P50 countdown to scan complete, operational stages and the approved queue.">
  <br><sub><b>Live Orchestrator</b>: each room's current patient with a P50 countdown, the stages of the visit, the approved queue and the day's KPIs.</sub>
</p>

<table>
  <tr>
    <td width="50%"><img src="docs/images/emergency-recommendation.webp" width="100%" alt="Register Emergency routing preview for a code stroke pre-alert: CT-1 and CT-2 compared by door-to-CT estimate and queue delay, CT-2 marked AI recommended, with the reasons and the note that human approval is required."></td>
    <td width="50%"><img src="docs/images/emergency-approval.webp" width="100%" alt="Authorize routing dialog: routed to CT-2, predicted door-to-CT 13.8 minutes, 39 patients re-timed with their delays, CT-readiness items pending, and Approve and Commit or Reject buttons."></td>
  </tr>
  <tr>
    <td><sub><b>① The AI recommends.</b> A what-if on the live queue compares door-to-CT for each room and explains its choice. Nothing is saved yet.</sub></td>
    <td><sub><b>② A person decides.</b> The proposal lists every patient it delays and the readiness checklist. It changes nothing until a radiologist or chief radiographer approves.</sub></td>
  </tr>
</table>

<p align="center">
  <img src="docs/images/emergency-board.webp" width="100%" alt="Emergency board: door-to-CT targets met, a pre-alerted code stroke with its room held, ETA countdown, and readiness items IV line and CT team briefed done before arrival.">
  <br><sub><b>③ The room is ready when the patient is.</b> The held room counts down to the ambulance's arrival while the IV line and checks are reported done on the way.</sub>
</p>

<table>
  <tr>
    <td width="50%"><img src="docs/images/duration-prediction.webp" width="100%" alt="Room-time prediction from the server for a CTA with IV contrast: P50 11.8, P80 14.0 and P90 15.5 minutes, broken down into positioning, injector set-up, scan and turnover."></td>
    <td width="50%"><img src="docs/images/prediction-accuracy.webp" width="100%" alt="Prediction accuracy for completed patients today: mean absolute error 1.27 minutes, P80 coverage 82 percent and P90 coverage 95 percent, both on target."></td>
  </tr>
  <tr>
    <td><sub><b>Room time as a range.</b> P50 / P80 / P90 with the parts that make it up, from the server's model.</sub></td>
    <td><sub><b>Checked every day.</b> How often real room times fell inside the predicted ranges (synthetic day).</sub></td>
  </tr>
</table>

<p align="center">
  <img src="docs/images/benefit-study.webp" width="100%" alt="Measured benefit across 200 simulated days per scenario: on a normal day against a strong traditional department, emergency door-to-CT minus 1.4 minutes, average wait minus 3.9 minutes and overtime minus 37.0 minutes, each with its 95 percent interval and share of better days; a table with single-day dots per metric, including routine patients delayed by emergencies, and a table splitting the gain over a typical department into process changes and the software's part.">
  <br><sub><b>Digital Twin: measured benefit.</b> 200 simulated days per scenario against a strong traditional department that already made every change possible without software. Synthetic data; details in <a href="docs/BENEFIT.md">docs/BENEFIT.md</a>.</sub>
</p>

<details>
<summary><b>More screenshots</b>: transfers, process mining, sign-in and roles</summary>
<br>
<p align="center">
  <img src="docs/images/transfers.webp" width="70%" alt="Inter-hospital transfers: a simulated ambulance route on a schematic map from HOSP-D to the CT hospital, with arrival ETA, predicted CT-ready time, distance and pre-registration status.">
  <br><sub><b>Inter-hospital transfers</b>: simulated ambulance progress (no real GPS) with the predicted CT-ready time.</sub>
</p>
<p align="center">
  <img src="docs/images/ai-predictor.webp" width="100%" alt="AI Predictor: process mining of five operational stages with averages, P90 and targets, the active bottleneck highlighted, and an explainable service-time predictor.">
  <br><sub><b>AI Predictor</b>: where the time goes, stage by stage, and an explainable service-time predictor.</sub>
</p>
<p align="center">
  <img src="docs/images/sign-in.webp" width="80%" alt="Sign-in dialog listing the synthetic demo accounts: radiologic technologist, radiologist, ER staff, transfer coordinator, analyst and administrator, with an option to continue with the offline demo.">
  <br><sub><b>Sign-in</b>: one synthetic account per role; each role sees and may do only its own part.</sub>
</p>
</details>

## 🔄 How it works

**In plain words:** orders and alerts come in → the app estimates each patient's room time → it proposes a plan →
**a person approves it** → the rooms work through the plan → every finished scan teaches the estimates. Whenever
something changes (an emergency, a broken scanner, a late ambulance), the loop runs again, and again a person
approves.

```mermaid
flowchart TD
    A["🗂️ Orders and<br/>pre-alerts"] --> B["⏱️ Predict<br/>room time"]
    B --> C["📅 Propose<br/>a schedule"]
    C --> D{"✅ Staff<br/>approve?"}
    D -- "yes" --> E["🏥 Live queue<br/>and CT rooms"]
    D -- "no" --> C
    E --> F["🩻 Room<br/>progress"]
    F --> G["📈 Learn from<br/>completed scans"]
    G --> B
    classDef step fill:#E8F2FC,stroke:#0B6BCB,color:#06223F
    classDef human fill:#DCFCE7,stroke:#15803D,color:#052E16
    class A,B,C,E,F,G step
    class D human
```

Room time is predicted as a range (P50 · P80 · P90); room progress comes from the scanner (DICOM MPPS) or the
simulation, and completed scans recalibrate the ranges. Every schedule is an immutable, audited version: a
change is proposed, approved by someone with the right role, and can be rolled back. **Shadow Mode** runs the optimiser beside the live schedule and only reports what
it would have done.

### 🚨 The emergency path

```mermaid
sequenceDiagram
    autonumber
    participant ER as 🚑 ER staff / ambulance
    participant S as Smart CT Flow
    participant R as 🩺 Radiologist or chief radiographer
    participant CT as 🩻 CT team and room
    ER->>S: Register the emergency or pre-alert (type, ETA, readiness known)
    S->>S: What-if on the live queue for each room (CP-SAT)
    S-->>R: Recommended room, predicted door-to-CT, who is delayed
    R->>S: Approve (or reject)
    S->>CT: New schedule version · room held · team briefed
    ER->>S: Readiness reported on the way (IV line, contrast screen)
    Note over S,CT: The patient in the room always finishes first: no scan is interrupted
    ER->>CT: Patient arrives and is scanned in the held room
```

### 🏗️ Architecture

```
 Browser (React + TS + Vite)                     FastAPI backend (Python 3.12)
 ┌──────────────────────────────┐   REST /api/v1  ┌───────────────────────────────────────────────┐
 │ Live Orchestrator  ──────────┼───────────────▶ │ auth (JWT, 7 roles) · audit · idempotency      │
 │ Digital Twin       ──────────┼── WebSocket ──▶ │ queue engine · prep bays · live sim clock      │
 │ AI Predictor                 │  /ws/operations │ CP-SAT scheduler (OR-Tools) · emergency routing │
 │ offline demo: in-browser DES │                 │ immutable schedule versions + approval          │
 └──────────────────────────────┘                 │ ETA / duration models · forecast · batching     │
                                                  │ transfers + FHIR R4 mock adapter · Shadow Mode  │
 CT console (DICOM) ── MWL C-FIND, MPPS ────────▶ │ DICOM gateway: Modality Worklist + MPPS (SCP)   │
                                                  └──────────────┬───────────────┬────────────────┘
                                                        PostgreSQL / SQLite    Redis (optional fan-out)
```

## 📊 What the simulation shows

> [!NOTE]
> Simulation on synthetic data: a model of a department, not a measurement in a hospital. Method, intervals
> and caveats: [docs/BENEFIT.md](docs/BENEFIT.md).

> [!TIP]
> **How to read this.** A computer model of the department ran 200 made-up days twice: once the traditional way and
> once with Smart CT Flow, with exactly the same patients. "Strong traditional" is a department that has already
> made every improvement possible *without* software (an IV preparation area, pre-alerts sent straight to CT,
> transfers registered from the first call). The last column is the difference; minus means better. The range in
> brackets (the 95% interval) is where the true average difference very likely lies.

A normal day (95 patients, 4 emergencies), 200 simulated days, compared with a **strong traditional
department**: one that already places IV lines in a prep bay, sends pre-alerted emergencies straight to CT and
registers transfers from the referral call, all without software.

| Mean per day | Strong traditional | Smart CT Flow | Difference (95% CI) |
|---|---:|---:|---:|
| Average wait | 11.1 min | **7.2 min** | −3.9 (−4.3 to −3.5) |
| Long waits (P90) | 27.6 min | **17.2 min** | −10.4 (−11.4 to −9.4) |
| Overtime after 20:00 | 37.2 min | **0.2 min** | −37.0 (−45.2 to −29.7) |
| Emergency door-to-CT | 11.6 min | **10.3 min** | −1.4 (−1.7 to −1.0) |
| Transfer arrival-to-CT | 24.7 min | **22.3 min** | −2.3 (−3.2 to −1.5) |
| Routine patients delayed > 5 min by emergencies | 18.5 | **17.1** | −1.4 (−2.8 to −0.1) |

- **Most of the gain over a typical department comes from process changes, not the software**: of the
  16.7 minutes faster emergency door-to-CT, 15.4 come from the prep bay, pre-alert and team briefing alone.
- **Busy days are a trade-off:** on high-volume days (120 patients) routine waits are 3.0 min shorter than in the
  strong department and overtime is 198 instead of 380 minutes; booking tighter would trade waits for overtime.
  Until 17 Dec 2026 the plan crammed such days and waits were **16 min longer**; see the change note in
  [docs/BENEFIT.md](docs/BENEFIT.md).
- **Where it does not help:** if real room times run 20% longer than the model predicts, routine waits are
  2.9 min longer than in the strong department.
- **The ranges need local data:** the study predicts with a calibration fitted on separate synthetic days, and
  the P80 / P90 ranges hold for 81% / 91% of patients (targets 80% / 90%); uncalibrated they held 69% / 84%. A
  hospital must calibrate them on its own room times.

## 📖 Words we use

| Word | What it means here |
|---|---|
| **CT scan, CT room** | A CT scanner takes detailed X-ray pictures of the inside of the body. The demo department has two rooms: **CT-1** (fast lane) and **CT-2** (complex cases). |
| **Room time** | How long a patient occupies the scanner room: getting on the table, the scan, getting off, and cleaning. |
| **P50 / P80 / P90** | A range instead of one number. Half of similar patients are done within the **P50** time, 8 in 10 within **P80**, 9 in 10 within **P90**. |
| **Door-to-CT** | Minutes from an emergency patient arriving at the hospital door to the start of the scan. Shorter matters most for strokes. |
| **Pre-alert** | A call from an ambulance or another hospital *before* the patient arrives, so the room and the team can be ready. |
| **Referral, transfer** | A patient sent from another hospital. The **referring** hospital sends; the **receiving** hospital accepts. |
| **Contrast** | A dye injected into a vein so blood vessels and organs show clearly. It needs a few safety checks first. |
| **eGFR** | A blood test result for how well the kidneys work; it matters before contrast. |
| **IV line** | A thin tube in a vein, needed to inject contrast. Placing it *before* the room is free saves scanner time. |
| **Readiness card** | The patient's checklist of these facts, each *Not known*, *Reported* (who said it, how, when) or *Checked* (against the original). |
| **Prep bay** | An area outside the scanner room for IV lines and checks, so the scanner is not kept waiting. |
| **Schedule version, approval, rollback** | Every plan is saved as a numbered version. A new one only takes effect when an authorised person approves it; an older one can be restored. |
| **Shadow Mode** | Runs the planner beside real work and only reports what it would have done. It never changes anything. |
| **Digital twin** | A computer model of the department, used to compare ways of working on the same made-up patients. |
| **Synthetic, pseudonymised** | Synthetic: made up by a computer, no real person. Pseudonymised: shown with codes like `PX-G5E6` instead of names. |
| **DICOM worklist (MWL) and MPPS** | The standard language CT scanners speak. The worklist is the scanner's to-do list; MPPS is the scanner reporting "started" and "finished". |
| **HL7 FHIR** | A standard format for exchanging health records. Here it is a **mock**, not a certified connection. |
| **CP-SAT (OR-Tools)** | A free mathematical solver from Google that searches many possible orders for the best plan. |
| **Audit trail** | The record of who did what and when. Here it can only be added to, never edited or deleted. |
| **PDPA** | Thailand's Personal Data Protection Act: collect and show only the personal data each person needs. |

## 🚦 Where the project is

| Stage | Status |
|---|---|
| Hackathon prototype: predictions, planning, emergency routing, transfers, scanner interface, evidence | ✅ Working, on synthetic data |
| **Stage 0**: safety and usability fixes ("not known" answers, approval only after review, roles see only their part, happened vs entered times, an audit that cannot be edited, referral acceptance naming the doctor, "My work" per role, Thai/English, a clinical build without demo controls, a printable downtime list, automatic sign-out) | ✅ Done in software (December 2026) |
| **Stage 1**: readiness card, check against the paper original, referral message out and reply in, imaging-done-elsewhere decision, department rules page, referral measures | ✅ Done in software (December 2026) |
| **With a partner hospital**: a staff usability test ([USABILITY_TEST.md](docs/USABILITY_TEST.md)), one month observing real referrals ([OBSERVATION_PROTOCOL.md](docs/OBSERVATION_PROTOCOL.md)), a study of past data ([DATA_REQUEST.md](docs/DATA_REQUEST.md)), ethics approval | ⏳ Not started: needs a hospital |
| **Before any real patient**: the open hazards closed or accepted by a clinical safety officer, the medical-device question answered, a clinical evaluation | ⏳ Not started |

## 📚 Documentation

| Document | What it covers |
|---|---|
| [docs/DEMO.md](docs/DEMO.md) | Step-by-step demo walkthroughs, role by role |
| [docs/BENEFIT.md](docs/BENEFIT.md) | The measured benefit, with its uncertainty and where it does not help |
| [docs/HOSPITAL_FIT.md](docs/HOSPITAL_FIT.md) | Fitting it to a hospital: hours, rooms, adding a CT room, pre-alerts and readiness, importing room times, department rules, the readiness card and the referral message |
| [docs/DICOM.md](docs/DICOM.md) | CT scanner integration: Modality Worklist and MPPS |
| [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md) | Open data used for realism and interoperability checks |
| [docs/INTENDED_USE.md](docs/INTENDED_USE.md) | What a clinical version would be for, who uses it, what it does not do, and what must happen before real patients (draft) |
| [docs/HAZARD_LOG.md](docs/HAZARD_LOG.md) | 20 hazards with the controls and tests that check them, and 12 open actions (draft, not yet reviewed by a clinical safety officer) |
| [docs/DATA_REQUEST.md](docs/DATA_REQUEST.md) | The data a hospital would be asked for, what each dataset answers, and how it is protected (draft) |
| [docs/OBSERVATION_PROTOCOL.md](docs/OBSERVATION_PROTOCOL.md) | One month of paper observation of real referrals: what the CT team knew before arrival, and how long it had (draft, not started) |
| [docs/USABILITY_TEST.md](docs/USABILITY_TEST.md) | Two rounds of tasks with CT staff by role, what is measured and the pass criteria (draft, not run) |

## 🚀 Quick start

### Docker (PostgreSQL + Redis + API + UI)

```bash
docker compose up --build
```

- UI: http://localhost:8080 (nginx serves the build and proxies `/api`, `/ws`, `/fhir`)
- API docs (OpenAPI): http://localhost:8000/docs · health: http://localhost:8000/health

If 8000/8080 are taken: `SMARTCT_UI_PORT=18080 SMARTCT_API_PORT=18000 docker compose up --build`.

The backend runs `alembic upgrade head`, seeds reference data and one synthetic day (clock fast-forwarded
to 13:30, running at 10× simulated speed). For anything shared, create a `.env` next to
`docker-compose.yml` with at least `SMARTCT_JWT_SECRET` (≥ 32 chars), `SMARTCT_DEMO_PASSWORD` and
`POSTGRES_PASSWORD`. Without `SMARTCT_JWT_SECRET`, compose generates a development secret once into the
`state` volume (`SMARTCT_JWT_SECRET_FILE`) so a backend restart does not sign users out. With
`SMARTCT_ENVIRONMENT=production` the API refuses to start without a provided JWT secret (variable or existing
file) or with the published demo password.

### Local, without Docker (SQLite)

```bash
# backend
cd backend
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
cp .env.example .env                       # SQLite by default; set SMARTCT_JWT_SECRET for stable tokens
.venv/bin/uvicorn app.main:app --port 8000 # creates ./smartct.db and seeds a synthetic day

# frontend (another terminal, repo root)
npm install
npm run dev                                # http://localhost:5173 — proxies /api, /ws, /fhir to :8000
```

Point the dev proxy elsewhere with `SMARTCT_API_URL=http://host:port npm run dev`, or build the UI
against a remote API with `VITE_API_BASE=https://api.example npm run build`.

### Offline demo (no backend)

Run only the frontend (`npm run dev`, or open a static build). If `/health` is unreachable the app
switches to the **offline demo**: the original in-browser discrete-event simulation drives all three
tabs. The header shows *Offline demo*; when a server becomes reachable it offers *Server available ·
connect* (it never switches by itself).

### Clinical build (no demo controls)

```bash
npm run build:clinical                     # UI in dist-clinical/: no simulation controls, offline demo or account list
# API (backend/.env or the environment):
SMARTCT_CLINICAL_MODE=true                 # refuses simulation controls; the clock runs at real speed
SMARTCT_DEMO_PASSWORD=<your own password>  # the published demo password is refused
```

The clinical build hides everything meant only for demos. Until the app is connected to real events it still
runs one synthetic day, at real speed and without a pause button; the footer says the data is synthetic.

## 👥 Demo accounts (synthetic)

All accounts share `SMARTCT_DEMO_PASSWORD` (default `SmartCT-demo-2026`; change it for any shared
deployment: in production and clinical mode the API refuses to start with the published one).

| Username | Role | Typical use |
|---|---|---|
| `radtech` | radiologic technologist (chief radiographer) | operate queue, approve schedules, control the simulation |
| `radiologist` | radiologist | set clinical priority, approve emergency routing |
| `er.staff` | ER staff | register emergencies (cannot approve them) |
| `nurse` | nurse | prep-bay tasks |
| `coordinator.b` / `coordinator.a` | transfer coordinator (receiving B / referring A) | accept and track transfers |
| `analyst` | analyst | pseudonymised analytics, Shadow Mode, model training (no clinical fields) |
| `admin` | administrator | everything incl. users and audit |

## 🖥️ What the UI does with the server

| UI | Backend |
|---|---|
| Sign-in dialog, role badge, sign-out | `POST /api/v1/auth/login` (`session: "cookie"`), `GET /auth/me`, `POST /auth/logout`; the session token is in an HttpOnly cookie the page cannot read, and every change request carries the session's CSRF token |
| Live view: machine cards, queues, P50/P90 countdowns, KPIs, prep bays | `GET /queue/snapshot` + `snapshot` pushes on `/ws/operations` |
| Connection pill (Live / Reconnecting / Polling) | `/ws/operations`: the client sends `{"type":"auth","token":…}` as its first message (a token in the URL is refused with close code 4400, missing/invalid auth closes with 4401); exponential back-off + jitter; REST polling every 5 s while the socket is down; last state kept with a banner |
| Inject Emergency → routing preview | `POST /emergencies/what-if` (CP-SAT dry run per scanner, nothing saved); *Pre-alert (on the way)* with an expected arrival, the alert's source and what is known of CT readiness |
| Emergency board + target strip | today's emergencies (`emergencies` and `kpis.targets` in the snapshot): held room and ETA countdown, CT-readiness checklist (**Done**, radiologist **Waive** of the eGFR wait), **Arrived**, **ETA +5 min**, **Stand down** (`POST /emergencies/{id}/arrived`, `/eta`, `/readiness/{kind}`, `/stand-down`); door-to-CT against the department's target |
| Propose Re-Route → Approve & Commit / Reject | `POST /emergencies` (proposal) → `POST /emergencies/{id}/approve` with `expected_active_version` + `Idempotency-Key` |
| Schedule Approvals panel | pending versions from the snapshot; review (`GET /scheduler/plans/{id}`), approve, reject, re-optimize, re-preview a refused emergency proposal |
| Version history & rollback | `GET /scheduler/plans`; **Restore** a superseded version as a new version with a reason (`POST /scheduler/plans/{id}/rollback`, `scheduler:approve`) |
| Machine card: Report downtime / Mark available | `PUT /machines/{id}/status` with the machine row version; returns the downtime re-plan, which still needs approval (`machines:write`) |
| Machine card: *Scanner overdue* / **Room free** | a scanner-driven room whose scanner never reported the end: `scanner.release` / `overdue_min` in the snapshot; `POST /machines/{id}/release` (scanned, or left unscanned → back to the queue; `machines:write`) |
| Queue priority chip (P1–P3) | `PUT /examinations/{id}/priority` with an audited reason (`exams:priority`, radiologist); applies at the next approved re-plan |
| Transfer cards + route map | transfers in the snapshot (simulated ambulance position, ETA band, predicted CT-ready); **New referral** (`POST /transfers`, hospitals from `GET /transfers/hospitals`), accept, patient ready, ambulance departed, report traffic delay (`transfers:write`) |
| Event log | operational events (`events` in the snapshot + `event` pushes) |
| Notification bell | `GET /notifications`, read / read-all; critical pushes and staff-facing warnings also appear as toasts (patient-facing OPD/IPD updates stay in the list) |
| Digital Twin → *Server validation* | `POST /analytics/simulate` (independent Python DES, traditional vs. smart) |
| Digital Twin → *Measured benefit* | `GET /analytics/benefit` (stored 200-day study: smart vs a strong and a typical traditional department per scenario, 95% intervals, single days, prediction coverage, sensitivity) and `POST /analytics/benefit/run` (fresh seeds, `analytics:run`) |
| Digital Twin → *Shadow Mode* | `POST /shadow/run` (live snapshot: current schedule vs. AI plan by strategy; full-day replay: traditional vs. smart) and `GET /shadow/results`; marked *Not committed*, active version shown unchanged |
| AI Predictor → *Fit to your hospital* | opening hours and emergency targets (`GET`/`PUT /department/settings`, `department:settings`); each room's ED transport time, staff on site, injector priming, weight limit, ICU (`GET /machines`, `PUT /machines/{id}/settings`, `machines:write`); **Add a CT room** that works like its lane's reference room, and remove one that was never used (`POST /machines`, `DELETE /machines/{id}`, `department:settings`); **Tune predictions with your own room times**: a CSV of past room times without identifiers, checked on its later 30% (`POST /ai/calibration-import/preview`, `analytics:run`) and applied as the starting point of live recalibration (`/apply`, `DELETE /active`, `ai:train`) |
| *Open case* (referral or emergency) → readiness card, timeline, audit | `GET /cases/{transfer\|emergency}/{id}` and `…/audit`; record what was reported with its source (`POST …/readiness/{key}/report`, `readiness:record`), check it against the original after arrival (`…/check`, `readiness:check`), acknowledge a risk or a difference and decide on imaging done elsewhere (`…/acknowledge`, `…/outside-imaging/decision`, `clinical:decide`, radiologist) |
| Referral → *Send what we need* / *Paste reply* | `GET /transfers/{id}/message` (Thai text to copy into the hospitals' own channel; nothing is sent by the system), `POST …/message/sent`; `POST …/reply/preview` (fixed rules, saves nothing) and `POST …/reply` (only the ticked items, saved as reported by LINE) |
| Live view → *Department rules* / *Referral measures* / *Approval measures* | per-pathway readiness rules, the IV request text, the idle sign-out time and how long an emergency routing may wait for approval before its alert repeats (`PUT /department/settings`, `department:settings`); `GET /analytics/referral-measures` (counts and minutes only, held back below five cases, `analytics:run`); `GET /analytics/approval-measures` (each proposal's outcome by kind and role, emergency waits, alerts repeated, rooms forced away from the software's pick, approvals within 10 seconds; counts and minutes only, `analytics:run`) |
| AI Predictor → *Live operations models* | `POST /ai/predict/duration`, `GET /ai/forecast/emergencies`, `GET /analytics/process-mining`, `GET /ai/accuracy` (live P80/P90 coverage against the 80/90% targets and how the active model is calibrated) |

Buttons a role may not use are disabled with an explanation; the server enforces the same RBAC
(403) and audits denials.

## ⚙️ Backend features

- **Queue engine (phase 1).** OPD / IPD / ICU / ER / transfer patients; CT-1 fast-track (64-slice) and
  CT-2 complex lane; external prep tasks (check-in, screening, eGFR, gown, IV in 3 prep bays) never
  count as room time; per-patient P50/P80/P90 room-occupancy estimates; live simulated clock driven by
  hidden synthetic "truth" so predictions are genuinely tested.
- **Emergency routing (phase 2).** Case 1 (one room frees clearly earlier) / Case 2 (similar finish →
  compare remaining scan, changeover, transport, in-room setup, staff readiness, P90 risk). Queue-aware:
  emergencies already scheduled keep their place. OR-Tools CP-SAT with lexicographic objectives
  (emergency door-to-CT first, then weighted wait / changeover / disruption / overtime), warm-started
  from a complete greedy hint on the solver's integer grid. Active scans are never interrupted (locked);
  proposals are immutable versions that need human approval; optimistic concurrency
  (`expected_active_version`, row-versioned head); rollback. When approving one version expires other
  proposals, an emergency's routing is automatically re-proposed and any patient left outside the active
  schedule (e.g. a just-accepted transfer) gets a covering re-plan — both still await human approval, so
  no patient silently drops out of the queue.
- **Prediction & optimisation (phase 3).** Transparent component baseline (Fenton–Wilkinson log-normal
  sums + epistemic term) with per-protocol median calibration and conformal P80/P90 spread factors
  refitted from completed sessions; optional quantile gradient boosting (scikit-learn HGB by default;
  LightGBM or CatBoost with `pip install -r requirements-ml.txt`, or `SMARTCT_ML_EXTRAS=true` for the Docker
  image) with split-conformal calibration on a held-out set, registry, activation and restore on restart; transfer ETA with reported delays; seasonal Poisson emergency-demand forecast with
  backtest; smart batching (contrast/protocol changeover); notifications with de-duplication,
  update-in-place, retry with back-off, read status and history.
- **Inter-hospital transfers (phase 4).** Request → accept → patient ready → depart → arrive → CT-ready;
  pre-registration, CT buffer reservation, ETA/CT-ready recalculation on traffic reports; FHIR R4-shaped
  `ServiceRequest`, `Task`, `Patient`, `Encounter`, `Observation`, `AuditEvent`, transaction-bundle intake
  and `$validate` (mock adapter — not a certified integration).
- **CT scanners over DICOM.** Optional gateway (pynetdicom) serving the Modality Worklist (C-FIND) and
  Modality Performed Procedure Step (N-CREATE / N-SET). Any room can be handed from the simulation to its
  scanner: the console's worklist is the approved schedule only, and MPPS IN PROGRESS / COMPLETED /
  DISCONTINUED drive the room, with the active scan locked like any other. Unscheduled scans keep the room busy
  and alert staff; discontinued scans go back to staff; a scan whose end never comes is flagged and staff release
  the room with **Room free** (its room time is then not used for calibration). Tested with dcm4che, dcmtk and pynetdicom, not with a
  real scanner. See [`docs/DICOM.md`](docs/DICOM.md).
- **Fitting to a hospital.** Pre-arrival alerts from an ambulance crew or a referring hospital: routing for the
  expected arrival, the room held only after approval, staff called in during the journey, a briefing to the CT
  team, ETA updates, arrival and stand-down. A CT-readiness checklist per emergency (contrast screen, kidney
  function where the pathway waits for it, IV line) whose open items delay the release in routing and planning.
  An emergency board with today's door-to-CT against the department's targets. Opening hours that drive the
  planner's overtime, the utilisation KPI and the day's booking; each room's local facts (ED transport time,
  staff on site, injector, weight limit, ICU), and adding a CT room (a copy of its lane's reference room that
  joins the plan once a re-optimisation using it is approved). An import of the department's own past room times (CSV, identifier
  columns refused, only aggregates kept) that is fitted on the earlier 70%, checked on the later 30% and, once an
  authorised user applies it, becomes the starting point of live recalibration. All versioned and audited. See
  [`docs/HOSPITAL_FIT.md`](docs/HOSPITAL_FIT.md).
- **Benefit evaluation.** Smart vs two traditional baselines (a typical department, and a strong one credited with
  every process change that needs no software: prep bay, an idle room helping, pre-alerted emergencies sent straight
  to CT, transfers registered from the referral call) on the same synthetic patients, 200 days per scenario (normal,
  high volume, CT down, many emergencies). It reports 95% intervals, the share of days better, the spread of single
  days, how much of the gain over a typical department is process change and how much is the software, P80/P90
  coverage and a ±duration-error sensitivity check. The study is stored and re-checked against the code by a test.
  See [`docs/BENEFIT.md`](docs/BENEFIT.md).
- **Shadow Mode.** Runs the optimiser or a full-day replay beside operations on a read-only session guard
  (any write raises); compares outcomes; never commits a schedule.
- **Platform.** 117 REST operations under `/api/v1`, 9 FHIR R4 operations and `/health`; WebSocket
  `/ws/operations` (JWT in the first message — never in the URL, topics, ping/pong), JWT + 7-role RBAC, audit trail (incl. denied attempts),
  idempotency keys, login rate limiting, request IDs, security headers, Alembic migrations
  (PostgreSQL; SQLite fallback), Redis pub/sub fan-out when configured (with per-process client presence,
  so the engine process keeps pushing snapshots and delivering notifications to clients of other processes).

## 🎬 Scenarios

`POST /api/v1/simulation/reset {"scenario": …}` (or the scenario picker in the Live toolbar) loads:

| Scenario | What happens |
|---|---|
| `normal` | 95 patients, 2 morning emergencies, 5 transfers |
| `high_volume` | 120 scheduled patients |
| `uneven` | contrast-heavy cohort overloads the complex lane |
| `emergency_case1` / `emergency_case2` | a stroke arrives when one room frees clearly earlier / both finish at similar times |
| `multi_emergency` | stroke, trauma and PE within 7 minutes (each needs approval) |
| `delayed_transfer` | ambulance hits an 18-min traffic hold; ETA, CT-ready and notifications update |
| `machine_downtime` | CT-1 down ~40 min; downtime re-plan proposed for approval |
| `prealert` | an ambulance announces a suspected stroke 15 min ahead; the IV line is still needed on arrival |
| `shadow` | normal day for Shadow Mode comparisons |

```bash
cd backend
python scripts/run_scenarios.py                    # every scenario end-to-end, KPIs table
python scripts/run_scenarios.py multi_emergency --approve-after 3
python scripts/seed.py --scenario high_volume      # seed the configured database
python scripts/train_models.py --samples 6000      # train + evaluate the quantile model (add --activate)
python scripts/benefit_study.py                    # smart vs traditional, 200 days per scenario (docs/BENEFIT.md)
python scripts/prealert_effect.py --seeds 20       # what a pre-alert changes, paired days (docs/HOSPITAL_FIT.md)
python scripts/load_test.py --api http://localhost:18101 --api http://localhost:18102 --clients 200  # multi-process
```

### Open data (realism and interoperability)

The synthetic generator is shaped by aggregate statistics from public data, and the interfaces are checked
against independent open-source tools. Details, licences and results: [`docs/DATA_SOURCES.md`](docs/DATA_SOURCES.md).

```bash
pip install -r requirements-data.txt               # offline tooling only (pandas, pyosmium)
python scripts/derive_nhamcs_profile.py            # CDC NHAMCS 2016-2019 → emergency timing, mix, ages
python scripts/derive_road_profile.py --osrm-version v26.11.0  # OpenStreetMap + local OSRM → detour, speed
python scripts/fhir_interop_check.py --synthea …   # Synthea patients in, HAPI FHIR validator on everything out
python scripts/mine_event_log.py --sepsis          # 4TU Sepsis Cases log through the XES/CSV event-log import
python scripts/dicom_interop_check.py --api …      # dcm4che + dcmtk against the DICOM gateway (docs/DICOM.md)
```

`run_scenarios.py` simulates the human approver (`--approve-after N` minutes, `-1` = never) and says so in
the audit comment.

## ✅ Tests

```bash
cd backend && SMARTCT_ENVIRONMENT=test .venv/bin/python -m pytest
# the same suite on PostgreSQL (a disposable, empty database; production uses PostgreSQL):
SMARTCT_TEST_DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/empty_db .venv/bin/python -m pytest
```

Covers queue allocation, Case 1 / Case 2 routing, CP-SAT vs. greedy under short time limits, active-scan
protection, immutable versions / approval / rollback / idempotency, re-planning of emergency and transfer
proposals invalidated by another approval, RBAC and API security, predictions and calibration, notifications + WebSocket, FHIR, Shadow
Mode isolation (table fingerprints unchanged), transfers, scenarios, 95 / 120 / 200-patient scale runs, the
DICOM worklist / MPPS workflow (including real DICOM associations over TCP) and Room free, pre-arrival alerts
(routing for the arrival, room hold, readiness, ETA, stand-down, targets), department hours and room settings, a
third CT room (planned, scanned in, routed to, replayed by Shadow Mode, removable only while unused), browser
sessions (HttpOnly cookie, CSRF token, WebSocket origin check),
the room-time import (identifier refusal, later-data check, live recalibration from it), schema upgrades of an existing
database (and, with `SMARTCT_TEST_POSTGRES_URL` pointing at a disposable PostgreSQL, the migrations on an empty
one, including the audit log's append-only trigger), and the benefit study (baselines, CT downtime, prediction error,
coverage, interval statistics, and that the stored study still matches the code). Stage 0–1 added tests for
"not known" answers never becoming "no", server-side sign-out and the idle sign-out setting, the clinical mode,
department rules, the readiness card (report, check against the original, radiologist acknowledgement, the case
history on the department's clock), the referral message and the pasted reply (fixed-rule reader, nothing saved
unconfirmed, wrong patient refused), referral measures, and referring hospitals refused the CT department's case
record.

Frontend: `npm test` (Vitest + Testing Library: WebSocket client, approval/rollback, Shadow Mode,
downtime, priority and transfer controls, accuracy card, emergency board, Room free, Fit to your hospital,
tab loading, chart data vs. simulation, Thai/English, the clinical build, idle sign-out, the case dialog and
readiness card, the referral message dialogs, department rules, referral measures, the printable downtime list),
`npm run lint && npm run build`.

Browser end-to-end checks (headless Chromium through `playwright-core`; install it once with
`npx playwright-core install chromium-headless-shell`). See [`docs/DEMO.md`](docs/DEMO.md) for set-up:

| Script | Checks |
|---|---|
| `npm run e2e:backend` | sign-in, live data, emergency propose → approve across roles, pre-alert → held room → readiness → stand-down, clinical priority, downtime re-plan, rollback, notifications, Shadow Mode, benefit study (intervals, coverage, live re-run), transfer referral workflow, predictor panels, room settings, the room-time import check, adding and removing a CT room, optional server restart → reconnection (`E2E_STOP_CMD` / `E2E_START_CMD`), offline fallback |
| `npm run e2e:a11y` | axe-core WCAG 2.0–2.2 A/AA rules on the sign-in dialog and every view, server mode and offline demo |
| `npm run e2e:demo` | the 14 frontend acceptance checks in the offline demo |

CI: [`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs the backend tests (with Redis, and the
PostgreSQL schema and audit-trigger tests), the whole backend suite again on PostgreSQL, frontend lint / type
check / unit tests / build, and the three browser suites against a live backend.
[`.github/workflows/security.yml`](.github/workflows/security.yml) checks the Python and npm packages for known
vulnerabilities (`pip-audit`, `npm audit`) on every push and weekly, and Dependabot proposes updates monthly for a
person to review.

## 🔧 Configuration

See [`backend/.env.example`](backend/.env.example). Key variables: `SMARTCT_DATABASE_URL`,
`SMARTCT_REDIS_URL`, `SMARTCT_JWT_SECRET`, `SMARTCT_DEMO_PASSWORD`, `SMARTCT_CORS_ORIGINS` (also the UI origins
whose WebSocket may use the session cookie), `SMARTCT_SESSION_COOKIE_SECURE` (default: on in production, so serve
the UI over HTTPS there),
`SMARTCT_CLINICAL_MODE` (clinical build: no simulation controls, no published password, real-speed clock),
`SMARTCT_SIM_SPEED`, `SMARTCT_SIM_AUTOSTART`, `SMARTCT_OPTIMIZER_TIME_LIMIT_S`, `SMARTCT_PLANNING_QUANTILE`,
`SMARTCT_OPTIMIZER_DETERMINISTIC` (same input → same plan under any CPU load; on by default only in the test
environment), `SMARTCT_DICOM_ENABLED` / `_PORT` / `_AE_TITLE` / `_ALLOWED_AETS` (the scanner gateway), `SMARTCT_SYNTHETIC_PROFILE` (`empirical`, the default, uses the public-data profiles;
`builtin` restores the original hand-set generator exactly), and for Docker builds `SMARTCT_ML_EXTRAS=true`
(LightGBM + CatBoost).

## ⚠️ Known limitations

- Not ready for patients. The draft [hazard log](docs/HAZARD_LOG.md) leaves seven hazards at a level a clinical
  safety officer would have to accept. Open gaps include: no escalation when an emergency routing waits for
  approval, fixed approver roles, no monitoring of how often proposals are accepted unchanged, a clinical build
  that still runs a simulated clock, and no usability test with staff yet. No regulator has been asked whether it
  is a medical device ([INTENDED_USE.md](docs/INTENDED_USE.md)).
- The readiness card, the referral message and the reply reader assume no LINE, HOSxP, RIS or PACS interface and
  no digitised referral documents: staff copy the message out and paste the reply in, and the original is checked
  on paper at arrival. Whether the card answers a real gap is unmeasured until the observation month
  ([OBSERVATION_PROTOCOL.md](docs/OBSERVATION_PROTOCOL.md)). The readiness rules shipped are examples until a
  department saves its own. Facts entered at registration (the older readiness flags) are not on the card, and
  the referral measures count only the card's items.
- Synthetic data and a simulated clock throughout; models are trained and evaluated on synthetic data
  only. Emergency timing, mix and ages follow US emergency-department statistics (NHAMCS) and transfer
  routes follow OpenStreetMap road routing in one example region; neither is the deploying hospital's own
  data, and there is no traffic data (congestion and incidents are synthetic). After calibration, coverage on synthetic data is near nominal: trained models 0.80–0.81 (P80) and
  0.90–0.91 (P90) on 3,000 fresh samples; the live baseline 76–80% / 90–95% over full simulated days. Real
  data could behave differently — watch *Prediction accuracy* (`GET /api/v1/ai/accuracy`).
- The measured benefit (`docs/BENEFIT.md`) is simulation output on synthetic data, against traditional
  departments that are themselves models; its 95% intervals cover variation between simulated days, not how
  well the model matches a real department. Most of the gain over a typical department comes from process changes
  a department can make without software (15.4 of the 16.7 minutes of emergency door-to-CT on a normal day).
  Against a strong department that has them, the software's own effect is largest on overtime (about none on
  normal days, 198 vs 380 minutes on high-volume days, but more than the strong department on 24 of 800 days);
  routine waits are 3–5 minutes shorter in every scenario and emergencies reach CT about 1.4 minutes sooner (better
  on 72–79% of days), without pushing more routine patients back. Busy days trade waits against overtime, and the
  P50 × 1.15 booking floor that sets the balance is a judgment call. The waits gain reverses if real durations run
  20% longer than the calibrated model predicts. The simulation predicts with a calibration fitted on separate
  synthetic days (P80/P90 held 81% / 91%; uncalibrated 69% / 84%): it assumes the department has calibrated on
  its own history. Earlier versions overstated the emergency gain as about 10 minutes (corrected 16 Dec 2026)
  and showed 16 minutes *longer* waits on busy days from a cramming rule (fixed 17 Dec 2026); see the notes in
  `docs/BENEFIT.md`.
- Pre-alerts are typed in by staff: no ambulance, GPS or EMS system is connected, and the ETA error is synthetic.
  In the live simulation a pre-alert alone shortened door-to-CT by a median 0.4 min (better on 11 of 18 paired
  days, once 6 min worse); with the IV line and screen done before arrival by 8.4 min, a gain that comes mostly from
  that process change rather than the software (`docs/HOSPITAL_FIT.md`). Holding the room on the routine patient's
  P90 instead of its median was tested and dropped: no measurable emergency gain, 2–4 min more empty room per
  pre-alert. Which pathways wait for kidney function is
  the department's rule (the shipped defaults are examples). Opening hours do not change the benefit study or the synthetic arrival windows,
  and an added CT room is live everywhere but the benefit study, the Digital Twin, Shadow Mode's whole-day replay
  and the offline demo, which model the two reference rooms; a trained model predicts an added room as its lane's
  reference room. The room-time import has been
  tried only on synthetic exports. It adjusts a trained quantile model only for the version that was in use when
  the file was checked, and a trained model's adjustment does not learn from live sessions.
- FHIR R4 support is a mock adapter, not a certified interface. Its resources pass the HAPI FHIR R4
  validator with no errors and it accepts Synthea-generated patients, but no real HIS/RIS/PACS, HL7 v2,
  GPS or traffic integration exists.
- The DICOM gateway (Modality Worklist + MPPS) passes checks with dcm4che, dcmtk and pynetdicom but has
  never talked to a real CT scanner; vendor consoles differ and need a site test. Room-out after a scan is
  estimated (MPPS has no such event), there is no TLS (AE-title allow-list and loopback binding only), and no
  images, PACS or RIS orders. Details in [`docs/DICOM.md`](docs/DICOM.md).
- CP-SAT runs with a few-second budget and a rolling window (24 jobs) plus a greedy tail; results are
  good but not proven optimal. With a wall-clock budget (the default outside tests) two runs on the same
  input can return different, equally valid plans under different CPU load; set
  `SMARTCT_OPTIMIZER_DETERMINISTIC=true` for reproducible demos.
- One simulation engine per database (lease-based). Several API processes can share PostgreSQL + Redis:
  `scripts/load_test.py` with two processes on one laptop (synthetic day, not a capacity guarantee) kept
  200 WebSocket clients on live snapshots (~0.9/s, worst gap 1.3 s, none starved), delivered 4,000/4,000
  cross-process events (p50 70 ms, p95 ≈ 320 ms) and served 49 HTTP requests/s. `GET /queue/snapshot` costs
  ≈ 39 ms of one process (27 queries ≈ 13 ms; the rest is loading ≈ 1,200 ORM rows and computing KPIs), so a
  process serves ≈ 25 per second and more concurrent callers queue (p50 ≈ 0.2 s at 8, ≈ 0.85 s at 32). The
  UI fetches it on load and after the user's own actions, and polls it every 5 s only while its WebSocket is
  down (otherwise snapshots are pushed). If many clients lose the WebSocket at once, add processes or cache
  it per engine tick. Writes racing the engine tick in another
  process can return 409 *modified concurrently*: nothing is overwritten, the UI shows the conflict and the
  user re-checks and retries (no automatic retry; the load-test script does retry); within one process a
  lock serialises them. The Docker image runs one process by default.
- The offline demo and the server use different simulation engines, so their numbers differ.
- Browser sessions use an HttpOnly, SameSite=Strict cookie (Secure and `__Host-` named in production, which
  therefore needs HTTPS), so script injected into the page cannot read the token; changes also need the session's
  CSRF token, because other ports on the same host count as the same site. Injected script could still act
  within the open page, which the UI image's strict Content-Security-Policy (same-origin scripts and connections
  only, no inline script, no framing) makes hard. Signing out ends every session of that user on the server (a
  per-user token version rather than a session list), so a copied cookie or token stops working; on a computer
  signed in twice, both are signed out. Otherwise tokens expire after 8 h. Scripts and API clients still use
  bearer tokens.
- Accessibility: axe-core (WCAG 2.0–2.2 A/AA) passes on every view, and six colour tokens were darkened
  for 4.5:1 text contrast (`--color-subtle`, `--color-muted`, `--color-primary`, `--color-success`,
  `--color-warning`, `--color-teal` in `src/index.css`). Automated rules cover only part of WCAG; screen
  reader (VoiceOver/NVDA) and keyboard-only passes are manual and listed in `docs/DEMO.md`.

---

<p align="center"><sub>🏥 <b>Smart CT Flow</b> · hackathon prototype · all patients, hospitals, routes and timings are synthetic and pseudonymised · clinical priorities and every schedule change are set or approved by authorised staff · not a clinically validated medical device</sub></p>

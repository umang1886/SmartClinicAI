# SmartClinic AI: Product Requirements Document

**One ID. One Platform. Complete Healthcare.**

> This file defines **what** to build. `SOLUTION.md` defines **how** it works technically. `IMPLEMENTATION_GUIDE.md` defines **in what order** to build it.
> Where the original PRD was unclear, a decision is recorded in section 13.

## 0. Mandatory owner instructions

### 0.1 Design
> Design the entire web app with a natural, human-made professional UI. Avoid the typical AI-generated look, excessive gradients, glowing effects, oversized rounded cards, and unnecessary animations. Use clean layouts, balanced spacing, consistent typography, subtle colors, realistic dashboards, and thoughtful details. The design should feel like a real product carefully designed by an experienced human UI/UX designer, not an AI-generated website. Prioritize usability, simplicity, consistency, and a premium professional appearance.

### 0.2 Authentication
> Implement a secure role-based authentication system. Public users must only be able to register and log in as Patients. Automatically assign the Patient role during registration without showing any role selection. Doctor, Receptionist, Laboratory Staff and Pharmacist must use a separate Staff Login page in which they select their role and sign in.

## 1. What we are building
SmartClinic AI is a complete clinic management platform that connects all major patient-related activities in one system. It manages the whole patient journey: registration, appointment booking, doctor consultation, laboratory tests, pharmacy services, final billing, payment and follow-up.

It is one web application with separate dashboards for different users. Each user logs in and accesses the features required for their role.

The system has **exactly five panels**: Patient Portal, Receptionist/Admin Panel, Doctor Panel, Laboratory Panel and Pharmacy Panel. AI voice calling, AI lab report explanation and WhatsApp notifications are **shared features**, not separate panels.

## 2. Roles

| Role | System value | Panel | Account created by |
|---|---|---|---|
| Patient | `patient` | Patient Portal | Self-registration, or walk-in registration at reception |
| Receptionist / Admin | `receptionist` | Receptionist/Admin Panel | Seed/admin script |
| Doctor | `doctor` | Doctor Panel | Seed/admin script |
| Laboratory Staff | `lab_staff` | Laboratory Panel | Seed/admin script |
| Pharmacist | `pharmacist` | Pharmacy Panel | Seed/admin script |

## 3. Authentication requirements
- **AUTH-1** Patient sign-up fields: full name, mobile number, email, date of birth, gender, password. No role field anywhere.
- **AUTH-2** An OTP is sent to the mobile number. The account is activated only after successful verification.
- **AUTH-3** The server assigns the `patient` role. Any role sent by the browser is ignored.
- **AUTH-4** Patients log in with mobile number and password at `/login`.
- **AUTH-5** Staff log in at `/staff/login` with a role selector, work email and password.
- **AUTH-6** If the selected role does not match the account's stored role, login fails with "Incorrect email, password or role." Do not reveal which part was wrong.
- **AUTH-7** No public staff registration exists.
- **AUTH-8** Each role can open only its own routes and APIs, enforced on the server.
- **AUTH-9** Patient ID is an identifier, never a password.

## 4. Panel 1: Patient Portal
Used by patients to create an account, book appointments and access their clinic information.

| ID | Feature | Requirement |
|---|---|---|
| PT-1 | Sign up / Login | Name, mobile number, email and required details |
| PT-2 | OTP verification | Account activates after OTP succeeds |
| PT-3 | Unique Patient ID | Permanent ID generated once and used for all future visits |
| PT-4 | Book by form | Choose doctor or speciality, date, available slot, reason for visit |
| PT-5 | Book by AI call | Patient requests a call; AI calls the registered number, asks doctor/speciality, date and time, checks slots, saves only after confirmation |
| PT-6 | My Appointments | Upcoming and previous appointments |
| PT-7 | Medical History | Previous visits, prescriptions, allergies, lab reports |
| PT-8 | Lab Reports | View and download reports, read AI explanations |
| PT-9 | Prescriptions | View and download doctor-approved prescriptions |
| PT-10 | Bills & Payments | Final invoices, payment status, history, receipts |
| PT-11 | Follow-up | Recommended next visit date and confirmed appointment details |
| PT-12 | AI report explanation | A button on an uploaded report. AI reads test names, values, units and the laboratory's reference ranges and produces a simple-language explanation, Low/Normal/High indicators based on those ranges, and an easy summary |

**Acceptance:** a patient can never see another patient's data, even by changing an ID in the URL.

## 5. Panel 2: Receptionist / Admin Panel
| ID | Feature | Requirement |
|---|---|---|
| RC-1 | Dashboard | Today's appointments, waiting patients, checked-in patients, pending bills |
| RC-2 | Walk-in registration | Register walk-ins and generate Patient IDs |
| RC-3 | Search patient | By Patient ID, mobile number or name |
| RC-4 | Appointment management | View, confirm, reschedule, cancel |
| RC-5 | Check-in | Verify identity and mark checked in |
| RC-6 | Visit ID and token | A new Visit ID and queue token for every visit |
| RC-7 | Live queue | Waiting, With Doctor, Lab Pending, Pharmacy Pending, Ready for Billing, Paid |
| RC-8 | Final billing | One bill combining consultation, completed lab tests and dispensed medicines |
| RC-9 | Payment entry | Record cash or UPI; view verified online payment status |
| RC-10 | Invoice and receipt | Generate final invoice and payment receipt |
| RC-11 | Clinic settings (admin) | Manage doctor schedules, consultation fees and lab test prices |

## 6. Panel 3: Doctor Panel
| ID | Feature | Requirement |
|---|---|---|
| DR-1 | Login | Secure staff account |
| DR-2 | Queue | Today's appointments and waiting patients |
| DR-3 | Patient record | Open authorised record by Patient ID |
| DR-4 | History | Previous visits, conditions, allergies, prescriptions, reports |
| DR-5 | Consultation | Symptoms, observations, clinical assessment |
| DR-6 | Diagnosis / notes | Save assessment and clinical notes |
| DR-7 | Prescription | Medicine name, dosage, frequency, duration, instructions |
| DR-8 | Lab order | Select tests (CBC, glucose and others) and send to the laboratory |
| DR-9 | Report review | View reports and AI summaries; the doctor makes the final clinical interpretation |
| DR-10 | Follow-up date | Set recommended next visit date |

**Acceptance:** allergies are clearly visible while the doctor writes a prescription.

## 7. Panel 4: Laboratory Panel
Used by lab staff to view prescribed tests, manage progress and upload reports.

| ID | Feature | Requirement |
|---|---|---|
| LB-1 | Dashboard | New orders, pending samples, tests in progress, reports awaiting upload |
| LB-2 | Patient and visit verification | Staff enters Patient ID; OTP goes to the patient's mobile; after verification the system finds the current Visit ID and its test orders |
| LB-3 | Test selection | Show all tests prescribed for the visit; staff select those the patient is taking. Each test has a predefined charge |
| LB-4 | Status | Sample Collected, In Progress, Completed |
| LB-5 | Upload report | PDF uploaded under the verified patient, linked to the Visit ID and medical record |
| LB-6 | Portal visibility | Patient can view and download the report |
| LB-7 | Charges | Completed test charges are added to the current Visit ID |
| LB-8 | Notification | WhatsApp message with a secure portal link when the report is uploaded; optional PDF attachment |

The patient only provides the Patient ID. OTP verifies identity; the system manages the Visit ID internally, keeping visits, orders, reports and bills separate.

## 8. Panel 5: Pharmacy Panel
Used by pharmacists to dispense against doctor-approved prescriptions and manage inventory.

| ID | Feature | Requirement |
|---|---|---|
| PH-1 | Dashboard | Pending prescriptions, medicines to dispense, low stock, expiry alerts |
| PH-2 | Prescription orders | View prescriptions approved by doctors |
| PH-3 | Verification | Patient ID plus OTP, then the current visit's prescription appears |
| PH-4 | Selection | View name, dosage, frequency, quantity; select available medicines; show unavailable status |
| PH-5 | Dispensing | Record medicine and quantity under the Visit ID |
| PH-6 | Stock update | Reduce the selected batch automatically |
| PH-7 | Inventory | Name, manufacturer, purchase price, selling price, expiry, quantity |
| PH-8 | Batches | Batch number, expiry and quantity stored per batch |
| PH-9 | Expiry alerts | Warn on near expiry; block expired batches |
| PH-10 | Low stock alerts | When stock falls below the minimum |
| PH-11 | Supplier and purchase | Supplier details, purchases, received stock |
| PH-12 | Returns and wastage | Returned, damaged, expired medicines |
| PH-13 | History | Dispensed medicines and stock movement reports |

**Stock rule (FEFO, First Expiry First Out):** among valid batches, the one expiring first is dispensed first. Only dispensed medicines are billed.

## 9. Shared features

### 9.1 AI voice calling
- Patient requests a booking call; AI calls the registered number and asks doctor/speciality, date and time.
- It checks real availability and offers open slots. The appointment is saved only after confirmation.
- The doctor sets the follow-up date; the system calls a reminder one day before.
- If unanswered: configured retry or WhatsApp reminder.

### 9.2 WhatsApp notifications
Appointment confirmation, rescheduling and cancellation; lab report ready (secure portal link); payment confirmation and receipt; follow-up reminders.

### 9.3 AI lab report explanation (in the Patient Portal)
- Reads test name, value, unit and reference range supplied by the laboratory.
- Compares values with the range shown on that report and flags low, within range or high.
- Explains medical terms simply and prepares a short summary for the doctor.
- It **only explains report information**. It does not diagnose or prescribe. The doctor makes the final medical decision.

## 10. Complete patient workflow
1. **Account:** patient signs up, verifies mobile by OTP, receives a permanent Patient ID.
2. **Booking:** by form or AI call; availability is checked and the appointment confirmed.
3. **Arrival:** receptionist verifies Patient ID and identity, checks in; Visit ID and token are generated.
4. **Doctor:** opens the patient from the queue and views authorised history.
5. **Consultation:** symptoms and notes recorded, prescription created, lab tests ordered if needed.
6. **Laboratory (if required):** verifies patient, performs tests, uploads reports under the same visit.
7. **Report ready:** appears in the portal, notification sent, AI explanation available, doctor reviews.
8. **Pharmacy (if required):** verifies patient, checks prescription and stock, dispenses from a valid batch, updates stock, adds charges.
9. **Final bill:** all charges under the Visit ID are combined once services are complete.
10. **Payment:** online, or cash/UPI at reception. No advance payment.
11. **Receipt:** after verified payment, bill is Paid and a PDF receipt appears in the portal.
12. **Follow-up:** reminder one day before the date set by the doctor; slot availability is checked before confirming a time.

`Registration → Patient ID → Appointment → Check-in → Visit ID → Consultation → Laboratory (if required) → Pharmacy (if required) → Final Bill → Payment → Receipt → Follow-up`

## 11. Billing
- No advance payment. One final bill after all services.
- Consultation charge, completed test charges and dispensed medicine charges attach to the active Visit ID.
- Receptionist checks completed services and issues one invoice.
- Payment: online, cash or UPI. Receipt only after verification.

Example: Consultation ₹500 + CBC ₹300 + Glucose ₹100 + Medicines ₹200 = **₹1,100**.

## 12. Patient ID and Visit ID
- **Patient ID** is permanent, format `SC-2026-00125`.
- **Visit ID** is new for each visit, format `VIS-2026-00451`.
- Patient ID links the long-term record; Visit ID links one visit's notes, orders, charges and invoice.
- The patient only needs to remember and give the Patient ID at Reception, Laboratory and Pharmacy.

**Example:** Rahul registers and gets a Patient ID, books an appointment, is checked in (Visit ID and token), consults the doctor who prescribes and orders a CBC. The lab uploads the report, AI explains it, the doctor reviews. The pharmacist dispenses and stock updates. One bill is generated, Rahul pays and gets a receipt, and a follow-up reminder is scheduled.

## 13. Clarifications and decisions
The original PRD did not fully define these. Change them here first if the owner decides otherwise.

| # | Topic | Decision |
|---|---|---|
| D1 | ID format (`SC-125` and `SC-2026-00125` both appeared) | Use `SC-YYYY-NNNNN` and `VIS-YYYY-NNNNN` |
| D2 | Who creates staff and catalog data | Seed script creates staff; Receptionist/Admin manages schedules, fees, test prices. No sixth panel |
| D3 | Walk-in who later signs up | Same verified mobile links to the existing Patient ID |
| D4 | Family members sharing a mobile | Version 1: one mobile number per patient |
| D5 | Open visits | One open visit per patient at a time |
| D6 | Patient declines a test or medicine, or it is out of stock | Mark `declined` or `unavailable` with a reason; not billed; does not block billing |
| D7 | Sending report PDF on WhatsApp | Secure link by default; PDF attachment off by default for privacy |
| D8 | "Automatic" bill | Charges accumulate automatically; receptionist reviews and finalises |
| D9 | Booking confirmation | Form bookings of an open slot are confirmed immediately |
| D10 | Patient without phone access at lab/pharmacy | Receptionist verifies identity and grants a logged, one-visit override |

## 14. Non-functional requirements
- Responsive: patient pages work from 360px width; staff panels are designed for desktop and tablet.
- Accessibility: keyboard usable, visible focus, readable contrast, status never shown by colour alone.
- Security: server-side authorisation, private file storage, audit log for record access.
- Privacy: collect consent for calls, WhatsApp and AI processing. Review India's Digital Personal Data Protection law before real patient use.
- Time zone `Asia/Kolkata`; currency INR.
- Lists paginate; common pages load in about 2 seconds on a normal connection.

## 15. Out of scope for version 1
Native mobile apps, multiple clinic branches, insurance claims, video consultation, a sixth admin panel, AI diagnosis or AI prescribing.

## 16. Definition of done
The full example in section 12 works end to end, each role sees only its own panel, stock and totals are correct, and the UI follows section 0.1.

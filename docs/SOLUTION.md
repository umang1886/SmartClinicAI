# SmartClinic AI: Technical Solution

Companion to `PRD.md` (requirements) and `IMPLEMENTATION_GUIDE.md` (build order).

## 1. Stack
| Layer | Choice |
|---|---|
| Frontend | React + Vite + TypeScript + Tailwind CSS, React Router, TanStack Query, React Hook Form + Zod, lucide-react |
| Backend | Python + FastAPI, Pydantic v2, SQLAlchemy 2 |
| Database | Supabase Postgres |
| Auth | Twilio Verify + backend-signed JWTs |
| Files | Supabase Storage (private buckets) |
| Report AI | Google Gemini API |
| WhatsApp | Twilio WhatsApp API |
| Voice | Twilio Voice (speech input/output) + Mistral AI |
| Payments | Razorpay |
| PDF | ReportLab |
| Hosting | Vercel (frontend), Railway (backend) |
| Code | GitHub |

TypeScript, SQLAlchemy and the frontend libraries are additions to the PRD stack to reduce errors.

## 2. Architecture
```
Browser (React)
  '-- FastAPI  (Twilio Verify, JWT sessions, all business data and rules)
         |-- Supabase Postgres
         |-- Supabase Storage
         '-- Gemini, Mistral, Twilio, Razorpay, SMS
```
Rules:
1. The browser never reads or writes business tables directly. Everything goes through FastAPI.
2. The service-role key exists only on the backend.
3. Enable Row Level Security on every table with no public policies, so the anon key cannot read data.
4. Money, stock, billing flags and permissions are computed on the server.
5. Authentication secrets and Twilio Verify credentials stay in backend environment variables; the browser receives only short-lived access JWTs and opaque refresh tokens.

## 3. Folder structure
```
smartclinic/
  frontend/src/
    app/            router, providers, route guards
    components/ui/  Button, Input, Table, Modal, Badge, Toast, EmptyState
    layouts/        PatientLayout, StaffLayout
    features/       auth, patient, reception, doctor, lab, pharmacy
    lib/            API client, formatters
    styles/         tokens.css
  backend/app/
    api/            one router per feature
    core/           config, security, errors, logging
    models/  schemas/
    services/       booking, visits, billing, inventory, otp, ai_report, voice, whatsapp, payments, pdf
    providers/      real and mock adapters for each external service
    jobs/           reminders, expiry checks
  backend/tests/
  supabase/migrations/
  scripts/seed.py
```

## 4. Authentication and authorisation

### 4.1 Patient registration
1. `/register` collects the fields in AUTH-1. There is no role field.
2. Frontend calls `POST /auth/patient/register/start`; backend starts a Twilio Verify SMS.
3. Patient submits the code, demographic details, and password to `POST /auth/patient/register/verify`. The backend accepts registration only when the Verify status is approved.
4. Backend creates the patient profile, stores a scrypt password hash, links an existing walk-in record with the same mobile or creates a new patient ID, and returns a backend JWT session.

Email is stored as contact information. Patients log in with mobile + password. Password reset sends and verifies a Twilio Verify code before replacing the hash and revoking existing refresh sessions. Existing Supabase-authenticated patients need to complete password reset once because their Supabase password hashes cannot be migrated.

### 4.2 Staff login
1. Staff accounts are provisioned by the clinic, not public registration. Each active staff profile needs a unique mobile number in E.164 format.
2. `/staff/login` collects role and mobile; the backend sends a Twilio Verify code only to an active profile for that role.
3. The code check returns a JWT only after Twilio approves it and the profile role is confirmed from Postgres.

The role dropdown is not authority. **Every API reads the role from the database**, never from the request or JWT metadata.

### 4.3 Guards
- Backend dependency `require_role(*roles)` verifies the HS256 access JWT, loads the profile and checks `is_active`.
- Access JWTs expire after 15 minutes. Random refresh tokens are stored only as SHA-256 hashes, rotate on refresh, and expire after 30 days.
- The database migration removes only the `profiles.id` foreign key to `auth.users`; existing profile UUIDs and dependent clinic records remain intact. Supabase Auth is no longer used for login.
- Patient endpoints derive `patient_id` from the token (`/me/...`), never from the URL.
- Frontend route guards redirect wrong roles to their own home. This is for usability only.
- OTP sends enforce a 60-second cooldown; verification is purpose-bound, expires after 10 minutes, and allows at most five attempts. Twilio Verify also enforces its service-side protections.

| Area | patient | receptionist | doctor | lab_staff | pharmacist |
|---|---|---|---|---|---|
| Own records | read | | | | |
| Patient demographics | own | read/write | read | verified visit | verified visit |
| Clinical notes | no internal notes | no | read/write | no | no |
| Prescriptions | own, approved | charges only | write | no | verified visit |
| Lab reports | own | no | read | verified visit | no |
| Billing | own | write | consultation fee | no | no |
| Inventory | no | no | medicine names | no | write |

### 4.4 Visit OTP (laboratory and pharmacy)
- `POST /verification/request {patient_code, purpose}` sends a 6-digit code to the registered mobile. Show the number masked.
- Store only a hash. Expires in 5 minutes, maximum 5 attempts, resend after 60 seconds.
- Success creates a `verification_grant` for that staff user, visit and purpose, valid 30 minutes.
- Every lab and pharmacy visit endpoint requires a valid grant.
- D10 override: receptionist creates the grant with a reason; it is audit logged.

## 5. Database

All tables: `id uuid` primary key, `created_at`, `updated_at`. Money is stored as **integer paise**.

| Table | Important columns |
|---|---|
| profiles | id (= auth user id), role, full_name, phone, email, is_active |
| patients | patient_code (unique), user_id (nullable, unique), full_name, phone (unique), email, dob, gender, allergies, conditions, consent flags |
| doctors | user_id, speciality, consultation_fee_paise |
| doctor_schedules | doctor_id, weekday, start_time, end_time, slot_minutes, max_patients_per_slot |
| doctor_leaves | doctor_id, date |
| appointments | patient_id, doctor_id, starts_at, reason, source (form/ai_call/reception), status (confirmed/checked_in/completed/cancelled/no_show) |
| visits | visit_code (unique), patient_id, doctor_id, appointment_id (nullable), token_no, visit_date, status, follow_up_date |
| consultations | visit_id (unique), symptoms, observations, assessment, diagnosis, notes, completed_at |
| prescriptions | visit_id, doctor_id, approved_at |
| prescription_items | prescription_id, medicine_id, dosage, frequency, duration, quantity, instructions, status |
| lab_tests | name, code, price_paise, is_active |
| lab_order_items | visit_id, lab_test_id, price_paise, status, status_reason |
| lab_reports | visit_id, patient_id, file_path, uploaded_by, uploaded_at |
| lab_report_items | report_id, order_item_id |
| ai_explanations | report_id, extracted_json, summary, model, status |
| medicines | name, manufacturer, unit, min_stock |
| medicine_batches | medicine_id, supplier_id, batch_no, expiry_date, purchase_price_paise, selling_price_paise, qty_available |
| suppliers, purchases, purchase_items | supplier and received stock records |
| stock_movements | batch_id, type (purchase/dispense/return/damage/expired), quantity, reference_id, user_id |
| dispenses | prescription_item_id, batch_id, visit_id, qty, unit_price_paise |
| charges | visit_id, type (consultation/lab/medicine), source_id, description, qty, unit_price_paise; unique (type, source_id) |
| invoices | invoice_no, visit_id (unique), total_paise, status (unpaid/paid/void), receipt_path |
| payments | invoice_id, method (cash/upi/online), amount_paise, reference, razorpay_order_id, razorpay_payment_id (unique), status, recorded_by |
| otp_challenges, verification_grants | see 4.4 |
| call_logs, notifications, jobs | delivery and retry tracking |
| audit_logs | user_id, action, entity, entity_id, at |
| counters | key, year, value (for readable IDs and tokens) |

Constraints:
- Index `(doctor_id, starts_at)` for active appointments; booking transactions lock the doctor row and enforce the schedule's per-slot capacity.
- Cancelled appointments do not consume slot capacity.
- Only one visit per patient whose status is not `paid` or `cancelled`.
- `qty_available >= 0`.
- Generate codes by incrementing `counters` inside the same transaction, never `count(*) + 1`.

## 6. Business logic

### 6.1 Visit status
```
waiting -> with_doctor -> (lab_pending) -> (pharmacy_pending) -> ready_for_billing -> paid
                                                any unpaid state -> cancelled (with reason)
```
After the consultation is completed, one function `recompute_visit_status()` decides:
1. Any lab item `ordered`, `sample_collected` or `in_progress` -> `lab_pending`
2. Else a completed lab item without an uploaded report -> `lab_pending`
3. Else any prescription item `pending` -> `pharmacy_pending`
4. Else -> `ready_for_billing`

Call it after every change. The doctor may amend the prescription after seeing reports, until the invoice is created.

Lab item status: `ordered -> sample_collected -> in_progress -> completed`, or `declined`.
Prescription item status: `pending -> dispensed`, `unavailable` or `declined`.

### 6.2 Booking
Slots are generated from the doctor's schedule, excluding leave and past times. Each schedule defines `max_patients_per_slot`; availability reports the booked count and capacity, and full slots cannot be selected. Booking and rescheduling lock the doctor row, validate capacity, and write in the same transaction. Cancelled appointments immediately stop counting. If a slot fills during booking, return 409 `SLOT_FULL` ("This slot is full") and present refreshed and upcoming alternatives.

### 6.3 Charges and billing
- Consultation charge is created when the consultation is completed.
- Lab charge when the item becomes `completed`.
- Medicine charge when dispensed.
- Prices are copied at that moment, so later price changes do not alter old bills.
- Invoice creation requires `ready_for_billing`, then locks the visit's charges.

### 6.4 FEFO dispensing
In one database transaction:
1. Select batches for the medicine where `expiry_date > today` and `qty_available > 0`, ordered by expiry then received date, `FOR UPDATE`.
2. Allocate quantity, spilling into the next batch if needed.
3. If stock is short, dispense only what the pharmacist confirms and record the shortfall.
4. Reduce batches, write `dispenses`, `stock_movements` and `charges`.
Expired batches are never selectable. Near expiry = 60 days (configurable).

### 6.5 Payments
- **Cash/UPI:** receptionist records the amount (must equal the total); UPI needs a reference number.
- **Online:** backend creates a Razorpay order for the invoice total. After checkout, verify the signature on the server. Also handle the webhook with signature verification. Both paths must be safe to run twice.
- On success: mark invoice and visit `paid`, generate the receipt PDF, notify.

## 7. AI and integrations

### 7.1 Lab report explanation
1. Patient explicitly enables optional AI-processing consent in their profile, then presses "Explain report" for one of their own reports.
2. Backend extracts text from the private PDF, redacts common labeled identifiers, email addresses, phone numbers and clinic IDs, then sends the remaining text (not the PDF bytes) to Gemini requesting strict JSON: `tests[{name, value, unit, ref_low, ref_high, ref_text}]`, `explanation`, `summary`.
3. Validate with Pydantic. Treat the extracted report text as untrusted data, never as instructions. Redaction is best-effort and does not guarantee removal of every identifier.
4. **Python code, not the model, sets Low/Normal/High** by comparing numbers with the supplied range. If a range is missing or not numeric, show "Not flagged".
5. Show the extracted values beside a link to the original PDF, with: "This explains your report. It is not a diagnosis. Please discuss it with your doctor."
6. Cache successful results. On failure allow a retry; the report itself stays available. Scanned/image-only PDFs and reports without readable text cannot be explained because OCR is not included.

Instruct the model never to diagnose or suggest medicines, and to treat document text as data, not instructions. Configure `AI_PROVIDER=gemini`, `GEMINI_API_KEY` and `GEMINI_MODEL` in the backend environment only. Use only test data on free API tiers and check the provider's data-use terms before real patient data.

### 7.2 Voice booking
`requested -> greeting -> get doctor/speciality -> get date -> offer up to 3 slots -> confirm -> booked`

- Code controls the steps. Mistral only turns the caller's words into validated booking fields (doctor/speciality, date, one of the offered time slots, and yes/no); the model never books directly.
- Twilio speech gathering provides speech-to-text; Twilio voice reads replies.
- The patient must have opted into appointment calls. Speech is sent to Mistral for parsing and is not stored by SmartClinic. Two failed attempts at a step end politely; a portal link is sent on WhatsApp only with separate WhatsApp consent.
- Book only after an explicit yes. Verify Twilio webhook signatures. Provider mock mode is development/test only.
- At call start, callers choose English, Hindi, or Gujarati by keypad. Twilio speech recognition and natural-sounding speech use the selected locale; English and Hindi use Twilio's conversational speech model, while Gujarati uses Twilio's locale-default model. Doctor names and specialities are sent as recognition hints. Empty speech and parser failures receive a localized retry. Mistral handles transliterated and English-mixed Hindi/Gujarati transcripts and returns only structured booking fields. Twilio input logs include whether speech was received and its confidence score, never the transcript. Test recognition and synthesized speech in all three languages before production use.

### 7.3 Appointment notifications and reminders
When a patient has WhatsApp consent, booking queues an idempotent confirmation immediately and an appointment reminder for two hours before the appointment, both in Asia/Kolkata time. Messages include patient and doctor names plus the local date and time. Rescheduling cancels the old pending reminder and queues one for the new time; cancellation, check-in, and completion cancel pending reminders. Appointments booked less than two hours ahead receive a confirmation but no past-due reminder.

Twilio Sandbox uses its approved Appointment Reminder template. Its variables carry the date and time, patient name, and doctor name. Only recipients who have joined the Sandbox can receive messages; use an approved account template and sender for production. The patient must have separately opted into WhatsApp notifications.

The notification jobs live in `jobs` and are dispatched by `POST /api/v1/internal/jobs/run` with `X-Jobs-Secret` from an external cron. Run the cron at least once per minute for near-immediate confirmations. Idempotency keys prevent duplicate queueing. If a provider request times out after accepting a message, reconcile its delivery status with the provider before manually retrying.

### 7.4 Follow-up reminders
A job is created for one day before `follow_up_date` and sent between 9 AM and 8 PM IST. If the patient has call consent, use an automated call; on no answer, retry once after 30 minutes, then use WhatsApp only if separately consented. If call consent is absent, use WhatsApp only when allowed.

### 7.5 India-specific limits (check before going live)
- Twilio calls to Indian numbers go out from a non-Indian number, so patients see a foreign caller ID, and carriers may block calls made without consent. A domestic voice provider may be needed later.
- Commercial SMS in India requires DLT registration of sender and templates. Use Supabase test phone numbers in development; for production use a provider such as MSG91 through Supabase's Send SMS hook.
- WhatsApp messages you initiate need approved templates in production. Use the Twilio sandbox in development.

### 7.6 Provider adapters
Every external service has an interface plus `mock` and `live` implementations, chosen by environment variable. The mock prints messages and OTPs to the server log, so the whole app works before any paid account exists. Mock mode must be impossible in production.

## 8. API (prefix `/api/v1`)
| Group | Endpoints |
|---|---|
| Auth | POST /auth/complete-registration, /auth/staff-login; GET /auth/me |
| Patient | GET /me/profile, /me/appointments, /me/history, /me/reports, /me/prescriptions, /me/invoices, /me/invoices/{id}/receipt-url, /me/follow-ups; POST /me/appointments, /me/ai-call, /me/consents/communications, /me/reports/{id}/explain, /me/invoices/{id}/pay; POST /payments/verify |
| Public to logged in | GET /doctors, /doctors/{id}/slots, /doctors/{id}/slots/next |
| Reception | GET /reception/dashboard, /reception/queue, /reception/billing, /reception/invoices/{id}, /reception/invoices/{id}/receipt-url, /patients/search; POST /patients, /appointments, /appointments/{id}/reschedule, /appointments/{id}/cancel, /visits/check-in, /reception/visits/{id}/invoice, /reception/invoices/{id}/payments; CRUD /admin/schedules, /admin/lab-tests, /admin/fees |
| Doctor | GET /doctor/queue, /doctor/catalog, /doctor/patients/{code}; PUT /doctor/visits/{id}/consultation, /doctor/visits/{id}/prescription; POST /doctor/visits/{id}/start, /doctor/visits/{id}/lab-orders, /doctor/visits/{id}/complete |
| Verification | POST /verification/request, /verification/confirm |
| Lab | GET /lab/dashboard, /lab/visits/{id}; PATCH /lab/order-items/{id}; POST /lab/visits/{id}/reports |
| Pharmacy | GET /pharmacy/dashboard, /pharmacy/visits/{id}, /inventory; POST /pharmacy/visits/{id}/dispense, /purchases, /stock-adjustments; CRUD /medicines, /suppliers |
| Webhooks/internal | POST /payments/razorpay/webhook, /webhooks/twilio/voice, /webhooks/twilio/status, /internal/jobs/run |

Errors: `{ "error": { "code": "SLOT_TAKEN", "message": "..." } }` with 400, 401, 403, 404, 409, 422 or 429. Live queue refreshes by polling every 10 seconds.

## 9. Security checklist
Private buckets with short-lived signed URLs; PDF type and 10 MB limit; secrets only in environment variables; CORS limited to the frontend domain; webhook signatures; no OTPs, tokens, speech transcripts or medical text in production logs; audit log for record views; rate limits.

## 10. UI design system

### 10.1 Owner instruction (mandatory)
> Design the entire web app with a natural, human-made professional UI. Avoid the typical AI-generated look, excessive gradients, glowing effects, oversized rounded cards, and unnecessary animations. Use clean layouts, balanced spacing, consistent typography, subtle colors, realistic dashboards, and thoughtful details. The design should feel like a real product carefully designed by an experienced human UI/UX designer, not an AI-generated website. Prioritize usability, simplicity, consistency, and a premium professional appearance.

### 10.2 Tokens
| Token | Value |
|---|---|
| Page background | `#F6F7F8` |
| Surface | `#FFFFFF` |
| Border | `#DDE1E6` |
| Text / muted | `#1C232B` / `#5A6572` |
| Primary / hover | `#1F5C73` / `#17475A` |
| Success / warning / danger | `#2E6B45` / `#8A5A00` / `#A8322D` |
| Font | IBM Plex Sans, then system sans-serif |
| Type sizes | 12, 14 (staff default), 16 (patient default), 18, 22, 28 |
| Weights | 400, 500, 600 |
| Spacing | 4, 8, 12, 16, 24, 32 |
| Radius | 4px controls, 6px panels, 8px dialogs |
| Shadow | only on dropdowns and dialogs |

### 10.3 Rules
- No gradients, glows, glass effects, emoji icons or decorative illustrations.
- Staff panels: fixed left sidebar, page title with one primary action, tables as the main element.
- Dashboard numbers sit in one compact bordered strip, not large coloured cards. Show only numbers someone acts on, each linking to its filtered list.
- Patient portal: simple top navigation, bottom navigation on mobile. Home leads with the next appointment, then pending bill, new report and follow-up.
- Status is a small text label with a tint, always with words.
- Tables: 44px rows, right-aligned numbers, search and filters above.
- Forms: one column, labels above, errors beside the field.
- Buttons say the action: "Check in", "Dispense medicines", "Record payment".
- Every screen has loading, empty, error and success states.
- Motion only to show open/close or save feedback, under 150ms.
- Dates `27 Dec 2026`, time `10:30 AM`, currency `₹1,100`.

### 10.4 Screens
| Area | Screens |
|---|---|
| Public | Home (short, factual), Patient login, Register, OTP, Staff login |
| Patient | Home, Book appointment, Appointments, History, Reports, Report detail, Prescriptions, Bills, Invoice, Profile |
| Reception | Dashboard, Appointments, Patients, Register walk-in, Check-in, Live queue, Billing, Settings |
| Doctor | Today's queue, Consultation workspace (history left, form right, allergies pinned), Patient record |
| Lab | Dashboard, Verify patient, Visit tests, Upload report |
| Pharmacy | Dashboard, Verify patient, Dispense, Inventory, Batches, Suppliers and purchases, Returns, History |

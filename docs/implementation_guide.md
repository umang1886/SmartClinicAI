# SmartClinic AI: Implementation Guide for Antigravity

## 1. How to use these files
1. Create an empty folder `smartclinic`, make `docs/` inside it, and copy `PRD.md`, `SOLUTION.md` and this file there.
2. Create `AGENTS.md` in the project root with the content of section 2. Antigravity reads it as project rules.
3. Open the folder in Antigravity and send the starting prompt in section 3.
4. Build **one phase at a time**. Test it, commit it, then ask for the next.

## 2. Content for `AGENTS.md`
```markdown
# SmartClinic AI project rules

## Read first
docs/PRD.md (what), docs/SOLUTION.md (how), docs/IMPLEMENTATION_GUIDE.md (order).
If they conflict: PRD wins for behaviour, SOLUTION for design. Report the conflict.

## Working rules
- Build only the phase I ask for. Start with a short plan and wait for approval.
- Do not add features, panels or roles. There are exactly five panels.
- Do not change the stack without asking.
- Never put secrets in code. Keep .env.example current.
- Write tests for auth, permissions, billing and stock.
- After each phase, run tests and the app, then report what works and what does not.
- Never claim something works if you did not run it.

## Non-negotiables
- Public registration creates Patients only. No role selector. Server assigns the role.
- Staff sign in only at /staff/login with role selection; role is verified in the database.
- Every API checks the role on the server. Patients access only their own data.
- Money is integer paise, calculated on the server.
- Stock uses FEFO inside a transaction; expired batches are blocked.
- AI explains lab reports only. No diagnosis, no prescribing. Code sets Low/Normal/High.

## Design
Design the entire web app with a natural, human-made professional UI. Avoid the typical
AI-generated look, excessive gradients, glowing effects, oversized rounded cards, and
unnecessary animations. Use clean layouts, balanced spacing, consistent typography,
subtle colors, realistic dashboards, and thoughtful details. The design should feel like
a real product carefully designed by an experienced human UI/UX designer, not an
AI-generated website. Prioritize usability, simplicity, consistency, and a premium
professional appearance.
Use the tokens in docs/SOLUTION.md section 10.

## Authentication
Implement a secure role-based authentication system. Public users must only be able to
register and log in as Patients. Automatically assign the Patient role during registration
without showing any role selection. Doctor, Receptionist, Laboratory Staff and Pharmacist
must use a separate Staff Login page in which they select their role and sign in.
```

## 3. Starting prompt
```
Read AGENTS.md and every file in docs/. Do not write code yet.
1. Summarise the five panels and the patient workflow.
2. List anything unclear or contradictory.
3. Propose your plan for Phase 0.
Wait for my approval.
```

## 4. Accounts and environment

Supabase is required for application data. External services remain in development mock mode until configured.

| Service | Needed from phase |
|---|---|
| Supabase, GitHub | 0 |
| Gemini API key | 9 |
| Razorpay test mode | 8 (live test) |
| Twilio, Mistral | 10 |
| SMS provider, Vercel, Render | 11 |

`backend/.env.example`
```
APP_ENV=development
FRONTEND_URL=http://localhost:5173
DATABASE_URL=
SUPABASE_URL=
SUPABASE_ANON_KEY=
SUPABASE_SERVICE_ROLE_KEY=
SMS_PROVIDER=mock
VERIFICATION_OTP_CHANNEL=patient_portal
WHATSAPP_PROVIDER=mock
VOICE_PROVIDER=mock
PUBLIC_API_URL=
AI_PROVIDER=mock
PAYMENT_PROVIDER=mock
GEMINI_API_KEY=
GEMINI_MODEL=
MISTRAL_API_KEY=
MISTRAL_MODEL=
TWILIO_ACCOUNT_SID=
TWILIO_AUTH_TOKEN=
TWILIO_SMS_NUMBER=
TWILIO_VOICE_NUMBER=
TWILIO_WHATSAPP_NUMBER=whatsapp:+14155238886
TWILIO_WHATSAPP_APPOINTMENT_TEMPLATE_SID=HXb5b62575e6e4ff6129ad7c8efe1f983e
TWILIO_WHATSAPP_VERIFICATION_TEMPLATE_SID=
RAZORPAY_KEY_ID=
RAZORPAY_KEY_SECRET=
RAZORPAY_WEBHOOK_SECRET=
JOBS_SECRET=
```
`frontend/.env.example`
```
VITE_API_URL=http://localhost:8000/api/v1
VITE_SUPABASE_URL=
VITE_SUPABASE_ANON_KEY=
```

## 5. Build phases
Each phase has tasks, a prompt and a check. Do not move on until the check passes.

### Phase 0: Foundation
- Folder structure (SOLUTION 3), Vite React TypeScript, Tailwind with design tokens, FastAPI health endpoint, linting, `.env.example`, `.gitignore`, README.
- Base components: Button, Input, Select, Table, Modal, Badge, Toast, EmptyState.
- **Prompt:** "Implement Phase 0."
- **Check:** both apps start; a component preview page matches the design rules.

### Phase 1: Database and seed data
- SQL migrations for all tables and constraints (SOLUTION 5), RLS enabled.
- `scripts/seed.py`: 1 receptionist, 2 doctors with schedules and fees, 1 lab staff, 1 pharmacist, 10 test patients, lab tests (CBC ₹300, Glucose ₹100 and others), medicines with several batches including a near-expiry and an expired one.
- Read staff passwords from environment variables; never hard-code them.
- **Check:** migrations run on an empty database; seed can run twice without duplicates.

### Phase 2: Authentication and roles
- Register, OTP, patient login, password reset, staff login, `require_role`, route guards, layouts for five panels.
- Registration and password-reset OTPs use Supabase Auth directly. Configure the Supabase Phone provider with Twilio credentials and its SMS template in Supabase Authentication settings; backend visit OTPs use the channel selected by `VERIFICATION_OTP_CHANNEL`. A number listed under “Test Phone Numbers and OTPs” uses its configured fixed code and will not receive a real SMS, so remove production/test-recipient numbers from that list. Implement and test registration resend plus Supabase `verifyOtp`; never hardcode or bypass OTP verification.
- **Check:**
  - [ ] Register page has no role field
  - [ ] Sending `role=doctor` in the request still creates a patient
  - [ ] Doctor account choosing "Pharmacist" is rejected
  - [ ] Patient cannot sign in on Staff Login or call staff APIs

### Phase 3: Patients and appointments
- Profile, Patient ID generation, doctor list, slots, booking form, My Appointments; receptionist search, walk-in registration, reschedule, cancel.
- **Check:** two people booking the same slot gives one success; a walk-in who later registers keeps the same Patient ID.

### Phase 4: Check-in and queue
- Check-in, Visit ID, token, live queue, reception dashboard, clinic settings.
- **Check:** every visit gets a new ID; a second open visit is blocked.

### Phase 5: Doctor panel
- Queue, history, consultation, prescription, lab orders, follow-up date, consultation charge, status recompute.
- **Check:** completing a visit moves it to the right queue status.

### Phase 6: Laboratory panel
- Visit OTP and grants, test selection, statuses, PDF upload, charges, patient report view, mock notification.
- **Check:** no access without OTP; a wrong or expired OTP fails; the report is linked to the right visit; patient B cannot open patient A's file.
- By default, `VERIFICATION_OTP_CHANNEL=patient_portal` makes active lab/pharmacy codes appear only in the authenticated patient's portal; staff still has to enter the code to open the visit. The code is derived from the challenge ID and server secret, not stored or sent to a phone. Patients must have an account linked to their patient record and be signed in. For local development/test only, `VERIFICATION_OTP_CHANNEL=terminal` prints visit OTPs in the backend terminal; this mode is disabled outside development/test and must never be enabled in Railway production. Alternatively, choose `VERIFICATION_OTP_CHANNEL=whatsapp` with `WHATSAPP_PROVIDER=twilio`, `TWILIO_WHATSAPP_NUMBER`, and an approved `TWILIO_WHATSAPP_VERIFICATION_TEMPLATE_SID`, or `VERIFICATION_OTP_CHANNEL=sms` with `SMS_PROVIDER=twilio` and an SMS-capable `TWILIO_SMS_NUMBER`. Both Twilio channels use `TWILIO_ACCOUNT_SID` and `TWILIO_AUTH_TOKEN`. WhatsApp requires patient consent and an approved Authentication template; Sandbox recipients must have joined the Sandbox. SMS to Indian numbers may require DLT registration, and Twilio trial accounts may restrict recipients to verified numbers. Failed Twilio sends return an error instead of logging the code. Patient registration and password-reset OTPs remain managed by Supabase Auth. Configure `SUPABASE_SERVICE_ROLE_KEY` only in the backend environment and apply the private report-storage migration before testing uploads.

### Phase 7: Pharmacy panel
- Verification, dispensing with FEFO, inventory, batches, suppliers, purchases, returns, wastage, alerts, history.
- **Check:** earliest valid batch used first; split across batches works; expired batch blocked; stock never negative under two simultaneous dispenses.
- Apply `20261227222800_pharmacy_stock_movement_reasons.sql` before using stock history or return/damage/expiry adjustments. `PHARMACY_NEAR_EXPIRY_DAYS` controls the expiry-alert window (default 60 days). Local OTPs use the development-only mock delivery described in Phase 6.

### Phase 8: Billing and payments
- Invoice, cash/UPI entry, Razorpay test checkout, signature check, webhook, receipt PDF, patient bills.
- **Check:** ₹500 + ₹300 + ₹100 + ₹200 = ₹1,100; a repeated webhook does not pay twice; declined items are not billed.
- Apply `20261227225000_billing_receipts.sql` before testing invoices or receipt downloads; it creates the private receipt bucket and payment-order idempotency indexes.
- Local development uses `PAYMENT_PROVIDER=mock`; mock checkout is rejected outside development/test. For Razorpay test mode, set `PAYMENT_PROVIDER=razorpay`, `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, and `RAZORPAY_WEBHOOK_SECRET` in the backend environment. Configure Razorpay webhooks for `payment.captured` and `payment.failed` at `/api/v1/payments/razorpay/webhook`.
- Receipts use private Supabase Storage and require the backend-only `SUPABASE_SERVICE_ROLE_KEY`. Cash/UPI payments must exactly match the invoice total; UPI requires a transaction reference.
- The development-only patient test checkout is `POST /api/v1/me/invoices/{id}/mock-pay`; real payment confirmation always requires a captured Razorpay payment and valid signature.

### Phase 9: AI report explanation
- Patient-controlled opt-in/withdrawal consent, a Gemini adapter with strict JSON validation, server-computed range flags, a fixed disclaimer, and cached explanations with retry after failures.
- Set backend-only `AI_PROVIDER=gemini`, `GEMINI_API_KEY`, and `GEMINI_MODEL` to enable Gemini. Keep the key out of the frontend and source control. AI processing stays unavailable until these settings are configured.
- The backend extracts text from private PDFs and redacts common labeled identifiers, email addresses, phone numbers, and clinic IDs before sending the remaining text to Gemini; it does not send the original PDF bytes. Scanned/image-only PDFs and unreadable text cannot be explained (OCR is not included).
- Patients must explicitly enable optional AI processing in their profile. A patient can explain only their own report. Explanations use code-derived flags and a fixed non-diagnostic disclaimer; failed requests can be retried. Use test data until the provider's data-use terms have been reviewed.
- **Check:** flags match the printed ranges on at least three sample reports; missing range shows "Not flagged"; text inside a PDF cannot change the AI's rules.

### Phase 10: WhatsApp, voice booking and reminders
- Apply `20261228120000_voice_booking_state.sql` and `20261229170000_appointment_whatsapp_notifications.sql`; they add voice session state, notification idempotency, and a cancelled notification status.
- Patient profile communication consents can be changed at any time. Automated calls require call consent; WhatsApp verification codes, reminders, and updates require WhatsApp consent. Call transcripts are sent to the configured Groq or Mistral parser and are not stored by SmartClinic.
- Booking calls begin with a language choice that accepts either keypad input or spoken language names: English, Hindi, or Gujarati. The selected Twilio speech-recognition and text-to-speech locale is retained for the session; Twilio automatically selects a compatible speech provider/model and can fail over if a provider is unavailable. The Gather includes doctor/speciality hints, allows callers twenty seconds to start speaking, and uses automatic speech-end detection. Empty input or parser errors receive up to two retries. Callers can use keypad choices for doctor, slot, and confirmation steps; speech remains available for names and dates. The configured parser accepts transliterated and English-mixed Hindi/Gujarati transcripts and returns structured booking fields; its network timeout is bounded to keep the webhook within Twilio's response window, and it never books without explicit confirmation. Voice logs report speech presence, Twilio confidence, parsed-field presence, and provider HTTP status without recording transcript text or credentials.
- Development uses `WHATSAPP_PROVIDER=mock` and `VOICE_PROVIDER=mock`. For Railway, set `WHATSAPP_PROVIDER=twilio`, `VOICE_PROVIDER=twilio`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_VOICE_NUMBER`, and `TWILIO_WHATSAPP_NUMBER=whatsapp:+14155238886`. Set `VOICE_PARSER_PROVIDER=groq` with `GROQ_API_KEY` and `GROQ_MODEL` (the current structured-output example is `openai/gpt-oss-20b`), or select `mistral` and provide `MISTRAL_API_KEY` and `MISTRAL_MODEL`. Keep provider keys in Railway Variables only; never commit them or put them in the frontend. Groq pricing and free-tier eligibility depend on account/model, so confirm usage limits before enabling live calls with patient data. The Sandbox Appointment Reminder Content SID is configured by default; set `TWILIO_WHATSAPP_APPOINTMENT_TEMPLATE_SID` only when overriding it.
- Activate the Twilio WhatsApp Sandbox and have each test patient join it from WhatsApp. The Sandbox accepts only its approved templates and only joined recipients. The appointment messages use its Appointment Reminder template, placing the appointment date/time, patient name, and doctor name in the template variables. Production use requires a registered sender and approved template.
- A confirmed booking with WhatsApp consent queues a confirmation immediately and a reminder exactly two hours before the appointment in Asia/Kolkata time. Voice bookings trigger a post-response background dispatch for the confirmation; the external job runner remains required for reminders and other queued jobs and should run at least once per minute. Reschedule cancels the old pending reminder and schedules a new one; cancellation, check-in, and completion cancel pending reminders. A booking made less than two hours before its time gets a confirmation but no past-due reminder.
- For real Twilio callbacks, set `PUBLIC_API_URL` to the public API origin (use an HTTPS tunnel in development) and configure a strong `JOBS_SECRET`. Callbacks are signature-verified. Use the Twilio WhatsApp sandbox for development; production-initiated WhatsApp messages need approved templates.
- `POST /api/v1/internal/jobs/run` with the `X-Jobs-Secret` header processes due jobs. Configure an external cron. Follow-up reminders are scheduled for 9 AM IST the day before; unanswered calls retry once after 30 minutes and then use WhatsApp only with consent.
- **Check:** consent is enforced; each language selection produces the matching Twilio locale and uses automatic speech-provider selection/failover; Railway logs distinguish empty/low-confidence recognition from unparsed booking details without exposing speech text; a voice booking is created only after an explicit "yes"; three unclear attempts end politely; one appointment confirmation and one reminder are queued per appointment/time; reschedule and cancellation invalidate the old reminder.

### Phase 11: Quality and deployment
- Empty, loading and error states; mobile check of patient pages; keyboard check; security checklist (SOLUTION 9); full end-to-end test.
- Supabase production project; backend on Railway (root `backend`, `railway.json` starts Uvicorn on `$PORT`); frontend on Vercel (root `frontend`, `vercel.json` rewrites client routes to `index.html`); set exact CORS origins, webhooks, and external cron for jobs; disable mock providers and test numbers.
- Free hosting tiers may sleep, which delays voice webhooks. Use an always-on plan for real calls.

## 6. Design review prompt (use after each UI phase)
```
Open the screens from this phase at 1440px and 390px wide. Compare them with
docs/SOLUTION.md section 10. List and fix: gradients, glows, oversized radius,
decorative cards, unnecessary animation, uneven spacing, inconsistent buttons,
missing empty/error states, and placeholder or unrealistic data.
```

## 7. Final acceptance test
1. Register Rahul, verify OTP, note the Patient ID.
2. Book an appointment.
3. Receptionist checks him in: Visit ID and token appear.
4. Doctor records notes, prescribes, orders CBC, sets follow-up.
5. Lab verifies by OTP, completes CBC, uploads the report.
6. Rahul opens the report and gets the explanation; doctor reviews it.
7. Pharmacist verifies by OTP and dispenses; stock drops.
8. Receptionist issues one bill; total is correct.
9. Rahul pays; receipt PDF appears.
10. Follow-up reminder job is created for one day before.

## 8. If Antigravity goes off track
| Problem | Say this |
|---|---|
| Builds too much at once | "Stop. Only Phase N. Revert unrelated changes." |
| Adds features or panels | "That is not in docs/PRD.md. Remove it." |
| UI looks generic | Run the section 6 prompt and name the screen |
| Claims success without testing | "Run it and show the test output." |
| Keeps failing on one bug | "Explain the root cause with evidence before changing code." |
| Forgets rules | "Re-read AGENTS.md and confirm the non-negotiables." |

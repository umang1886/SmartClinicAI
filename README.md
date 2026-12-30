# SmartClinic AI

SmartClinic AI is a clinic management platform planned around five role-specific panels: Patient Portal, Receptionist/Admin, Doctor, Laboratory, and Pharmacy. The requirements, technical design, and phased delivery plan are in [`docs/prd.md`](docs/prd.md), [`docs/SOLUTION.md`](docs/SOLUTION.md), and [`docs/implementation_guide.md`](docs/implementation_guide.md).

## Current delivery: Phases 0–5

Phase 0 provides a responsive receptionist dashboard and UI component preview with sample data, a React/Vite/TypeScript frontend, Tailwind CSS, shared UI primitives, and a FastAPI health endpoint. Its dashboard data is illustrative and stays in the browser.

Phase 1 adds the initial Supabase Postgres schema and RLS migration, plus an idempotent development seed script. Phase 2 adds Supabase phone OTP patient registration, patient and staff login, password recovery, server-verified profile roles, protected routes, and layouts for the five panels. At the end of Phase 2, the workflow panels were placeholders. Seeded patient information is synthetic test data.

Phase 3 adds patient profile viewing/editing, doctor and available-slot discovery, patient appointment booking/history, receptionist patient search and walk-in registration, and receptionist appointment creation, rescheduling, and cancellation. The API validates doctor schedules and uses the database's unique active-slot constraint to prevent double booking.

Phase 4 adds receptionist check-in for today's confirmed appointments and registered walk-ins, yearly Visit IDs, daily queue tokens, the live queue, a reception dashboard, and clinic settings for doctor fees, schedules, and lab-test prices. Check-in and appointment status updates are committed together, and patients with an existing open visit cannot be checked in twice.

Phase 5 adds a doctor-specific queue, patient history and safety information, consultation notes and diagnosis, prescriptions, lab orders, follow-up dates, consultation charges, and visit-status recomputation. Doctors can only access records for visits or appointments assigned to their own doctor profile. Consultation charges and appointment completion are saved with the visit workflow; clinical changes are blocked after invoicing. The receptionist and doctor workflows use the existing schema. Laboratory, pharmacy, billing, and clinical report delivery remain later-phase work.

## Requirements

- Node.js 20.19+ and npm
- Python 3.10+
- Docker Desktop and the [Supabase CLI](https://supabase.com/docs/guides/local-development/cli/getting-started) for local database migrations

## Run the frontend

Copy `frontend/.env.example` to `frontend/.env.local` and set `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY`, and (if the API is not at the default URL) `VITE_API_URL`. The frontend uses only the Supabase publishable/anon key; never put the service-role key in frontend variables.

```powershell
cd frontend
npm install
npm run dev
```

Use `/register` for patient registration, `/login` for patient sign-in, and `/staff/login` for staff sign-in. Patients can manage bookings at `/patient/appointments`; receptionists can view the dashboard at `/reception`, manage appointments and patient records at `/reception/appointments` and `/reception/patients`, monitor `/reception/queue`, and update clinic settings at `/reception/settings`. Doctors can review their assigned visits at `/doctor`, search records at `/doctor/patients`, and open an individual record from the queue. `/preview` opens the sample receptionist dashboard; it is illustrative and does not use account data.

## Run the API

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn app.main:app --reload --port 8000
```

Check `http://localhost:8000/health` for the API health response.

The backend reads `DATABASE_URL`, `SUPABASE_URL`, and `SUPABASE_ANON_KEY` from `backend/.env`. The database URL is used only by the API; do not expose it to Vite. Supabase phone OTP must be enabled and configured in the Supabase project for registration and password recovery.

## Deploy to Railway and Vercel

Deploy the API and frontend as separate services from the same Git repository:

1. Apply reviewed database migrations to the production Supabase project. From the project root, link the Supabase CLI to that project, check `supabase migration list --linked`, then run `supabase db push`. Do not use `supabase db reset` against a hosted project.
2. In Railway, create a service from this repository and set its **Root Directory** to `/backend`. `backend/railway.json` installs `backend/requirements.txt`, starts Uvicorn using Railway's `$PORT`, and checks `/health`. Generate a Railway public domain.
3. Add Railway variables: `APP_ENV=production`, `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, and `FRONTEND_URL` set to the eventual Vercel production origin (for example, `https://your-app.vercel.app`). Keep database and service-role credentials only in Railway.
   Laboratory/pharmacy verification codes default to `VERIFICATION_OTP_CHANNEL=patient_portal`: they appear in the signed-in patient's portal and are not sent to a phone. Patients need an account linked to their patient record. To use WhatsApp instead, set `VERIFICATION_OTP_CHANNEL=whatsapp`, `WHATSAPP_PROVIDER=twilio`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_WHATSAPP_NUMBER`, and an approved `TWILIO_WHATSAPP_VERIFICATION_TEMPLATE_SID`. To use Twilio SMS, set `VERIFICATION_OTP_CHANNEL=sms`, `SMS_PROVIDER=twilio`, and an SMS-capable `TWILIO_SMS_NUMBER` in E.164 format. Twilio SMS delivery to India may require DLT registration; trial accounts may restrict recipients to verified numbers. Supabase signup and password-reset OTPs remain configured separately in Supabase Authentication.
   For local development only, `APP_ENV=development` and `VERIFICATION_OTP_CHANNEL=terminal` print visit OTPs in the backend terminal. Never use terminal OTP mode or `APP_ENV=development` in Railway production.
4. In Vercel, import the same repository and set **Root Directory** to `frontend`. Use `npm run build` and `dist` if Vercel does not detect Vite automatically. `frontend/vercel.json` provides client-side route fallback for React Router.
5. Add Vercel environment variables for Production (and Preview if used): `VITE_API_URL=https://YOUR-RAILWAY-DOMAIN/api/v1`, `VITE_SUPABASE_URL`, and `VITE_SUPABASE_ANON_KEY`. These `VITE_` variables are included in browser code; never put service-role keys or database credentials here.
6. After Vercel gives the site a stable production URL, update Railway's `FRONTEND_URL` to that exact origin. Optionally add exact additional origins to `FRONTEND_URLS`, comma-separated, to allow Vercel preview/custom domains. Redeploy the API after changing variables.
7. In Supabase Authentication settings, set the site URL and allowed redirect URLs to the deployed Vercel origin. Enable Phone and configure its Twilio SMS provider and template there; Railway's Twilio variables do not configure Supabase Auth. Remove real patient numbers from “Test Phone Numbers and OTPs,” since those use fixed codes instead of sending SMS. Verify signup, resend, and OTP confirmation before inviting real patients.
8. Verify `https://YOUR-RAILWAY-DOMAIN/health`, load the Vercel site, and test sign-in plus an authenticated API flow. Apply the appointment-capacity migration with the rest of the pending migrations before using that feature.

Voice booking is not enabled just by deploying. To enable it later, set Railway's `VOICE_PROVIDER=twilio`, Twilio voice credentials/number, and `PUBLIC_API_URL` to the Railway HTTPS origin so Twilio can reach the signed webhook endpoints. Choose `VOICE_PARSER_PROVIDER=mistral` with `MISTRAL_API_KEY` and `MISTRAL_MODEL`, or `VOICE_PARSER_PROVIDER=groq` with `GROQ_API_KEY` and `GROQ_MODEL`. Do not copy `.env` files into either hosting provider or commit them. The development seed script refuses production mode; provision production staff accounts using a reviewed, secure process rather than weakening that guard.

## Apply the database migration locally

From the project root:

```powershell
supabase start
supabase db reset
```

`db reset` applies migrations to the local Supabase database. It resets that local database; do not use it to reset a hosted project.

## Seed local development data

Copy `backend/.env.example` to `backend/.env`, then set the local `DATABASE_URL`, `SUPABASE_URL`, and `SUPABASE_SERVICE_ROLE_KEY` from `supabase status`. Add distinct seed email/password pairs for all five staff accounts. The script requires `APP_ENV=development` or `APP_ENV=test` and refuses remote database URLs unless `SEED_ALLOW_REMOTE_DATABASE=true` is explicitly set. Only enable that option for a confirmed non-production development project.

```powershell
cd backend
python ..\scripts\seed.py
```

The script creates 1 receptionist, 2 doctors with schedules, 1 lab staff member, 1 pharmacist, 10 synthetic patients, lab tests, medicine batches, suppliers, purchases, and opening stock movements. Re-running it does not duplicate records or reset existing batch quantities. Staff passwords are read only from environment variables and are never included in user metadata or database seed data.

For a hosted Supabase project, link the project and apply migrations with `supabase db push` only after reviewing the target project. Keep the service-role key and seed credentials private; never put them in the frontend or commit `.env` files.

## Tests

```powershell
$env:PYTHONPATH = "backend;."
python -m unittest discover -s backend/tests -v
```

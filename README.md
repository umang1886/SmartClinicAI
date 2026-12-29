# SmartClinic AI

SmartClinic AI is a clinic management platform planned around five role-specific panels: Patient Portal, Receptionist/Admin, Doctor, Laboratory, and Pharmacy. The requirements, technical design, and phased delivery plan are in [`docs/prd.md`](docs/prd.md), [`docs/SOLUTION.md`](docs/SOLUTION.md), and [`docs/implementation_guide.md`](docs/implementation_guide.md).

## Current delivery: Phases 0–5

Phase 0 provides a responsive receptionist dashboard and UI component preview with sample data, a React/Vite/TypeScript frontend, Tailwind CSS, shared UI primitives, and a FastAPI health endpoint. Its dashboard data is illustrative and stays in the browser.

Phase 1 adds the initial Supabase Postgres schema and RLS migration, plus an idempotent development seed script. Authentication uses Twilio Verify and backend JWTs; Supabase Auth is not used for application login. Patient registration verifies a phone and then uses password login; staff accounts use provisioned phone OTP. Seeded patient information is synthetic test data.

Phase 3 adds patient profile viewing/editing, doctor and available-slot discovery, patient appointment booking/history, receptionist patient search and walk-in registration, and receptionist appointment creation, rescheduling, and cancellation. The API validates doctor schedules and uses the database's unique active-slot constraint to prevent double booking.

Phase 4 adds receptionist check-in for today's confirmed appointments and registered walk-ins, yearly Visit IDs, daily queue tokens, the live queue, a reception dashboard, and clinic settings for doctor fees, schedules, and lab-test prices. Check-in and appointment status updates are committed together, and patients with an existing open visit cannot be checked in twice.

Phase 5 adds a doctor-specific queue, patient history and safety information, consultation notes and diagnosis, prescriptions, lab orders, follow-up dates, consultation charges, and visit-status recomputation. Doctors can only access records for visits or appointments assigned to their own doctor profile. Consultation charges and appointment completion are saved with the visit workflow; clinical changes are blocked after invoicing. The receptionist and doctor workflows use the existing schema. Laboratory, pharmacy, billing, and clinical report delivery remain later-phase work.

## Requirements

- Node.js 20.19+ and npm
- Python 3.10+
- Docker Desktop and the [Supabase CLI](https://supabase.com/docs/guides/local-development/cli/getting-started) for local database migrations

## Run the frontend

Copy `frontend/.env.example` to `frontend/.env.local` and set `VITE_API_URL` to the backend API URL. Supabase is used for Postgres and private storage, not authentication. Never put database or service-role credentials in frontend variables.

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

The backend reads `DATABASE_URL`, `SUPABASE_URL`, and `SUPABASE_SERVICE_ROLE_KEY` from `backend/.env`; Supabase is used for Postgres and private storage. Set `JWT_SIGNING_SECRET` and Twilio Verify settings for API authentication. For local auth tests, provide `TWILIO_ACCOUNT_SID`, `TWILIO_API_KEY_SID`, `TWILIO_API_KEY_SECRET`, and `TWILIO_VERIFY_SERVICE_SID`; real OTP delivery requires a configured Twilio Verify service. Do not expose backend variables to Vite.

## Deploy to Railway and Vercel

Deploy the API and frontend as separate services from the same Git repository:

1. Apply reviewed database migrations to the production Supabase project. From the project root, link the Supabase CLI to that project, check `supabase migration list --linked`, then run `supabase db push`. Do not use `supabase db reset` against a hosted project.
2. In Railway, create a service from this repository and set its **Root Directory** to `/backend`. `backend/railway.json` installs `backend/requirements.txt`, starts Uvicorn using Railway's `$PORT`, and checks `/health`. Generate a Railway public domain.
3. Add Railway variables: `APP_ENV=production`, `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `JWT_SIGNING_SECRET`, and `FRONTEND_URL` set to the eventual Vercel production origin (for example, `https://your-app.vercel.app`). Keep database and signing secrets only in Railway.
   For authentication OTP, add `TWILIO_ACCOUNT_SID`, `TWILIO_API_KEY_SID`, `TWILIO_API_KEY_SECRET`, and `TWILIO_VERIFY_SERVICE_SID`. These credentials are for backend Verify calls, not frontend settings. `SMS_PROVIDER=twilio`, `TWILIO_AUTH_TOKEN`, and `TWILIO_SMS_NUMBER` remain the separate sender for laboratory/pharmacy visit OTPs.
4. In Vercel, import the same repository and set **Root Directory** to `frontend`. Use `npm run build` and `dist` if Vercel does not detect Vite automatically. `frontend/vercel.json` provides client-side route fallback for React Router.
5. Add the Vercel environment variable `VITE_API_URL=https://YOUR-RAILWAY-DOMAIN/api/v1` for Production (and Preview if used). Never put service-role keys, JWT signing secrets, or Twilio credentials in Vercel frontend variables.
6. After Vercel gives the site a stable production URL, update Railway's `FRONTEND_URL` to that exact origin. Optionally add exact additional origins to `FRONTEND_URLS`, comma-separated, to allow Vercel preview/custom domains. Redeploy the API after changing variables.
7. Twilio Verify and backend JWT authentication are configured in Railway; Supabase Auth settings are no longer part of the application login flow. Set staff profile phone numbers in the database before enabling staff OTP sign-in.
8. Verify `https://YOUR-RAILWAY-DOMAIN/health`, load the Vercel site, and test sign-in plus an authenticated API flow. Apply the appointment-capacity migration with the rest of the pending migrations before using that feature.

Voice booking is not enabled just by deploying. To enable it later, set Railway's `VOICE_PROVIDER=twilio`, Twilio voice credentials/number, `MISTRAL_API_KEY`, `MISTRAL_MODEL`, and `PUBLIC_API_URL` to the Railway HTTPS origin so Twilio can reach the signed webhook endpoints. Do not copy `.env` files into either hosting provider or commit them. The development seed script refuses production mode; provision production staff accounts using a reviewed, secure process rather than weakening that guard.

## Apply the database migration locally

From the project root:

```powershell
supabase start
supabase db reset
```

`db reset` applies migrations to the local Supabase database. It resets that local database; do not use it to reset a hosted project.

## Seed local development data

Copy `backend/.env.example` to `backend/.env`, then set the local `DATABASE_URL`, `SUPABASE_URL`, and `SUPABASE_SERVICE_ROLE_KEY` from `supabase status`. Add a distinct E.164 `SEED_*_PHONE` for each of the five seeded staff accounts; emails are optional contact values. The script requires `APP_ENV=development` or `APP_ENV=test` and refuses remote database URLs unless `SEED_ALLOW_REMOTE_DATABASE=true` is explicitly set. Only enable that option for a confirmed non-production development project.

```powershell
cd backend
python ..\scripts\seed.py
```

The script creates 1 receptionist, 2 doctors with schedules, 1 lab staff member, 1 pharmacist, 10 synthetic patients, lab tests, medicine batches, suppliers, purchases, and opening stock movements. Re-running it does not duplicate records or reset existing batch quantities. Seeded staff sign in with Twilio Verify OTP; seed phone numbers must be real and accessible to test staff.

For a hosted Supabase project, link the project and apply migrations with `supabase db push` only after reviewing the target project. Keep the service-role key and seed credentials private; never put them in the frontend or commit `.env` files.

## Tests

```powershell
$env:PYTHONPATH = "backend;."
python -m unittest discover -s backend/tests -v
```

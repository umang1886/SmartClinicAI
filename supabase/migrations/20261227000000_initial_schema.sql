-- SmartClinic's first schema. Run against a Supabase Postgres project.
create extension if not exists pgcrypto;

create table public.profiles (
    id uuid primary key references auth.users (id) on delete cascade,
    role text not null check (role in ('patient', 'receptionist', 'doctor', 'lab_staff', 'pharmacist')),
    full_name text not null,
    phone text,
    email text,
    is_active boolean not null default true,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.patients (
    id uuid primary key default gen_random_uuid(),
    patient_code text not null unique check (patient_code ~ '^SC-[0-9]{4}-[0-9]{5}$'),
    user_id uuid unique references public.profiles (id) on delete set null,
    full_name text not null,
    phone text not null unique,
    email text,
    dob date,
    gender text check (gender in ('female', 'male', 'non_binary', 'prefer_not_to_say', 'unspecified')),
    allergies text not null default '',
    conditions text not null default '',
    consent_ai boolean not null default false,
    consent_calls boolean not null default false,
    consent_whatsapp boolean not null default false,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.doctors (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null unique references public.profiles (id) on delete restrict,
    speciality text not null,
    consultation_fee_paise integer not null check (consultation_fee_paise >= 0),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.doctor_schedules (
    id uuid primary key default gen_random_uuid(),
    doctor_id uuid not null references public.doctors (id) on delete cascade,
    -- Weekdays use Python's convention: Monday=0 and Sunday=6.
    weekday smallint not null check (weekday between 0 and 6),
    start_time time not null,
    end_time time not null,
    slot_minutes smallint not null check (slot_minutes between 5 and 240),
    check (end_time > start_time),
    unique (doctor_id, weekday, start_time, end_time),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.doctor_leaves (
    id uuid primary key default gen_random_uuid(),
    doctor_id uuid not null references public.doctors (id) on delete cascade,
    date date not null,
    reason text,
    unique (doctor_id, date),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.appointments (
    id uuid primary key default gen_random_uuid(),
    patient_id uuid not null references public.patients (id) on delete restrict,
    doctor_id uuid not null references public.doctors (id) on delete restrict,
    starts_at timestamptz not null,
    reason text not null default '',
    source text not null default 'form' check (source in ('form', 'ai_call', 'reception')),
    status text not null default 'confirmed'
        check (status in ('confirmed', 'checked_in', 'completed', 'cancelled', 'no_show')),
    cancellation_reason text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (id, patient_id, doctor_id)
);
create unique index appointments_doctor_slot_active_uq
    on public.appointments (doctor_id, starts_at)
    where status <> 'cancelled';
create index appointments_patient_starts_at_idx
    on public.appointments (patient_id, starts_at desc);
create index appointments_starts_at_status_idx
    on public.appointments (starts_at, status);

create table public.visits (
    id uuid primary key default gen_random_uuid(),
    visit_code text not null unique check (visit_code ~ '^VIS-[0-9]{4}-[0-9]{5}$'),
    patient_id uuid not null references public.patients (id) on delete restrict,
    doctor_id uuid not null references public.doctors (id) on delete restrict,
    appointment_id uuid unique,
    token_no integer not null check (token_no > 0),
    visit_date date not null default current_date,
    status text not null default 'waiting'
        check (status in (
            'waiting', 'with_doctor', 'lab_pending', 'pharmacy_pending',
            'ready_for_billing', 'paid', 'cancelled'
        )),
    follow_up_date date,
    cancellation_reason text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (visit_date, token_no),
    unique (id, patient_id),
    foreign key (appointment_id, patient_id, doctor_id)
        references public.appointments (id, patient_id, doctor_id) on delete restrict
);
create unique index visits_patient_open_uq
    on public.visits (patient_id)
    where status not in ('paid', 'cancelled');

create table public.consultations (
    id uuid primary key default gen_random_uuid(),
    visit_id uuid not null unique references public.visits (id) on delete restrict,
    symptoms text not null default '',
    observations text not null default '',
    assessment text not null default '',
    diagnosis text not null default '',
    notes text not null default '',
    completed_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.medicines (
    id uuid primary key default gen_random_uuid(),
    name text not null unique,
    manufacturer text not null default '',
    unit text not null default 'unit',
    min_stock integer not null default 0 check (min_stock >= 0),
    is_active boolean not null default true,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.prescriptions (
    id uuid primary key default gen_random_uuid(),
    visit_id uuid not null unique references public.visits (id) on delete restrict,
    doctor_id uuid not null references public.doctors (id) on delete restrict,
    approved_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.prescription_items (
    id uuid primary key default gen_random_uuid(),
    prescription_id uuid not null references public.prescriptions (id) on delete cascade,
    medicine_id uuid not null references public.medicines (id) on delete restrict,
    dosage text not null,
    frequency text not null,
    duration text not null,
    quantity integer not null check (quantity > 0),
    instructions text not null default '',
    status text not null default 'pending'
        check (status in ('pending', 'dispensed', 'unavailable', 'declined')),
    status_reason text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.lab_tests (
    id uuid primary key default gen_random_uuid(),
    name text not null,
    code text not null unique,
    price_paise integer not null check (price_paise >= 0),
    is_active boolean not null default true,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.lab_order_items (
    id uuid primary key default gen_random_uuid(),
    visit_id uuid not null references public.visits (id) on delete restrict,
    lab_test_id uuid not null references public.lab_tests (id) on delete restrict,
    price_paise integer not null check (price_paise >= 0),
    status text not null default 'ordered'
        check (status in ('ordered', 'sample_collected', 'in_progress', 'completed', 'declined')),
    status_reason text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (visit_id, lab_test_id)
);

create table public.lab_reports (
    id uuid primary key default gen_random_uuid(),
    visit_id uuid not null references public.visits (id) on delete restrict,
    patient_id uuid not null references public.patients (id) on delete restrict,
    file_path text not null,
    uploaded_by uuid not null references public.profiles (id) on delete restrict,
    uploaded_at timestamptz not null default now(),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    foreign key (visit_id, patient_id)
        references public.visits (id, patient_id) on delete restrict
);
create index lab_reports_patient_uploaded_at_idx
    on public.lab_reports (patient_id, uploaded_at desc);

create table public.lab_report_items (
    id uuid primary key default gen_random_uuid(),
    report_id uuid not null references public.lab_reports (id) on delete cascade,
    order_item_id uuid not null references public.lab_order_items (id) on delete restrict,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (report_id, order_item_id)
);

create table public.ai_explanations (
    id uuid primary key default gen_random_uuid(),
    report_id uuid not null unique references public.lab_reports (id) on delete cascade,
    extracted_json jsonb,
    summary text,
    model text,
    status text not null default 'pending' check (status in ('pending', 'completed', 'failed')),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.suppliers (
    id uuid primary key default gen_random_uuid(),
    name text not null unique,
    phone text,
    email text,
    address text not null default '',
    is_active boolean not null default true,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.medicine_batches (
    id uuid primary key default gen_random_uuid(),
    medicine_id uuid not null references public.medicines (id) on delete restrict,
    supplier_id uuid references public.suppliers (id) on delete restrict,
    batch_no text not null,
    expiry_date date not null,
    purchase_price_paise integer not null check (purchase_price_paise >= 0),
    selling_price_paise integer not null check (selling_price_paise >= 0),
    qty_available integer not null default 0 check (qty_available >= 0),
    received_at timestamptz not null default now(),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (medicine_id, batch_no)
);
create index medicine_batches_fefo_idx
    on public.medicine_batches (medicine_id, expiry_date, received_at)
    where qty_available > 0;

create table public.purchases (
    id uuid primary key default gen_random_uuid(),
    supplier_id uuid not null references public.suppliers (id) on delete restrict,
    received_at timestamptz not null default now(),
    invoice_reference text not null unique,
    status text not null default 'received' check (status in ('draft', 'received', 'cancelled')),
    created_by uuid references public.profiles (id) on delete set null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.purchase_items (
    id uuid primary key default gen_random_uuid(),
    purchase_id uuid not null references public.purchases (id) on delete cascade,
    batch_id uuid not null references public.medicine_batches (id) on delete restrict,
    quantity integer not null check (quantity > 0),
    purchase_price_paise integer not null check (purchase_price_paise >= 0),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (purchase_id, batch_id)
);

create table public.stock_movements (
    id uuid primary key default gen_random_uuid(),
    batch_id uuid not null references public.medicine_batches (id) on delete restrict,
    type text not null check (type in ('purchase', 'dispense', 'return', 'damage', 'expired')),
    quantity integer not null check (quantity > 0),
    reference_id uuid not null,
    user_id uuid references public.profiles (id) on delete set null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (batch_id, type, reference_id)
);

create table public.dispenses (
    id uuid primary key default gen_random_uuid(),
    prescription_item_id uuid not null references public.prescription_items (id) on delete restrict,
    batch_id uuid not null references public.medicine_batches (id) on delete restrict,
    visit_id uuid not null references public.visits (id) on delete restrict,
    qty integer not null check (qty > 0),
    unit_price_paise integer not null check (unit_price_paise >= 0),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.charges (
    id uuid primary key default gen_random_uuid(),
    visit_id uuid not null references public.visits (id) on delete restrict,
    type text not null check (type in ('consultation', 'lab', 'medicine')),
    source_id uuid not null,
    description text not null,
    qty integer not null check (qty > 0),
    unit_price_paise integer not null check (unit_price_paise >= 0),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (type, source_id)
);

create table public.invoices (
    id uuid primary key default gen_random_uuid(),
    invoice_no text not null unique,
    visit_id uuid not null unique references public.visits (id) on delete restrict,
    total_paise integer not null check (total_paise >= 0),
    status text not null default 'unpaid' check (status in ('unpaid', 'paid', 'void')),
    receipt_path text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.payments (
    id uuid primary key default gen_random_uuid(),
    invoice_id uuid not null references public.invoices (id) on delete restrict,
    method text not null check (method in ('cash', 'upi', 'online')),
    amount_paise integer not null check (amount_paise > 0),
    reference text,
    razorpay_order_id text,
    razorpay_payment_id text unique,
    status text not null default 'pending' check (status in ('pending', 'verified', 'failed')),
    recorded_by uuid references public.profiles (id) on delete set null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.otp_challenges (
    id uuid primary key default gen_random_uuid(),
    patient_id uuid not null references public.patients (id) on delete cascade,
    requested_by uuid not null references public.profiles (id) on delete cascade,
    purpose text not null check (purpose in ('lab', 'pharmacy')),
    code_hash text not null,
    expires_at timestamptz not null,
    attempts smallint not null default 0 check (attempts between 0 and 5),
    last_sent_at timestamptz not null default now(),
    consumed_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);
create index otp_challenges_active_idx
    on public.otp_challenges (patient_id, requested_by, purpose, expires_at desc)
    where consumed_at is null;

create table public.verification_grants (
    id uuid primary key default gen_random_uuid(),
    staff_user_id uuid not null references public.profiles (id) on delete cascade,
    patient_id uuid not null references public.patients (id) on delete cascade,
    visit_id uuid not null references public.visits (id) on delete cascade,
    purpose text not null check (purpose in ('lab', 'pharmacy')),
    granted_at timestamptz not null default now(),
    expires_at timestamptz not null,
    override_reason text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    check (expires_at > granted_at),
    check (override_reason is null or length(trim(override_reason)) > 0),
    foreign key (visit_id, patient_id)
        references public.visits (id, patient_id) on delete cascade
);
create index verification_grants_active_idx
    on public.verification_grants (staff_user_id, visit_id, purpose, expires_at desc);

create table public.call_logs (
    id uuid primary key default gen_random_uuid(),
    patient_id uuid references public.patients (id) on delete set null,
    appointment_id uuid references public.appointments (id) on delete set null,
    provider_call_id text unique,
    direction text not null check (direction in ('outbound', 'inbound')),
    status text not null default 'requested',
    started_at timestamptz,
    ended_at timestamptz,
    outcome text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    check (ended_at is null or started_at is null or ended_at >= started_at)
);

create table public.notifications (
    id uuid primary key default gen_random_uuid(),
    patient_id uuid references public.patients (id) on delete set null,
    channel text not null check (channel in ('sms', 'whatsapp', 'voice', 'email')),
    template text not null,
    status text not null default 'queued' check (status in ('queued', 'sent', 'delivered', 'failed')),
    provider_message_id text,
    payload jsonb not null default '{}'::jsonb,
    sent_at timestamptz,
    delivered_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.jobs (
    id uuid primary key default gen_random_uuid(),
    idempotency_key text not null unique,
    type text not null,
    payload jsonb not null default '{}'::jsonb,
    run_at timestamptz not null,
    status text not null default 'pending' check (status in ('pending', 'running', 'completed', 'failed', 'cancelled')),
    attempts smallint not null default 0 check (attempts >= 0),
    last_error text,
    completed_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);
create index jobs_ready_idx on public.jobs (run_at) where status = 'pending';

create table public.audit_logs (
    id uuid primary key default gen_random_uuid(),
    user_id uuid references public.profiles (id) on delete set null,
    action text not null,
    entity text not null,
    entity_id uuid,
    at timestamptz not null default now(),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);
create index audit_logs_entity_at_idx on public.audit_logs (entity, entity_id, at desc);

create table public.counters (
    id uuid primary key default gen_random_uuid(),
    key text not null,
    year smallint not null check (year between 2000 and 9999),
    value bigint not null default 0 check (value >= 0),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (key, year)
);

create or replace function public.set_updated_at()
returns trigger
language plpgsql
as $$
begin
    new.updated_at = now();
    return new;
end;
$$;

grant usage on schema public to service_role;

do $$
declare
    table_name text;
begin
    for table_name in
        select tablename
        from pg_tables
        where schemaname = 'public'
    loop
        execute format(
            'create trigger set_updated_at before update on public.%I for each row execute function public.set_updated_at()',
            table_name
        );
        execute format('alter table public.%I enable row level security', table_name);
        execute format('revoke all on table public.%I from public, anon, authenticated', table_name);
        execute format('grant all on table public.%I to service_role', table_name);
    end loop;
end;
$$;

revoke all on all sequences in schema public from anon, authenticated;
grant all on all sequences in schema public to service_role;


do $$
declare
    profile_auth_fk text;
begin
    select constraint_row.conname
    into profile_auth_fk
    from pg_constraint as constraint_row
    where constraint_row.conrelid = 'public.profiles'::regclass
      and constraint_row.contype = 'f'
      and constraint_row.confrelid = 'auth.users'::regclass
    limit 1;

    if profile_auth_fk is not null then
        execute format('alter table public.profiles drop constraint %I', profile_auth_fk);
    end if;
end;
$$;

alter table public.profiles
    alter column id set default gen_random_uuid();

create unique index if not exists profiles_staff_phone_unique
    on public.profiles (phone)
    where role <> 'patient' and phone is not null;

create table if not exists public.auth_credentials (
    profile_id uuid primary key references public.profiles (id) on delete cascade,
    password_hash text not null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists public.auth_refresh_tokens (
    id uuid primary key default gen_random_uuid(),
    profile_id uuid not null references public.profiles (id) on delete cascade,
    token_hash text not null unique,
    expires_at timestamptz not null,
    revoked_at timestamptz,
    created_at timestamptz not null default now(),
    last_used_at timestamptz
);
create index if not exists auth_refresh_tokens_profile_idx
    on public.auth_refresh_tokens (profile_id)
    where revoked_at is null;

create table if not exists public.auth_otp_rate_limits (
    phone text not null,
    purpose text not null check (purpose in ('patient_registration', 'staff_login', 'password_reset')),
    last_sent_at timestamptz not null,
    verification_sid text not null,
    attempts integer not null default 0 check (attempts >= 0),
    approved_at timestamptz,
    approved_code_hash text,
    verified_at timestamptz,
    primary key (phone)
);

alter table public.auth_credentials enable row level security;
alter table public.auth_refresh_tokens enable row level security;
alter table public.auth_otp_rate_limits enable row level security;

revoke all on table public.auth_credentials, public.auth_refresh_tokens, public.auth_otp_rate_limits
    from public, anon, authenticated;
grant all on table public.auth_credentials, public.auth_refresh_tokens, public.auth_otp_rate_limits
    to service_role;

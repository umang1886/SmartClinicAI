alter table public.call_logs
    add column if not exists session_data jsonb not null default '{}'::jsonb;

alter table public.notifications
    add column if not exists idempotency_key text;

create unique index if not exists notifications_idempotency_key_uq
    on public.notifications (idempotency_key)
    where idempotency_key is not null;

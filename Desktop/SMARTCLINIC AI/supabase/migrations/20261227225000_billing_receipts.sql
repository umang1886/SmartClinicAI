begin;

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('clinic-receipts', 'clinic-receipts', false, 5242880, array['application/pdf'])
on conflict (id) do update
set public = false,
    file_size_limit = excluded.file_size_limit,
    allowed_mime_types = excluded.allowed_mime_types;

create unique index if not exists payments_razorpay_order_id_uq
    on public.payments (razorpay_order_id)
    where razorpay_order_id is not null;

create unique index if not exists payments_one_pending_online_per_invoice_idx
    on public.payments (invoice_id)
    where method = 'online' and status = 'pending';

create index if not exists payments_invoice_created_at_idx
    on public.payments (invoice_id, created_at desc);

commit;

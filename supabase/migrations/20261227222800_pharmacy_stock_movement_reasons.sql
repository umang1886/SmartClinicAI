alter table public.stock_movements
    add column if not exists reason text;

create index if not exists prescription_items_pending_status_idx
    on public.prescription_items (prescription_id, id)
    where status = 'pending';

create index if not exists pharmacy_expiry_alerts_idx
    on public.medicine_batches (expiry_date)
    where qty_available > 0;

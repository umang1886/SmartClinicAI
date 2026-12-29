alter table public.doctor_schedules
    add column max_patients_per_slot integer not null default 1
    check (max_patients_per_slot > 0);

drop index public.appointments_doctor_slot_active_uq;

create index appointments_doctor_slot_active_idx
    on public.appointments (doctor_id, starts_at)
    where status <> 'cancelled';

create function public.enforce_appointment_slot_capacity()
returns trigger
language plpgsql
as $$
declare
    slot_capacity integer;
    active_bookings integer;
    slot_local timestamp;
begin
    if tg_op = 'UPDATE' and old.doctor_id <> new.doctor_id then
        perform 1
        from public.doctors
        where id = old.doctor_id
        for update;
    end if;

    perform 1
    from public.doctors
    where id = new.doctor_id
    for update;

    if new.status = 'cancelled' then
        return new;
    end if;

    slot_local := new.starts_at at time zone 'Asia/Kolkata';
    select min(schedule.max_patients_per_slot)
    into slot_capacity
    from public.doctor_schedules as schedule
    where schedule.doctor_id = new.doctor_id
      and schedule.weekday = extract(isodow from slot_local)::integer - 1
      and slot_local::time >= schedule.start_time
      and slot_local::time < schedule.end_time
      and mod(
          extract(epoch from (slot_local::time - schedule.start_time))::integer,
          schedule.slot_minutes * 60
      ) = 0;

    if slot_capacity is null then
        raise exception 'Appointment time is not in the doctor schedule'
            using errcode = '23514',
                  constraint = 'appointments_doctor_slot_capacity';
    end if;

    select count(*)
    into active_bookings
    from public.appointments as appointment
    where appointment.doctor_id = new.doctor_id
      and appointment.starts_at = new.starts_at
      and appointment.status <> 'cancelled'
      and appointment.id <> new.id;

    if active_bookings >= slot_capacity then
        raise exception 'This slot is full'
            using errcode = '23514',
                  constraint = 'appointments_doctor_slot_capacity';
    end if;

    return new;
end;
$$;

create trigger appointments_enforce_slot_capacity
before insert or update of doctor_id, starts_at, status
on public.appointments
for each row
execute function public.enforce_appointment_slot_capacity();

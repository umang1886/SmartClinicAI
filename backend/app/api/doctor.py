from datetime import datetime, time, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import APIError
from app.core.security import AuthProfile, require_role
from app.schemas.doctor import (
    ConsultationUpdate,
    DoctorCatalog,
    DoctorCatalogLabTest,
    DoctorCatalogMedicine,
    DoctorHistoryVisit,
    DoctorPatientRecord,
    DoctorPatientSummary,
    DoctorQueueAppointment,
    DoctorQueueResponse,
    DoctorQueueVisit,
    DoctorReportSummary,
    DoctorVisitWorkspace,
    LabOrdersCreate,
    PrescriptionUpdate,
    VisitComplete,
)
from app.services.appointments import INDIA_TIME
from app.services.notifications import cancel_appointment_notifications, schedule_follow_up_reminder
from app.services.visits import recompute_visit_status

router = APIRouter(prefix="/doctor", tags=["doctor"])
doctor_role = require_role("doctor")
doctor_profile = Annotated[AuthProfile, Depends(doctor_role)]
database_session = Annotated[Session, Depends(get_db)]


def _doctor_id(db: Session, profile: AuthProfile) -> UUID:
    doctor_id = db.execute(
        text("select id from public.doctors where user_id = :user_id"),
        {"user_id": profile.id},
    ).scalar_one_or_none()
    if doctor_id is None:
        raise APIError(403, "DOCTOR_PROFILE_NOT_FOUND", "Your account is not linked to an active doctor profile.")
    return doctor_id


def _queue_appointment_status(status: str, was_rescheduled: bool) -> str | None:
    if status == "cancelled":
        return "cancelled"
    if status == "confirmed":
        return "rescheduled" if was_rescheduled else "confirmed"
    if status in {"checked_in", "completed"}:
        return None
    raise ValueError(f"Unexpected appointment status in doctor queue: {status}")


def _queue_visit_status(status: str) -> str:
    if status == "waiting":
        return "waiting"
    if status == "with_doctor":
        return "in_progress"
    if status in {"lab_pending", "pharmacy_pending", "ready_for_billing", "paid"}:
        return "completed"
    raise ValueError(f"Unexpected visit status in doctor queue: {status}")


def _owned_visit(
    db: Session,
    doctor_id: UUID,
    visit_id: UUID,
    *,
    lock: bool = False,
) -> dict[str, Any]:
    lock_clause = "for update of visit" if lock else ""
    visit = db.execute(
        text(
            f"""
            select visit.id, visit.patient_id, visit.doctor_id, visit.appointment_id,
                   visit.visit_code, visit.token_no, visit.visit_date, visit.status,
                   visit.follow_up_date, patient.patient_code, patient.full_name as patient_name,
                   patient.allergies, patient.conditions
            from public.visits as visit
            join public.patients as patient on patient.id = visit.patient_id
            where visit.id = :visit_id and visit.doctor_id = :doctor_id
            {lock_clause}
            """
        ),
        {"visit_id": visit_id, "doctor_id": doctor_id},
    ).mappings().one_or_none()
    if visit is None:
        raise APIError(404, "VISIT_NOT_FOUND", "Visit not found for this doctor.")
    return dict(visit)


def _ensure_visit_editable(db: Session, visit: dict[str, Any]) -> None:
    if visit["status"] in {"paid", "cancelled"}:
        raise APIError(409, "VISIT_NOT_EDITABLE", "This visit can no longer be changed.")
    invoice = db.execute(
        text("select 1 from public.invoices where visit_id = :visit_id"),
        {"visit_id": visit["id"]},
    ).scalar_one_or_none()
    if invoice:
        raise APIError(409, "VISIT_ALREADY_INVOICED", "Clinical records cannot be changed after an invoice is created.")


def _visit_workspace(db: Session, visit_id: UUID) -> DoctorVisitWorkspace:
    visit = db.execute(
        text(
            """
            select visit.id, visit.visit_code, visit.status, visit.follow_up_date,
                   (
                       visit.status in ('paid', 'cancelled')
                       or exists (select 1 from public.invoices where visit_id = visit.id)
                   ) as is_locked
            from public.visits as visit
            where visit.id = :visit_id
            """
        ),
        {"visit_id": visit_id},
    ).mappings().one()
    consultation = db.execute(
        text(
            """
            select symptoms, observations, assessment, diagnosis, notes, completed_at
            from public.consultations where visit_id = :visit_id
            """
        ),
        {"visit_id": visit_id},
    ).mappings().one_or_none()
    prescription_items = db.execute(
        text(
            """
            select item.id, item.medicine_id, medicine.name as medicine_name,
                   item.dosage, item.frequency, item.duration, item.quantity,
                   item.instructions, item.status
            from public.prescriptions as prescription
            join public.prescription_items as item on item.prescription_id = prescription.id
            join public.medicines as medicine on medicine.id = item.medicine_id
            where prescription.visit_id = :visit_id
            order by item.created_at, medicine.name
            """
        ),
        {"visit_id": visit_id},
    ).mappings().all()
    lab_orders = db.execute(
        text(
            """
            select item.id, item.lab_test_id, test.name, test.code,
                   item.price_paise, item.status
            from public.lab_order_items as item
            join public.lab_tests as test on test.id = item.lab_test_id
            where item.visit_id = :visit_id
            order by item.created_at, test.name
            """
        ),
        {"visit_id": visit_id},
    ).mappings().all()
    return DoctorVisitWorkspace.model_validate(
        {
            **dict(visit),
            "consultation": dict(consultation) if consultation else None,
            "prescription_items": [dict(row) for row in prescription_items],
            "lab_orders": [dict(row) for row in lab_orders],
        }
    )


@router.get("/queue", response_model=DoctorQueueResponse)
def get_doctor_queue(
    profile: doctor_profile,
    db: database_session,
) -> DoctorQueueResponse:
    doctor_id = _doctor_id(db, profile)
    today = datetime.now(INDIA_TIME).date()
    day_start = datetime.combine(today, time.min, INDIA_TIME)
    day_end = day_start + timedelta(days=1)
    appointments = db.execute(
        text(
            """
            select appointment.id, patient.patient_code,
                   patient.full_name as patient_name, appointment.starts_at,
                   appointment.reason, appointment.status,
                   exists (
                       select 1
                       from public.audit_logs as audit
                       where audit.entity = 'appointment'
                         and audit.entity_id = appointment.id
                         and audit.action = 'appointment.rescheduled'
                   ) as was_rescheduled
            from public.appointments as appointment
            join public.patients as patient on patient.id = appointment.patient_id
            where appointment.doctor_id = :doctor_id
              and appointment.starts_at >= :day_start
              and appointment.starts_at < :day_end
              and appointment.status <> 'no_show'
            order by appointment.starts_at
            """
        ),
        {"doctor_id": doctor_id, "day_start": day_start, "day_end": day_end},
    ).mappings().all()
    appointment_rows = []
    for row in appointments:
        appointment = dict(row)
        was_rescheduled = appointment.pop("was_rescheduled")
        appointment["appointment_status"] = _queue_appointment_status(
            appointment["status"],
            was_rescheduled,
        )
        appointment["visit_status"] = (
            "awaiting_check_in"
            if appointment["status"] == "confirmed" and appointment["appointment_status"] != "cancelled"
            else None
        )
        appointment_rows.append(DoctorQueueAppointment.model_validate(appointment))
    visits = db.execute(
        text(
            """
            select visit.id, visit.visit_code, visit.token_no, patient.patient_code,
                   patient.full_name as patient_name, patient.allergies, patient.conditions,
                   appointment.starts_at as appointment_time, visit.status
            from public.visits as visit
            join public.patients as patient on patient.id = visit.patient_id
            left join public.appointments as appointment on appointment.id = visit.appointment_id
            where visit.doctor_id = :doctor_id
              and visit.visit_date = :today
              and visit.status not in ('paid', 'cancelled')
            order by case visit.status
                         when 'waiting' then 0
                         when 'with_doctor' then 1
                         when 'lab_pending' then 2
                         when 'pharmacy_pending' then 3
                         when 'ready_for_billing' then 4
                         when 'paid' then 5
                         else 6
                     end,
                     visit.token_no
            """
        ),
        {"doctor_id": doctor_id, "today": today},
    ).mappings().all()
    visit_rows = []
    for row in visits:
        visit = dict(row)
        visit["visit_status"] = _queue_visit_status(visit["status"])
        visit_rows.append(DoctorQueueVisit.model_validate(visit))
    completed_visits = db.execute(
        text(
            """
            select visit.id, visit.visit_code, visit.token_no, patient.patient_code,
                   patient.full_name as patient_name, patient.allergies, patient.conditions,
                   appointment.starts_at as appointment_time, visit.status
            from public.visits as visit
            join public.patients as patient on patient.id = visit.patient_id
            left join public.appointments as appointment on appointment.id = visit.appointment_id
            where visit.doctor_id = :doctor_id
              and visit.visit_date = :today
              and visit.status in ('lab_pending', 'pharmacy_pending', 'ready_for_billing', 'paid')
            order by visit.token_no
            """
        ),
        {"doctor_id": doctor_id, "today": today},
    ).mappings().all()
    completed_visit_rows = []
    for row in completed_visits:
        visit = dict(row)
        visit["visit_status"] = _queue_visit_status(visit["status"])
        completed_visit_rows.append(DoctorQueueVisit.model_validate(visit))
    return DoctorQueueResponse(
        date=today,
        appointments=appointment_rows,
        visits=visit_rows,
        completed_visits=completed_visit_rows,
    )


@router.get("/catalog", response_model=DoctorCatalog)
def get_doctor_catalog(
    profile: doctor_profile,
    db: database_session,
) -> DoctorCatalog:
    _doctor_id(db, profile)
    medicines = db.execute(
        text("select id, name, manufacturer, unit from public.medicines where is_active = true order by name")
    ).mappings().all()
    lab_tests = db.execute(
        text("select id, name, code, price_paise from public.lab_tests where is_active = true order by name")
    ).mappings().all()
    return DoctorCatalog(
        medicines=[DoctorCatalogMedicine.model_validate(dict(row)) for row in medicines],
        lab_tests=[DoctorCatalogLabTest.model_validate(dict(row)) for row in lab_tests],
    )


@router.get("/patients/{patient_code}", response_model=DoctorPatientRecord)
def get_doctor_patient_record(
    patient_code: str,
    profile: doctor_profile,
    db: database_session,
    visit_id: UUID | None = None,
) -> DoctorPatientRecord:
    doctor_id = _doctor_id(db, profile)
    patient = db.execute(
        text(
            """
            select id, patient_code, full_name, dob, gender, allergies, conditions
            from public.patients where patient_code = :patient_code
            """
        ),
        {"patient_code": patient_code},
    ).mappings().one_or_none()
    if patient is None:
        raise APIError(404, "PATIENT_NOT_FOUND", "Patient not found.")
    patient = dict(patient)
    if visit_id is not None:
        selected_visit = _owned_visit(db, doctor_id, visit_id)
        if selected_visit["patient_id"] != patient["id"]:
            raise APIError(404, "VISIT_NOT_FOUND", "Visit not found for this patient.")
    else:
        selected_visit = db.execute(
            text(
                """
                select id from public.visits
                where patient_id = :patient_id and doctor_id = :doctor_id
                order by visit_date desc, created_at desc
                limit 1
                """
            ),
            {"patient_id": patient["id"], "doctor_id": doctor_id},
        ).mappings().one_or_none()
        if selected_visit is None:
            appointment = db.execute(
                text(
                    """
                    select 1 from public.appointments
                    where patient_id = :patient_id and doctor_id = :doctor_id
                    limit 1
                    """
                ),
                {"patient_id": patient["id"], "doctor_id": doctor_id},
            ).scalar_one_or_none()
            if not appointment:
                raise APIError(404, "PATIENT_RECORD_NOT_FOUND", "No patient record is available to this doctor.")
        else:
            active_visit = db.execute(
                text(
                    """
                    select id from public.visits
                    where patient_id = :patient_id and doctor_id = :doctor_id
                      and status not in ('paid', 'cancelled')
                    order by created_at desc
                    limit 1
                    """
                ),
                {"patient_id": patient["id"], "doctor_id": doctor_id},
            ).mappings().one_or_none()
            selected_visit = active_visit or selected_visit
            visit_id = selected_visit["id"]

    history = db.execute(
        text(
            """
            select visit.id, visit.visit_code, visit.visit_date, visit.token_no,
                   visit.status, visit.follow_up_date,
                   coalesce(consultation.diagnosis, '') as diagnosis,
                   coalesce(
                       array_agg(distinct medicine.name || ' ' || item.dosage)
                           filter (where medicine.id is not null),
                       array[]::text[]
                   ) as prescriptions
            from public.visits as visit
            left join public.consultations as consultation on consultation.visit_id = visit.id
            left join public.prescriptions as prescription on prescription.visit_id = visit.id
            left join public.prescription_items as item on item.prescription_id = prescription.id
            left join public.medicines as medicine on medicine.id = item.medicine_id
            where visit.patient_id = :patient_id and visit.doctor_id = :doctor_id
            group by visit.id, consultation.diagnosis
            order by visit.visit_date desc, visit.created_at desc
            limit 50
            """
        ),
        {"patient_id": patient["id"], "doctor_id": doctor_id},
    ).mappings().all()
    reports = db.execute(
        text(
            """
            select report.id as report_id, visit.visit_code, report.uploaded_at,
                   coalesce(
                       array_agg(distinct test.name) filter (where test.name is not null),
                       array[]::text[]
                   ) as test_names
            from public.lab_reports as report
            join public.visits as visit on visit.id = report.visit_id
            left join public.lab_report_items as report_item on report_item.report_id = report.id
            left join public.lab_order_items as order_item on order_item.id = report_item.order_item_id
            left join public.lab_tests as test on test.id = order_item.lab_test_id
            where report.patient_id = :patient_id and visit.doctor_id = :doctor_id
            group by report.id, visit.visit_code, report.uploaded_at
            order by report.uploaded_at desc
            limit 50
            """
        ),
        {"patient_id": patient["id"], "doctor_id": doctor_id},
    ).mappings().all()
    return DoctorPatientRecord(
        patient=DoctorPatientSummary.model_validate(patient),
        history=[DoctorHistoryVisit.model_validate(dict(row)) for row in history],
        reports=[DoctorReportSummary.model_validate(dict(row)) for row in reports],
        visit=_visit_workspace(db, visit_id) if visit_id is not None else None,
    )


@router.post("/visits/{visit_id}/start", response_model=DoctorVisitWorkspace)
def start_doctor_visit(
    visit_id: UUID,
    profile: doctor_profile,
    db: database_session,
) -> DoctorVisitWorkspace:
    doctor_id = _doctor_id(db, profile)
    visit = _owned_visit(db, doctor_id, visit_id, lock=True)
    if visit["status"] == "waiting":
        db.execute(
            text("update public.visits set status = 'with_doctor' where id = :visit_id"),
            {"visit_id": visit_id},
        )
        db.execute(
            text(
                """
                insert into public.audit_logs (user_id, action, entity, entity_id)
                values (:user_id, 'visit.consultation_started', 'visit', :visit_id)
                """
            ),
            {"user_id": profile.id, "visit_id": visit_id},
        )
        db.commit()
    elif visit["status"] != "with_doctor":
        raise APIError(409, "VISIT_NOT_WAITING", "Only a waiting visit can be started.")
    return _visit_workspace(db, visit_id)


@router.put("/visits/{visit_id}/consultation", response_model=DoctorVisitWorkspace)
def save_consultation(
    visit_id: UUID,
    payload: ConsultationUpdate,
    profile: doctor_profile,
    db: database_session,
) -> DoctorVisitWorkspace:
    doctor_id = _doctor_id(db, profile)
    visit = _owned_visit(db, doctor_id, visit_id, lock=True)
    _ensure_visit_editable(db, visit)
    if visit["status"] == "waiting":
        raise APIError(409, "VISIT_NOT_STARTED", "Start the visit before recording consultation notes.")
    consultation = db.execute(
        text(
            """
            insert into public.consultations (
                visit_id, symptoms, observations, assessment, diagnosis, notes
            )
            values (
                :visit_id, :symptoms, :observations, :assessment, :diagnosis, :notes
            )
            on conflict (visit_id) do update
            set symptoms = excluded.symptoms,
                observations = excluded.observations,
                assessment = excluded.assessment,
                diagnosis = excluded.diagnosis,
                notes = excluded.notes
            returning id, completed_at
            """
        ),
        {
            "visit_id": visit_id,
            "symptoms": payload.symptoms,
            "observations": payload.observations,
            "assessment": payload.assessment,
            "diagnosis": payload.diagnosis,
            "notes": payload.notes,
        },
    ).mappings().one()
    if "follow_up_date" in payload.model_fields_set:
        db.execute(
            text("update public.visits set follow_up_date = :follow_up_date where id = :visit_id"),
            {"follow_up_date": payload.follow_up_date, "visit_id": visit_id},
        )
        schedule_follow_up_reminder(db, visit_id, payload.follow_up_date)
    if consultation["completed_at"] is not None:
        recompute_visit_status(db, visit_id)
    db.execute(
        text(
            """
            insert into public.audit_logs (user_id, action, entity, entity_id)
            values (:user_id, 'visit.consultation_saved', 'visit', :visit_id)
            """
        ),
        {"user_id": profile.id, "visit_id": visit_id},
    )
    db.commit()
    return _visit_workspace(db, visit_id)


@router.put("/visits/{visit_id}/prescription", response_model=DoctorVisitWorkspace)
def save_prescription(
    visit_id: UUID,
    payload: PrescriptionUpdate,
    profile: doctor_profile,
    db: database_session,
) -> DoctorVisitWorkspace:
    doctor_id = _doctor_id(db, profile)
    visit = _owned_visit(db, doctor_id, visit_id, lock=True)
    _ensure_visit_editable(db, visit)
    if visit["status"] in {"waiting", "with_doctor"}:
        consultation_exists = db.execute(
            text("select 1 from public.consultations where visit_id = :visit_id"),
            {"visit_id": visit_id},
        ).scalar_one_or_none()
        if not consultation_exists:
            raise APIError(409, "CONSULTATION_REQUIRED", "Save the consultation before prescribing medicines.")
    medicine_ids = [item.medicine_id for item in payload.items]
    if medicine_ids:
        active_medicine_count = db.execute(
            text(
                """
                select count(*) from public.medicines
                where id = any(:medicine_ids) and is_active = true
                """
            ),
            {"medicine_ids": medicine_ids},
        ).scalar_one()
        if active_medicine_count != len(medicine_ids):
            raise APIError(422, "MEDICINE_NOT_AVAILABLE", "Choose active medicines from the clinic catalog.")
    prescription_id = db.execute(
        text(
            """
            insert into public.prescriptions (visit_id, doctor_id, approved_at)
            values (:visit_id, :doctor_id, now())
            on conflict (visit_id) do update
            set doctor_id = excluded.doctor_id, approved_at = now()
            returning id
            """
        ),
        {"visit_id": visit_id, "doctor_id": doctor_id},
    ).scalar_one()
    db.execute(
        text(
            """
            delete from public.prescription_items
            where prescription_id = :prescription_id and status = 'pending'
            """
        ),
        {"prescription_id": prescription_id},
    )
    for item in payload.items:
        db.execute(
            text(
                """
                insert into public.prescription_items (
                    prescription_id, medicine_id, dosage, frequency, duration,
                    quantity, instructions
                )
                values (
                    :prescription_id, :medicine_id, :dosage, :frequency, :duration,
                    :quantity, :instructions
                )
                """
            ),
            {"prescription_id": prescription_id, **item.model_dump()},
        )
    if db.execute(
        text("select completed_at from public.consultations where visit_id = :visit_id"),
        {"visit_id": visit_id},
    ).scalar_one_or_none():
        recompute_visit_status(db, visit_id)
    db.execute(
        text(
            """
            insert into public.audit_logs (user_id, action, entity, entity_id)
            values (:user_id, 'visit.prescription_saved', 'visit', :visit_id)
            """
        ),
        {"user_id": profile.id, "visit_id": visit_id},
    )
    db.commit()
    return _visit_workspace(db, visit_id)


@router.post("/visits/{visit_id}/lab-orders", response_model=DoctorVisitWorkspace)
def create_lab_orders(
    visit_id: UUID,
    payload: LabOrdersCreate,
    profile: doctor_profile,
    db: database_session,
) -> DoctorVisitWorkspace:
    doctor_id = _doctor_id(db, profile)
    visit = _owned_visit(db, doctor_id, visit_id, lock=True)
    _ensure_visit_editable(db, visit)
    if visit["status"] in {"waiting", "with_doctor"}:
        consultation_exists = db.execute(
            text("select 1 from public.consultations where visit_id = :visit_id"),
            {"visit_id": visit_id},
        ).scalar_one_or_none()
        if not consultation_exists:
            raise APIError(409, "CONSULTATION_REQUIRED", "Save the consultation before ordering lab tests.")
    tests = db.execute(
        text(
            """
            select id, price_paise
            from public.lab_tests
            where id = any(:test_ids) and is_active = true
            """
        ),
        {"test_ids": payload.test_ids},
    ).mappings().all()
    if len(tests) != len(payload.test_ids):
        raise APIError(422, "LAB_TEST_NOT_AVAILABLE", "Choose active tests from the clinic catalog.")
    for test in tests:
        db.execute(
            text(
                """
                insert into public.lab_order_items (visit_id, lab_test_id, price_paise)
                values (:visit_id, :lab_test_id, :price_paise)
                on conflict (visit_id, lab_test_id) do nothing
                """
            ),
            {
                "visit_id": visit_id,
                "lab_test_id": test["id"],
                "price_paise": test["price_paise"],
            },
        )
    consultation = db.execute(
        text("select completed_at from public.consultations where visit_id = :visit_id"),
        {"visit_id": visit_id},
    ).scalar_one_or_none()
    if consultation:
        recompute_visit_status(db, visit_id)
    db.execute(
        text(
            """
            insert into public.audit_logs (user_id, action, entity, entity_id)
            values (:user_id, 'visit.lab_orders_created', 'visit', :visit_id)
            """
        ),
        {"user_id": profile.id, "visit_id": visit_id},
    )
    db.commit()
    return _visit_workspace(db, visit_id)


@router.post("/visits/{visit_id}/complete", response_model=DoctorVisitWorkspace)
def complete_doctor_visit(
    visit_id: UUID,
    payload: VisitComplete,
    profile: doctor_profile,
    db: database_session,
) -> DoctorVisitWorkspace:
    doctor_id = _doctor_id(db, profile)
    visit = _owned_visit(db, doctor_id, visit_id, lock=True)
    _ensure_visit_editable(db, visit)
    consultation = db.execute(
        text(
            """
            select id, symptoms, observations, assessment, diagnosis, notes
            from public.consultations where visit_id = :visit_id
            """
        ),
        {"visit_id": visit_id},
    ).mappings().one_or_none()
    if consultation is None:
        raise APIError(409, "CONSULTATION_REQUIRED", "Save consultation notes before completing the visit.")
    if not any(consultation[field] for field in ("symptoms", "observations", "assessment", "diagnosis", "notes")):
        raise APIError(422, "CONSULTATION_EMPTY", "Enter clinical notes before completing the visit.")

    db.execute(
        text(
            """
            update public.consultations
            set completed_at = coalesce(completed_at, now())
            where visit_id = :visit_id
            """
        ),
        {"visit_id": visit_id},
    )
    db.execute(
        text(
            """
            update public.visits
            set follow_up_date = coalesce(:follow_up_date, follow_up_date)
            where id = :visit_id
            """
        ),
        {"follow_up_date": payload.follow_up_date, "visit_id": visit_id},
    )
    follow_up_date = payload.follow_up_date or visit["follow_up_date"]
    if follow_up_date is not None:
        schedule_follow_up_reminder(db, visit_id, follow_up_date)
    fee = db.execute(
        text(
            """
            select doctor.consultation_fee_paise, profile.full_name
            from public.doctors as doctor
            join public.profiles as profile on profile.id = doctor.user_id
            where doctor.id = :doctor_id
            """
        ),
        {"doctor_id": doctor_id},
    ).mappings().one()
    db.execute(
        text(
            """
            insert into public.charges (
                visit_id, type, source_id, description, qty, unit_price_paise
            )
            values (
                :visit_id, 'consultation', :consultation_id,
                :description, 1, :unit_price_paise
            )
            on conflict (type, source_id) do nothing
            """
        ),
        {
            "visit_id": visit_id,
            "consultation_id": consultation["id"],
            "description": f"Consultation with Dr. {fee['full_name']}",
            "unit_price_paise": fee["consultation_fee_paise"],
        },
    )
    if visit["appointment_id"] is not None:
        cancel_appointment_notifications(db, visit["appointment_id"], reminders_only=True)
        appointment_status = db.execute(
            text(
                """
                update public.appointments
                set status = 'completed'
                where id = :appointment_id and status = 'checked_in'
                returning id
                """
            ),
            {"appointment_id": visit["appointment_id"]},
        ).scalar_one_or_none()
        if appointment_status is None:
            current_status = db.execute(
                text("select status from public.appointments where id = :appointment_id"),
                {"appointment_id": visit["appointment_id"]},
            ).scalar_one_or_none()
            if current_status != "completed":
                db.rollback()
                raise APIError(409, "APPOINTMENT_STATUS_CONFLICT", "The appointment status changed; refresh and retry.")
    recompute_visit_status(db, visit_id)
    db.execute(
        text(
            """
            insert into public.audit_logs (user_id, action, entity, entity_id)
            values (:user_id, 'visit.consultation_completed', 'visit', :visit_id)
            """
        ),
        {"user_id": profile.id, "visit_id": visit_id},
    )
    db.commit()
    return _visit_workspace(db, visit_id)

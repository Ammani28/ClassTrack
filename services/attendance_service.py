"""Attendance business logic, validation, transactions, and audit logging."""

from datetime import date, datetime
import json
from typing import Iterable

from sqlalchemy.orm import joinedload

from extensions import db
from models import AttendanceRecord, AttendanceSession, AuditLog, Holiday, Student, User, utc_now


class AttendanceError(Exception):
    """Base domain error for attendance operations."""


class DuplicateSessionError(AttendanceError):
    """Raised when attempting to create a second session on an existing date."""


class HolidayConflictError(AttendanceError):
    """Raised when attempting to mark attendance on a holiday/cancelled day."""


class NoActiveStudentsError(AttendanceError):
    """Raised when there are no active students to mark attendance for."""


def get_session_by_date(target_date: date) -> AttendanceSession | None:
    """Fetch the attendance session for a calendar date, if one exists."""
    return AttendanceSession.query.filter_by(attendance_date=target_date).first()


def get_holiday_by_date(target_date: date) -> Holiday | None:
    """Fetch a holiday or cancelled-class entry for a date, if one exists."""
    return Holiday.query.filter_by(holiday_date=target_date).first()


def get_active_students_ordered() -> list[Student]:
    """Return all active students sorted by roll number."""
    return (
        Student.query.filter_by(is_active=True)
        .order_by(Student.roll_number.asc())
        .all()
    )


def get_students_for_attendance_form(target_date: date) -> dict:
    """Load students and existing session state for the absentees-only marking screen."""
    existing_session = get_session_by_date(target_date)
    holiday = get_holiday_by_date(target_date)
    active_students = get_active_students_ordered()

    if existing_session is None:
        return {
            "mode": "create",
            "session": None,
            "holiday": holiday,
            "students": [
                {
                    "id": s.id,
                    "roll_number": s.roll_number,
                    "full_name": s.full_name,
                    "is_active": s.is_active,
                    "status": "PRESENT",
                }
                for s in active_students
            ],
            "absent_ids": set(),
        }

    records = (
        AttendanceRecord.query.options(joinedload(AttendanceRecord.student))
        .filter_by(session_id=existing_session.id)
        .all()
    )
    record_by_student_id = {r.student_id: r for r in records}
    absent_ids = {r.student_id for r in records if r.status == "ABSENT"}

    student_rows = []
    seen_ids = set()
    for rec in records:
        st = rec.student
        roll = st.roll_number if st else (rec.student_roll_snapshot or "")
        name = st.full_name if st else (rec.student_name_snapshot or "")
        is_act = st.is_active if st else False
        student_rows.append(
            {
                "id": rec.student_id,
                "roll_number": roll,
                "full_name": name,
                "is_active": is_act,
                "status": rec.status,
            }
        )
        seen_ids.add(rec.student_id)

    # Also include any currently active students not yet in the session (e.g. newly enrolled)
    for st in active_students:
        if st.id not in seen_ids:
            student_rows.append(
                {
                    "id": st.id,
                    "roll_number": st.roll_number,
                    "full_name": st.full_name,
                    "is_active": st.is_active,
                    "status": "PRESENT",
                }
            )

    student_rows.sort(key=lambda item: item["roll_number"])

    return {
        "mode": "edit",
        "session": existing_session,
        "holiday": holiday,
        "students": student_rows,
        "absent_ids": absent_ids,
        "record_by_student_id": record_by_student_id,
    }


def save_attendance_session(
    target_date: date,
    absent_student_ids: Iterable[int],
    user: User | None,
    notes: str | None = None,
    reason: str | None = None,
    allow_update: bool = False,
) -> tuple[AttendanceSession, bool, list[dict]]:
    """
    Create or update an attendance session transactionally using absentees-only logic.

    Returns (session, was_updated, changes_list).
    """
    holiday = get_holiday_by_date(target_date)
    if holiday is not None:
        raise HolidayConflictError(
            f"{target_date.isoformat()} is marked as '{holiday.title}' ({holiday.holiday_type}). "
            "Remove the holiday entry first if class was conducted."
        )

    absent_id_set = {int(sid) for sid in absent_student_ids}
    existing = get_session_by_date(target_date)
    username_snap = user.username if user else "system"
    user_id = user.id if user else None
    clean_notes = (notes or "").strip() or None
    clean_reason = (reason or "").strip() or None

    if existing is not None and not allow_update:
        raise DuplicateSessionError(
            f"Attendance for {target_date.isoformat()} has already been recorded. "
            "Open it in edit mode to make a logged correction."
        )

    try:
        if existing is None:
            active_students = get_active_students_ordered()
            if not active_students:
                raise NoActiveStudentsError(
                    "Cannot mark attendance because there are no active students."
                )

            active_ids = {s.id for s in active_students}
            valid_absent_ids = absent_id_set & active_ids

            total_count = len(active_students)
            absent_count = len(valid_absent_ids)
            present_count = total_count - absent_count

            session = AttendanceSession(
                attendance_date=target_date,
                total_students=total_count,
                present_count=present_count,
                absent_count=absent_count,
                notes=clean_notes,
                created_by=user_id,
                updated_by=user_id,
            )
            db.session.add(session)
            db.session.flush()

            absent_rolls = []
            for st in active_students:
                status = "ABSENT" if st.id in valid_absent_ids else "PRESENT"
                if status == "ABSENT":
                    absent_rolls.append(st.roll_number)
                db.session.add(
                    AttendanceRecord(
                        session_id=session.id,
                        student_id=st.id,
                        status=status,
                        student_roll_snapshot=st.roll_number,
                        student_name_snapshot=st.full_name,
                    )
                )

            db.session.add(
                AuditLog(
                    user_id=user_id,
                    username_snapshot=username_snap,
                    action="SESSION_CREATED",
                    entity_type="AttendanceSession",
                    entity_id=session.id,
                    target_date=target_date,
                    reason=clean_reason,
                    details=json.dumps(
                        {
                            "total_students": total_count,
                            "present_count": present_count,
                            "absent_count": absent_count,
                            "absent_roll_numbers": absent_rolls,
                        }
                    ),
                )
            )
            db.session.commit()
            return session, False, []

        # Editing an existing session (logged correction)
        existing_records = (
            AttendanceRecord.query.options(joinedload(AttendanceRecord.student))
            .filter_by(session_id=existing.id)
            .all()
        )
        record_map = {r.student_id: r for r in existing_records}
        active_students = get_active_students_ordered()

        # Union of students already recorded in this session and currently active students
        target_students_by_id: dict[int, Student] = {}
        for r in existing_records:
            if r.student is not None:
                target_students_by_id[r.student_id] = r.student
        for s in active_students:
            target_students_by_id[s.id] = s

        changes: list[dict] = []
        old_present = existing.present_count
        old_absent = existing.absent_count

        present_count = 0
        absent_count = 0

        for sid, st in sorted(
            target_students_by_id.items(), key=lambda kv: kv[1].roll_number
        ):
            new_status = "ABSENT" if sid in absent_id_set else "PRESENT"
            if new_status == "ABSENT":
                absent_count += 1
            else:
                present_count += 1

            rec = record_map.get(sid)
            if rec is None:
                db.session.add(
                    AttendanceRecord(
                        session_id=existing.id,
                        student_id=sid,
                        status=new_status,
                        student_roll_snapshot=st.roll_number,
                        student_name_snapshot=st.full_name,
                    )
                )
                changes.append(
                    {
                        "roll_number": st.roll_number,
                        "full_name": st.full_name,
                        "old_status": "NONE",
                        "new_status": new_status,
                    }
                )
            elif rec.status != new_status:
                old_status = rec.status
                rec.status = new_status
                rec.student_roll_snapshot = st.roll_number
                rec.student_name_snapshot = st.full_name
                changes.append(
                    {
                        "roll_number": st.roll_number,
                        "full_name": st.full_name,
                        "old_status": old_status,
                        "new_status": new_status,
                    }
                )

        total_count = present_count + absent_count
        existing.total_students = total_count
        existing.present_count = present_count
        existing.absent_count = absent_count
        if clean_notes is not None:
            existing.notes = clean_notes
        existing.updated_by = user_id
        existing.updated_at = utc_now()

        db.session.add(
            AuditLog(
                user_id=user_id,
                username_snapshot=username_snap,
                action="SESSION_UPDATED",
                entity_type="AttendanceSession",
                entity_id=existing.id,
                target_date=target_date,
                reason=clean_reason or "Attendance record corrected",
                details=json.dumps(
                    {
                        "previous": {
                            "present_count": old_present,
                            "absent_count": old_absent,
                        },
                        "updated": {
                            "total_students": total_count,
                            "present_count": present_count,
                            "absent_count": absent_count,
                        },
                        "changes": changes,
                    }
                ),
            )
        )
        db.session.commit()
        return existing, True, changes
    except Exception:
        db.session.rollback()
        raise


def get_session_details(session_id: int) -> dict | None:
    """Return full details, present/absent lists, and audit trail for a session."""
    session = db.session.get(AttendanceSession, session_id)
    if session is None:
        return None

    records = (
        AttendanceRecord.query.options(joinedload(AttendanceRecord.student))
        .filter_by(session_id=session.id)
        .all()
    )

    present_students = []
    absent_students = []
    all_rows = []
    for rec in records:
        st = rec.student
        row = {
            "student_id": rec.student_id,
            "roll_number": st.roll_number if st else (rec.student_roll_snapshot or ""),
            "full_name": st.full_name if st else (rec.student_name_snapshot or ""),
            "is_active": st.is_active if st else False,
            "status": rec.status,
        }
        all_rows.append(row)
        if rec.status == "ABSENT":
            absent_students.append(row)
        else:
            present_students.append(row)

    present_students.sort(key=lambda r: r["roll_number"])
    absent_students.sort(key=lambda r: r["roll_number"])
    all_rows.sort(key=lambda r: r["roll_number"])

    audit_logs = (
        AuditLog.query.filter(
            AuditLog.entity_type == "AttendanceSession",
            (AuditLog.entity_id == session.id)
            | (AuditLog.target_date == session.attendance_date),
        )
        .order_by(AuditLog.created_at.desc())
        .all()
    )

    parsed_logs = []
    for log in audit_logs:
        parsed_details = {}
        if log.details:
            try:
                parsed_details = json.loads(log.details)
            except json.JSONDecodeError:
                parsed_details = {"raw": log.details}
        parsed_logs.append(
            {
                "id": log.id,
                "action": log.action,
                "username": log.username_snapshot or "system",
                "reason": log.reason,
                "created_at": log.created_at,
                "details": parsed_details,
            }
        )

    return {
        "session": session,
        "present_students": present_students,
        "absent_students": absent_students,
        "all_rows": all_rows,
        "audit_logs": parsed_logs,
    }


def delete_attendance_session(
    session_id: int,
    user: User | None,
    reason: str | None = None,
) -> dict | None:
    """
    Permanently delete an attendance session and its records, logging the deletion.

    Returns a summary dict of the deleted session, or None if not found.
    """
    session = db.session.get(AttendanceSession, session_id)
    if session is None:
        return None

    target_date = session.attendance_date
    total_students = session.total_students
    present_count = session.present_count
    absent_count = session.absent_count
    notes = session.notes
    username_snap = user.username if user else "system"
    user_id = user.id if user else None
    clean_reason = (reason or "").strip() or "Attendance session deleted"

    try:
        absent_records = (
            AttendanceRecord.query.options(joinedload(AttendanceRecord.student))
            .filter_by(session_id=session.id, status="ABSENT")
            .all()
        )
        absent_rolls = sorted(
            (r.student.roll_number if r.student else (r.student_roll_snapshot or ""))
            for r in absent_records
        )

        AttendanceRecord.query.filter_by(session_id=session.id).delete(
            synchronize_session=False
        )
        db.session.delete(session)

        db.session.add(
            AuditLog(
                user_id=user_id,
                username_snapshot=username_snap,
                action="SESSION_DELETED",
                entity_type="AttendanceSession",
                entity_id=session_id,
                target_date=target_date,
                reason=clean_reason,
                details=json.dumps(
                    {
                        "total_students": total_students,
                        "present_count": present_count,
                        "absent_count": absent_count,
                        "absent_roll_numbers": absent_rolls,
                        "notes": notes,
                    }
                ),
            )
        )
        db.session.commit()
        return {
            "id": session_id,
            "attendance_date": target_date,
            "total_students": total_students,
            "present_count": present_count,
            "absent_count": absent_count,
        }
    except Exception:
        db.session.rollback()
        raise


def log_audit_event(
    user: User | None,
    action: str,
    entity_type: str,
    entity_id: int | None = None,
    target_date: date | None = None,
    details: dict | None = None,
    reason: str | None = None,
) -> None:
    """Persist an audit log entry."""
    entry = AuditLog(
        user_id=user.id if user else None,
        username_snapshot=user.username if user else "system",
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        target_date=target_date,
        details=json.dumps(details) if details is not None else None,
        reason=reason,
    )
    db.session.add(entry)
    db.session.commit()

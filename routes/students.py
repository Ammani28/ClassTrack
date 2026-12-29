"""Student management routes (CRUD, search, sort, import, export)."""

import csv
from io import BytesIO, StringIO
from pathlib import Path

from flask import Blueprint, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
import openpyxl
from sqlalchemy import func, or_

from extensions import db
from models import AttendanceRecord, Student
from services.attendance_service import log_audit_event

students_bp = Blueprint("students", __name__, url_prefix="/students")

ALLOWED_IMPORT_EXTENSIONS = {".csv", ".xlsx", ".xls"}


@students_bp.route("/", methods=["GET"])
@login_required
def index():
    """Display student directory with search, status filter, and roll-number sort."""
    q = (request.args.get("q") or "").strip()
    status_filter = (request.args.get("status") or "all").lower()
    sort_dir = (request.args.get("sort") or "asc").lower()

    query = Student.query
    if q:
        like_term = f"%{q}%"
        query = query.filter(
            or_(
                Student.roll_number.ilike(like_term),
                Student.full_name.ilike(like_term),
            )
        )

    if status_filter == "active":
        query = query.filter(Student.is_active.is_(True))
    elif status_filter == "inactive":
        query = query.filter(Student.is_active.is_(False))

    if sort_dir == "desc":
        query = query.order_by(Student.roll_number.desc())
    else:
        query = query.order_by(Student.roll_number.asc())

    students = query.all()

    total_all = Student.query.count()
    total_active = Student.query.filter_by(is_active=True).count()
    total_inactive = total_all - total_active

    return render_template(
        "students.html",
        students=students,
        q=q,
        status_filter=status_filter,
        sort_dir=sort_dir,
        total_all=total_all,
        total_active=total_active,
        total_inactive=total_inactive,
    )


@students_bp.route("/add", methods=["POST"])
@login_required
def add_student():
    """Add a single student after validating duplicate roll numbers."""
    roll_number = (request.form.get("roll_number") or "").strip().upper()
    full_name = (request.form.get("full_name") or "").strip()
    is_active = request.form.get("is_active", "1") == "1"

    if not roll_number or not full_name:
        flash("Both Roll Number and Full Name are required.", "danger")
        return redirect(url_for("students.index"))

    if len(roll_number) > 40 or len(full_name) > 150:
        flash("Roll Number or Full Name exceeds allowed length.", "danger")
        return redirect(url_for("students.index"))

    existing = Student.query.filter(
        func.upper(Student.roll_number) == roll_number
    ).first()
    if existing is not None:
        flash(
            f"Roll number '{roll_number}' already belongs to {existing.full_name}.",
            "danger",
        )
        return redirect(url_for("students.index"))

    student = Student(
        roll_number=roll_number,
        full_name=full_name,
        is_active=is_active,
    )
    db.session.add(student)
    db.session.commit()

    log_audit_event(
        current_user,
        action="STUDENT_ADDED",
        entity_type="Student",
        entity_id=student.id,
        details={"roll_number": student.roll_number, "full_name": student.full_name},
    )
    flash(f"Added student {roll_number} — {full_name}.", "success")
    return redirect(url_for("students.index"))


@students_bp.route("/<int:student_id>/edit", methods=["POST"])
@login_required
def edit_student(student_id: int):
    """Update student details while preventing duplicate roll numbers."""
    student = db.session.get(Student, student_id)
    if student is None:
        flash("Student not found.", "danger")
        return redirect(url_for("students.index"))

    roll_number = (request.form.get("roll_number") or "").strip().upper()
    full_name = (request.form.get("full_name") or "").strip()
    is_active = request.form.get("is_active") == "1"

    if not roll_number or not full_name:
        flash("Roll Number and Full Name cannot be empty.", "danger")
        return redirect(url_for("students.index"))

    conflict = Student.query.filter(
        func.upper(Student.roll_number) == roll_number,
        Student.id != student.id,
    ).first()
    if conflict is not None:
        flash(
            f"Roll number '{roll_number}' is already assigned to {conflict.full_name}.",
            "danger",
        )
        return redirect(url_for("students.index"))

    old_data = {
        "roll_number": student.roll_number,
        "full_name": student.full_name,
        "is_active": student.is_active,
    }
    student.roll_number = roll_number
    student.full_name = full_name
    student.is_active = is_active
    db.session.commit()

    log_audit_event(
        current_user,
        action="STUDENT_UPDATED",
        entity_type="Student",
        entity_id=student.id,
        details={
            "before": old_data,
            "after": {
                "roll_number": student.roll_number,
                "full_name": student.full_name,
                "is_active": student.is_active,
            },
        },
    )
    flash(f"Updated student {student.roll_number} — {student.full_name}.", "success")
    return redirect(url_for("students.index"))


@students_bp.route("/<int:student_id>/toggle-status", methods=["POST"])
@login_required
def toggle_status(student_id: int):
    """Activate or deactivate a student without affecting historical attendance."""
    student = db.session.get(Student, student_id)
    if student is None:
        flash("Student not found.", "danger")
        return redirect(url_for("students.index"))

    student.is_active = not student.is_active
    db.session.commit()

    state_label = "activated" if student.is_active else "deactivated"
    log_audit_event(
        current_user,
        action="STUDENT_STATUS_CHANGED",
        entity_type="Student",
        entity_id=student.id,
        details={
            "roll_number": student.roll_number,
            "is_active": student.is_active,
        },
    )
    flash(
        f"Student {student.roll_number} ({student.full_name}) {state_label}. Historical attendance records remain preserved.",
        "info",
    )
    return redirect(url_for("students.index"))


@students_bp.route("/<int:student_id>/delete", methods=["POST"])
@login_required
def delete_student(student_id: int):
    """Delete a student if they have no attendance history; otherwise advise deactivation."""
    student = db.session.get(Student, student_id)
    if student is None:
        flash("Student not found.", "danger")
        return redirect(url_for("students.index"))

    record_count = AttendanceRecord.query.filter_by(student_id=student.id).count()
    if record_count > 0:
        flash(
            f"Cannot permanently delete {student.roll_number} because they have {record_count} saved attendance record(s). "
            "Use Deactivate instead so historical attendance remains intact.",
            "warning",
        )
        return redirect(url_for("students.index"))

    roll_snap = student.roll_number
    name_snap = student.full_name
    db.session.delete(student)
    db.session.commit()

    log_audit_event(
        current_user,
        action="STUDENT_DELETED",
        entity_type="Student",
        entity_id=student_id,
        details={"roll_number": roll_snap, "full_name": name_snap},
    )
    flash(f"Deleted student {roll_snap} — {name_snap}.", "success")
    return redirect(url_for("students.index"))


def _resolve_column(columns: list[str], candidates: tuple[str, ...]) -> str | None:
    normalized = {str(c).strip().lower().replace("_", " "): c for c in columns}
    for cand in candidates:
        if cand in normalized:
            return normalized[cand]
    return None


def _read_tabular_upload(uploaded, ext: str) -> tuple[list[str], list[dict]]:
    """Read a CSV or XLSX upload into (headers, row_dicts) without pandas."""
    if ext == ".csv":
        raw_bytes = uploaded.read()
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(StringIO(text))
        headers = [h for h in (reader.fieldnames or []) if h is not None]
        rows = list(reader)
        return headers, rows

    wb = openpyxl.load_workbook(uploaded, read_only=True, data_only=True)
    try:
        ws = wb.active
        iter_rows = ws.iter_rows(values_only=True)
        header_row = next(iter_rows, None)
        if not header_row:
            return [], []
        headers = [
            str(h).strip() if h is not None else "" for h in header_row
        ]
        rows: list[dict] = []
        for values in iter_rows:
            row_dict = {
                headers[idx]: values[idx] if idx < len(values) else None
                for idx in range(len(headers))
                if headers[idx]
            }
            if any(v is not None and str(v).strip() != "" for v in row_dict.values()):
                rows.append(row_dict)
        return [h for h in headers if h], rows
    finally:
        wb.close()


@students_bp.route("/import", methods=["POST"])
@login_required
def import_students():
    """Bulk import students from an uploaded CSV or Excel file."""
    uploaded = request.files.get("file")
    if uploaded is None or not uploaded.filename:
        flash("Please choose a CSV or Excel file to upload.", "danger")
        return redirect(url_for("students.index"))

    ext = Path(uploaded.filename).suffix.lower()
    if ext not in ALLOWED_IMPORT_EXTENSIONS:
        flash("Unsupported file type. Upload a .csv, .xlsx, or .xls file.", "danger")
        return redirect(url_for("students.index"))

    try:
        columns, rows = _read_tabular_upload(uploaded, ext)
    except Exception as exc:
        flash(f"Could not read uploaded file: {exc}", "danger")
        return redirect(url_for("students.index"))

    if not rows:
        flash("Uploaded file contains no rows.", "warning")
        return redirect(url_for("students.index"))

    roll_col = _resolve_column(
        columns, ("roll number", "roll no", "roll", "regd no", "register number")
    )
    name_col = _resolve_column(
        columns, ("full name", "student name", "name")
    )
    status_col = _resolve_column(columns, ("status", "active"))

    if roll_col is None or name_col is None:
        flash(
            "File must include 'Roll Number' and 'Full Name' columns.",
            "danger",
        )
        return redirect(url_for("students.index"))

    existing_rolls = {
        r[0].upper() for r in db.session.query(Student.roll_number).all()
    }
    added_count = 0
    skipped_count = 0

    try:
        for row in rows:
            raw_roll_val = row.get(roll_col)
            raw_name_val = row.get(name_col)
            raw_roll = "" if raw_roll_val is None else str(raw_roll_val).strip().upper()
            raw_name = "" if raw_name_val is None else str(raw_name_val).strip()
            if not raw_roll or not raw_name:
                skipped_count += 1
                continue
            if raw_roll in existing_rolls:
                skipped_count += 1
                continue

            is_active = True
            if status_col is not None and row.get(status_col) is not None:
                sval = str(row.get(status_col)).strip().lower()
                if sval:
                    is_active = sval not in {"inactive", "0", "false", "no"}

            db.session.add(
                Student(
                    roll_number=raw_roll[:40],
                    full_name=raw_name[:150],
                    is_active=is_active,
                )
            )
            existing_rolls.add(raw_roll)
            added_count += 1

        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        flash(f"Import failed due to a database error: {exc}", "danger")
        return redirect(url_for("students.index"))

    log_audit_event(
        current_user,
        action="STUDENTS_IMPORTED",
        entity_type="Student",
        details={"added": added_count, "skipped": skipped_count},
    )
    flash(
        f"Import complete: {added_count} student(s) added, {skipped_count} duplicate/blank row(s) skipped.",
        "success" if added_count > 0 else "info",
    )
    return redirect(url_for("students.index"))


@students_bp.route("/export/<fmt>", methods=["GET"])
@login_required
def export_students(fmt: str):
    """Export the student directory to Excel or CSV."""
    students = Student.query.order_by(Student.roll_number.asc()).all()
    headers = ["Roll Number", "Full Name", "Status"]

    if fmt == "csv":
        text_buf = StringIO()
        writer = csv.writer(text_buf)
        writer.writerow(headers)
        for s in students:
            writer.writerow([s.roll_number, s.full_name, s.status_label])
        buf = BytesIO(text_buf.getvalue().encode("utf-8"))
        buf.seek(0)
        return send_file(
            buf,
            as_attachment=True,
            download_name="ClassTrack_Students.csv",
            mimetype="text/csv",
        )

    if fmt == "excel":
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Students"
        ws.append(headers)
        for s in students:
            ws.append([s.roll_number, s.full_name, s.status_label])
        buf = BytesIO()
        wb.save(buf)
        buf.seek(0)
        return send_file(
            buf,
            as_attachment=True,
            download_name="ClassTrack_Students.xlsx",
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    flash("Invalid export format requested.", "danger")
    return redirect(url_for("students.index"))

"""Absentees-only attendance marking and attendance history routes."""

from datetime import date, datetime, timedelta

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from models import AttendanceSession, AuditLog, Holiday
from services.attendance_service import (
    AttendanceError,
    delete_attendance_session,
    get_session_details,
    get_students_for_attendance_form,
    save_attendance_session,
)
from services.roll_parser import parse_bulk_attendance_input

attendance_bp = Blueprint("attendance", __name__)


def _parse_date(raw: str | None, fallback: date | None = None) -> date | None:
    if not raw:
        return fallback
    try:
        return datetime.strptime(raw.strip(), "%Y-%m-%d").date()
    except ValueError:
        return fallback


@attendance_bp.route("/attendance", methods=["GET"])
@login_required
def mark_attendance():
    """Render the absentees-only attendance marking interface for a selected date."""
    raw_date = request.args.get("date")
    selected_date = _parse_date(raw_date, date.today())
    if raw_date and _parse_date(raw_date) is None:
        flash("Invalid date format provided. Showing today's date instead.", "warning")

    context = get_students_for_attendance_form(selected_date)
    return render_template(
        "attendance.html",
        selected_date=selected_date,
        mode=context["mode"],
        existing_session=context["session"],
        holiday=context["holiday"],
        students=context["students"],
        absent_ids=context["absent_ids"],
    )


@attendance_bp.route("/attendance/parse-bulk", methods=["POST"])
@login_required
def parse_bulk_attendance():
    """Parse short or full roll numbers against the live database roster for preview."""
    payload = request.get_json(silent=True) or {}
    raw_text = str(payload.get("text") or "")
    mode = str(payload.get("mode") or "ABSENT").upper()
    selected_date = _parse_date(payload.get("date"), date.today())

    context = get_students_for_attendance_form(selected_date)
    result = parse_bulk_attendance_input(
        raw_text=raw_text,
        students=context["students"],
        default_mode=mode,
    )
    return jsonify(result)


@attendance_bp.route("/attendance/save", methods=["POST"])
@login_required
def save_attendance():
    """Save a new attendance session or apply a logged correction to an existing one."""
    selected_date = _parse_date(request.form.get("attendance_date"))
    if selected_date is None:
        flash("Please provide a valid attendance date.", "danger")
        return redirect(url_for("attendance.mark_attendance"))

    mode = (request.form.get("mode") or "create").strip().lower()
    allow_update = mode == "edit"
    notes = request.form.get("notes")
    reason = request.form.get("reason")

    raw_absent_ids = request.form.getlist("absent_ids")
    absent_ids: list[int] = []
    for val in raw_absent_ids:
        try:
            absent_ids.append(int(val))
        except ValueError:
            continue

    try:
        session, was_updated, changes = save_attendance_session(
            target_date=selected_date,
            absent_student_ids=absent_ids,
            user=current_user,
            notes=notes,
            reason=reason,
            allow_update=allow_update,
        )
    except AttendanceError as exc:
        flash(str(exc), "danger")
        return redirect(
            url_for("attendance.mark_attendance", date=selected_date.isoformat())
        )

    if was_updated:
        flash(
            f"Updated attendance for {selected_date.strftime('%d %b %Y')}: "
            f"Present {session.present_count}, Absent {session.absent_count} "
            f"({session.attendance_percentage:.2f}%). {len(changes)} student change(s) logged.",
            "success",
        )
    else:
        flash(
            f"Attendance saved for {selected_date.strftime('%d %b %Y')}: "
            f"Present {session.present_count}, Absent {session.absent_count} "
            f"({session.attendance_percentage:.2f}%).",
            "success",
        )

    return redirect(url_for("attendance.session_detail", session_id=session.id))


@attendance_bp.route("/history", methods=["GET"])
@login_required
def history():
    """Browse historical attendance sessions with quick filters and correction logs."""
    today = date.today()
    preset = (request.args.get("preset") or "all").strip().lower()
    search_date_raw = (request.args.get("search_date") or "").strip()
    start_raw = (request.args.get("start_date") or "").strip()
    end_raw = (request.args.get("end_date") or "").strip()

    start_date = None
    end_date = None

    if search_date_raw:
        exact = _parse_date(search_date_raw)
        if exact:
            start_date = exact
            end_date = exact
            preset = "exact"
        else:
            flash("Invalid search date format.", "warning")
    elif preset == "today":
        start_date = today
        end_date = today
    elif preset == "yesterday":
        y = today - timedelta(days=1)
        start_date = y
        end_date = y
    elif preset == "7days":
        start_date = today - timedelta(days=6)
        end_date = today
    elif preset == "30days":
        start_date = today - timedelta(days=29)
        end_date = today
    elif preset == "custom" or start_raw or end_raw:
        preset = "custom"
        start_date = _parse_date(start_raw)
        end_date = _parse_date(end_raw)

    query = AttendanceSession.query
    if start_date is not None:
        query = query.filter(AttendanceSession.attendance_date >= start_date)
    if end_date is not None:
        query = query.filter(AttendanceSession.attendance_date <= end_date)

    sessions = query.order_by(AttendanceSession.attendance_date.desc()).all()

    correction_logs = (
        AuditLog.query.filter(
            AuditLog.entity_type == "AttendanceSession",
            AuditLog.action.in_(["SESSION_CREATED", "SESSION_UPDATED", "SESSION_DELETED"]),
        )
        .order_by(AuditLog.created_at.desc())
        .limit(25)
        .all()
    )
    holidays = Holiday.query.order_by(Holiday.holiday_date.desc()).limit(20).all()

    return render_template(
        "history.html",
        sessions=sessions,
        preset=preset,
        search_date=search_date_raw,
        start_date=start_date.isoformat() if start_date else "",
        end_date=end_date.isoformat() if end_date else "",
        correction_logs=correction_logs,
        holidays=holidays,
    )


@attendance_bp.route("/history/<int:session_id>", methods=["GET"])
@login_required
def session_detail(session_id: int):
    """Display full present/absent breakdown and audit history for one session."""
    details = get_session_details(session_id)
    if details is None:
        flash("Attendance session not found.", "danger")
        return redirect(url_for("attendance.history"))

    return render_template("session_detail.html", **details)


@attendance_bp.route("/history/<int:session_id>/delete", methods=["POST"])
@login_required
def delete_attendance(session_id: int):
    """Delete a saved attendance session and log the deletion in the audit trail."""
    reason = request.form.get("reason")
    next_page = (request.form.get("next") or "").strip().lower()

    deleted = delete_attendance_session(
        session_id=session_id,
        user=current_user,
        reason=reason,
    )
    if deleted is None:
        flash("Attendance session not found.", "danger")
        return redirect(url_for("attendance.history"))

    target_date = deleted["attendance_date"]
    flash(
        f"Deleted attendance for {target_date.strftime('%d %b %Y')} "
        f"(Present: {deleted['present_count']}, Absent: {deleted['absent_count']}). "
        "Deletion recorded in the audit log.",
        "success",
    )
    if next_page == "mark":
        return redirect(
            url_for("attendance.mark_attendance", date=target_date.isoformat())
        )
    return redirect(url_for("attendance.history"))

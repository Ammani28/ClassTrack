"""Daily, weekly, monthly, and individual student reports + Excel/PDF export routes."""

from calendar import month_name
from datetime import date, datetime, timedelta

from flask import Blueprint, flash, redirect, render_template, request, send_file, url_for
from flask_login import login_required

from models import AttendanceSession, Student
from services.report_service import (
    build_daily_report,
    build_monthly_report,
    build_period_report,
    build_student_report,
    export_complete_history_excel,
    export_daily_excel,
    export_daily_pdf,
    export_period_excel,
    export_period_pdf,
    export_student_excel,
    export_student_pdf,
)

reports_bp = Blueprint("reports", __name__, url_prefix="/reports")


def _parse_date(raw: str | None, fallback: date) -> date:
    if not raw:
        return fallback
    try:
        return datetime.strptime(raw.strip(), "%Y-%m-%d").date()
    except ValueError:
        return fallback


def _parse_optional_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return datetime.strptime(raw.strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


@reports_bp.route("/", methods=["GET"])
@login_required
def index():
    """Render daily, weekly, monthly, and individual student reports."""
    today = date.today()
    latest_session = AttendanceSession.query.order_by(
        AttendanceSession.attendance_date.desc()
    ).first()
    default_daily_date = latest_session.attendance_date if latest_session else today

    tab = (request.args.get("tab") or "monthly").strip().lower()
    if tab not in {"daily", "weekly", "monthly", "student"}:
        tab = "monthly"

    # Daily parameters
    daily_date = _parse_date(request.args.get("daily_date"), default_daily_date)
    daily_report = build_daily_report(daily_date)

    # Weekly parameters (default current Mon..Sun or 7-day window ending today)
    default_week_start = today - timedelta(days=today.weekday())
    default_week_end = default_week_start + timedelta(days=6)
    week_start = _parse_date(request.args.get("week_start"), default_week_start)
    week_end = _parse_date(request.args.get("week_end"), default_week_end)
    if week_end < week_start:
        week_start, week_end = week_end, week_start
    weekly_report = build_period_report(week_start, week_end)

    # Monthly parameters
    try:
        sel_year = int(request.args.get("year") or today.year)
        sel_month = int(request.args.get("month") or today.month)
        if not (1 <= sel_month <= 12):
            sel_month = today.month
    except ValueError:
        sel_year, sel_month = today.year, today.month
    monthly_report = build_monthly_report(sel_year, sel_month)

    # Individual student parameters
    students_list = Student.query.order_by(Student.roll_number.asc()).all()
    sel_student_id = request.args.get("student_id", type=int)
    if sel_student_id is None and students_list:
        sel_student_id = students_list[0].id
    st_start = _parse_optional_date(request.args.get("st_start"))
    st_end = _parse_optional_date(request.args.get("st_end"))
    student_report = (
        build_student_report(sel_student_id, st_start, st_end)
        if sel_student_id is not None
        else None
    )

    months = [(m, month_name[m]) for m in range(1, 13)]
    years = list(range(today.year - 3, today.year + 2))

    return render_template(
        "reports.html",
        tab=tab,
        daily_date=daily_date,
        daily_report=daily_report,
        week_start=week_start,
        week_end=week_end,
        weekly_report=weekly_report,
        sel_year=sel_year,
        sel_month=sel_month,
        monthly_report=monthly_report,
        months=months,
        years=years,
        students_list=students_list,
        sel_student_id=sel_student_id,
        st_start=st_start,
        st_end=st_end,
        student_report=student_report,
    )


@reports_bp.route("/export/daily/<fmt>", methods=["GET"])
@login_required
def export_daily(fmt: str):
    target_date = _parse_date(request.args.get("date"), date.today())
    if fmt == "excel":
        buf, fname = export_daily_excel(target_date)
        return send_file(
            buf,
            as_attachment=True,
            download_name=fname,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    if fmt == "pdf":
        buf, fname = export_daily_pdf(target_date)
        return send_file(
            buf, as_attachment=True, download_name=fname, mimetype="application/pdf"
        )
    flash("Unsupported export format.", "danger")
    return redirect(url_for("reports.index", tab="daily"))


@reports_bp.route("/export/weekly/<fmt>", methods=["GET"])
@login_required
def export_weekly(fmt: str):
    today = date.today()
    default_start = today - timedelta(days=today.weekday())
    default_end = default_start + timedelta(days=6)
    start_date = _parse_date(request.args.get("start"), default_start)
    end_date = _parse_date(request.args.get("end"), default_end)
    if end_date < start_date:
        start_date, end_date = end_date, start_date

    report = build_period_report(start_date, end_date)
    period_label = f"{start_date.strftime('%d %b %Y')} to {end_date.strftime('%d %b %Y')}"
    base_name = f"ClassTrack_Weekly_{start_date.isoformat()}_{end_date.isoformat()}"

    if fmt == "excel":
        buf, fname = export_period_excel(
            report, "Weekly Attendance Report", period_label, f"{base_name}.xlsx"
        )
        return send_file(
            buf,
            as_attachment=True,
            download_name=fname,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    if fmt == "pdf":
        buf, fname = export_period_pdf(
            report, "Weekly Attendance Report", period_label, f"{base_name}.pdf"
        )
        return send_file(
            buf, as_attachment=True, download_name=fname, mimetype="application/pdf"
        )
    flash("Unsupported export format.", "danger")
    return redirect(url_for("reports.index", tab="weekly"))


@reports_bp.route("/export/monthly/<fmt>", methods=["GET"])
@login_required
def export_monthly(fmt: str):
    today = date.today()
    year = request.args.get("year", default=today.year, type=int)
    month = request.args.get("month", default=today.month, type=int)
    if not (1 <= month <= 12):
        month = today.month

    report = build_monthly_report(year, month)
    period_label = report["month_name"]
    base_name = f"ClassTrack_Monthly_{year}_{month:02d}"

    if fmt == "excel":
        buf, fname = export_period_excel(
            report, "Monthly Attendance Report", period_label, f"{base_name}.xlsx"
        )
        return send_file(
            buf,
            as_attachment=True,
            download_name=fname,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    if fmt == "pdf":
        buf, fname = export_period_pdf(
            report, "Monthly Attendance Report", period_label, f"{base_name}.pdf"
        )
        return send_file(
            buf, as_attachment=True, download_name=fname, mimetype="application/pdf"
        )
    flash("Unsupported export format.", "danger")
    return redirect(url_for("reports.index", tab="monthly"))


@reports_bp.route("/export/student/<int:student_id>/<fmt>", methods=["GET"])
@login_required
def export_student(student_id: int, fmt: str):
    st_start = _parse_optional_date(request.args.get("start"))
    st_end = _parse_optional_date(request.args.get("end"))
    report = build_student_report(student_id, st_start, st_end)
    if report is None:
        flash("Student not found.", "danger")
        return redirect(url_for("reports.index", tab="student"))

    if fmt == "excel":
        buf, fname = export_student_excel(report)
        return send_file(
            buf,
            as_attachment=True,
            download_name=fname,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    if fmt == "pdf":
        buf, fname = export_student_pdf(report)
        return send_file(
            buf, as_attachment=True, download_name=fname, mimetype="application/pdf"
        )
    flash("Unsupported export format.", "danger")
    return redirect(url_for("reports.index", tab="student"))


@reports_bp.route("/export/history/excel", methods=["GET"])
@login_required
def export_history():
    buf, fname = export_complete_history_excel()
    return send_file(
        buf,
        as_attachment=True,
        download_name=fname,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

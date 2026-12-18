"""Dashboard and Analytics routes powered strictly by live database metrics."""

from collections import defaultdict
from datetime import date

from flask import Blueprint, render_template, request
from flask_login import login_required

from models import AttendanceSession, Holiday, Student
from services.attendance_service import get_session_by_date
from services.report_service import build_monthly_report, build_period_report

dashboard_bp = Blueprint("dashboard", __name__)


def _compute_monthly_trends() -> list[dict]:
    """Aggregate attendance percentage by calendar month from saved sessions."""
    holiday_dates = {h.holiday_date for h in Holiday.query.all()}
    sessions = AttendanceSession.query.order_by(
        AttendanceSession.attendance_date.asc()
    ).all()
    buckets: dict[str, dict] = defaultdict(
        lambda: {"present": 0, "total": 0, "days": 0}
    )
    for s in sessions:
        if s.attendance_date in holiday_dates:
            continue
        key = s.attendance_date.strftime("%Y-%m")
        label = s.attendance_date.strftime("%b %Y")
        buckets[key]["label"] = label
        buckets[key]["present"] += s.present_count
        buckets[key]["total"] += s.total_students
        buckets[key]["days"] += 1

    trends = []
    for key in sorted(buckets.keys()):
        b = buckets[key]
        pct = round((b["present"] / b["total"]) * 100.0, 2) if b["total"] else 0.0
        trends.append(
            {
                "month": b["label"],
                "percentage": pct,
                "conducted_days": b["days"],
            }
        )
    return trends[-12:]


@dashboard_bp.route("/", methods=["GET"])
@dashboard_bp.route("/dashboard", methods=["GET"])
@login_required
def index():
    """Main dashboard showing live statistics, charts, and student watchlists."""
    today = date.today()
    total_active_students = Student.query.filter_by(is_active=True).count()
    today_session = get_session_by_date(today)

    monthly_report = build_monthly_report(today.year, today.month)
    # Fallback summary across all time if current month has 0 conducted sessions yet
    overall_report = build_period_report(date(1900, 1, 1), date(2100, 12, 31))
    watchlist_report = (
        monthly_report if monthly_report["total_conducted_days"] > 0 else overall_report
    )
    watchlist_scope = (
        monthly_report["month_name"]
        if monthly_report["total_conducted_days"] > 0
        else "All Conducted Sessions"
    )

    recent_sessions = (
        AttendanceSession.query.order_by(AttendanceSession.attendance_date.desc())
        .limit(8)
        .all()
    )

    # Chart 1: Daily attendance trend (last 14 conducted sessions chronological)
    holiday_dates = {h.holiday_date for h in Holiday.query.all()}
    trend_sessions = [
        s
        for s in AttendanceSession.query.order_by(
            AttendanceSession.attendance_date.desc()
        )
        .limit(20)
        .all()
        if s.attendance_date not in holiday_dates
    ][:14]
    trend_sessions.reverse()

    daily_chart = {
        "labels": [s.attendance_date.strftime("%d %b") for s in trend_sessions],
        "percentages": [s.attendance_percentage for s in trend_sessions],
        "present": [s.present_count for s in trend_sessions],
        "absent": [s.absent_count for s in trend_sessions],
    }

    # Chart 2: Present vs Absent distribution (today's session or current month total)
    if today_session:
        dist_present = today_session.present_count
        dist_absent = today_session.absent_count
        dist_label = f"Today ({today.strftime('%d %b')})"
    elif watchlist_report["total_conducted_days"] > 0:
        dist_present = sum(
            d["present_count"] for d in watchlist_report["daily_breakdown"]
        )
        dist_absent = sum(
            d["absent_count"] for d in watchlist_report["daily_breakdown"]
        )
        dist_label = watchlist_scope
    else:
        dist_present = 0
        dist_absent = 0
        dist_label = "No Sessions Recorded"

    monthly_trends = _compute_monthly_trends()

    return render_template(
        "dashboard.html",
        today=today,
        total_active_students=total_active_students,
        today_session=today_session,
        monthly_report=monthly_report,
        watchlist_report=watchlist_report,
        watchlist_scope=watchlist_scope,
        recent_sessions=recent_sessions,
        daily_chart=daily_chart,
        dist_present=dist_present,
        dist_absent=dist_absent,
        dist_label=dist_label,
        monthly_trends=monthly_trends,
    )


@dashboard_bp.route("/analytics", methods=["GET"])
@login_required
def analytics():
    """Dedicated deep-dive attendance analytics page with interactive Chart.js charts."""
    window = (request.args.get("window") or "30").strip().lower()
    holiday_dates = {h.holiday_date for h in Holiday.query.all()}

    all_sessions = [
        s
        for s in AttendanceSession.query.order_by(
            AttendanceSession.attendance_date.asc()
        ).all()
        if s.attendance_date not in holiday_dates
    ]

    if window in {"14", "30", "60"}:
        scoped_sessions = all_sessions[-int(window) :]
    else:
        window = "all"
        scoped_sessions = all_sessions

    if scoped_sessions:
        period_report = build_period_report(
            scoped_sessions[0].attendance_date, scoped_sessions[-1].attendance_date
        )
    else:
        period_report = build_period_report(date(1900, 1, 1), date(2100, 12, 31))

    daily_chart = {
        "labels": [s.attendance_date.strftime("%d %b") for s in scoped_sessions],
        "percentages": [s.attendance_percentage for s in scoped_sessions],
        "present": [s.present_count for s in scoped_sessions],
        "absent": [s.absent_count for s in scoped_sessions],
    }

    monthly_trends = _compute_monthly_trends()

    total_present = sum(s.present_count for s in scoped_sessions)
    total_absent = sum(s.absent_count for s in scoped_sessions)

    # Attendance distribution buckets across students
    buckets = {"90-100%": 0, "75-89%": 0, "65-74%": 0, "<65%": 0}
    for row in period_report["student_rows"]:
        p = row["percentage"]
        if p >= 90:
            buckets["90-100%"] += 1
        elif p >= 75:
            buckets["75-89%"] += 1
        elif p >= 65:
            buckets["65-74%"] += 1
        else:
            buckets["<65%"] += 1

    # Student comparison chart (sorted ascending so lowest attendance stands out first)
    sorted_students = sorted(
        period_report["student_rows"], key=lambda r: (r["percentage"], r["roll_number"])
    )
    student_comparison = {
        "labels": [r["roll_number"] for r in sorted_students],
        "names": [r["full_name"] for r in sorted_students],
        "percentages": [r["percentage"] for r in sorted_students],
    }

    return render_template(
        "analytics.html",
        window=window,
        period_report=period_report,
        daily_chart=daily_chart,
        monthly_trends=monthly_trends,
        total_present=total_present,
        total_absent=total_absent,
        buckets=buckets,
        student_comparison=student_comparison,
    )

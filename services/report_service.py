"""Reporting and Excel/PDF export services calculated strictly from saved DB records."""

from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import joinedload

from extensions import db
from models import AttendanceRecord, AttendanceSession, Holiday, Student
from seed_data import get_settings_dict


def _get_conducted_sessions(
    start_date: date | None = None, end_date: date | None = None
) -> list[AttendanceSession]:
    """Return saved attendance sessions excluding any dates marked as holiday/cancelled."""
    holiday_dates = {h.holiday_date for h in Holiday.query.all()}
    query = AttendanceSession.query
    if start_date is not None:
        query = query.filter(AttendanceSession.attendance_date >= start_date)
    if end_date is not None:
        query = query.filter(AttendanceSession.attendance_date <= end_date)
    sessions = query.order_by(AttendanceSession.attendance_date.asc()).all()
    return [s for s in sessions if s.attendance_date not in holiday_dates]


def build_daily_report(target_date: date) -> dict:
    """Build daily report from saved attendance session and records."""
    holiday = Holiday.query.filter_by(holiday_date=target_date).first()
    session = AttendanceSession.query.filter_by(attendance_date=target_date).first()
    if session is None or holiday is not None:
        return {
            "date": target_date,
            "holiday": holiday,
            "session": None,
            "total_students": 0,
            "present_count": 0,
            "absent_count": 0,
            "attendance_percentage": 0.0,
            "rows": [],
        }

    records = (
        AttendanceRecord.query.options(joinedload(AttendanceRecord.student))
        .filter_by(session_id=session.id)
        .all()
    )
    rows = []
    for rec in records:
        st = rec.student
        rows.append(
            {
                "student_id": rec.student_id,
                "roll_number": st.roll_number if st else (rec.student_roll_snapshot or ""),
                "full_name": st.full_name if st else (rec.student_name_snapshot or ""),
                "is_active": st.is_active if st else False,
                "status": rec.status,
            }
        )
    rows.sort(key=lambda r: r["roll_number"])

    return {
        "date": target_date,
        "holiday": None,
        "session": session,
        "total_students": session.total_students,
        "present_count": session.present_count,
        "absent_count": session.absent_count,
        "attendance_percentage": session.attendance_percentage,
        "rows": rows,
    }


def build_period_report(start_date: date, end_date: date) -> dict:
    """Build weekly, monthly, or custom-range report from saved sessions only."""
    settings = get_settings_dict()
    min_thresh = float(settings.get("min_attendance_threshold", 75))
    warn_thresh = float(settings.get("warning_threshold", 65))

    sessions = _get_conducted_sessions(start_date, end_date)
    holidays = (
        Holiday.query.filter(
            Holiday.holiday_date >= start_date, Holiday.holiday_date <= end_date
        )
        .order_by(Holiday.holiday_date.asc())
        .all()
    )

    total_conducted_days = len(sessions)
    daily_breakdown = [
        {
            "session_id": s.id,
            "date": s.attendance_date,
            "total_students": s.total_students,
            "present_count": s.present_count,
            "absent_count": s.absent_count,
            "percentage": s.attendance_percentage,
        }
        for s in sessions
    ]

    if not sessions:
        return {
            "start_date": start_date,
            "end_date": end_date,
            "total_conducted_days": 0,
            "holidays": holidays,
            "daily_breakdown": [],
            "student_rows": [],
            "class_average": 0.0,
            "below_75": [],
            "below_65": [],
            "perfect_100": [],
            "min_threshold": min_thresh,
            "warning_threshold": warn_thresh,
        }

    session_ids = [s.id for s in sessions]
    records = (
        AttendanceRecord.query.options(joinedload(AttendanceRecord.student))
        .filter(AttendanceRecord.session_id.in_(session_ids))
        .all()
    )

    stats: dict[int, dict] = {}
    for rec in records:
        entry = stats.get(rec.student_id)
        if entry is None:
            st = rec.student
            entry = {
                "student_id": rec.student_id,
                "roll_number": st.roll_number if st else (rec.student_roll_snapshot or ""),
                "full_name": st.full_name if st else (rec.student_name_snapshot or ""),
                "is_active": st.is_active if st else False,
                "present_days": 0,
                "absent_days": 0,
            }
            stats[rec.student_id] = entry
        if rec.status == "PRESENT":
            entry["present_days"] += 1
        else:
            entry["absent_days"] += 1

    student_rows = []
    for entry in stats.values():
        recorded = entry["present_days"] + entry["absent_days"]
        pct = round((entry["present_days"] / recorded) * 100.0, 2) if recorded > 0 else 0.0
        entry["recorded_days"] = recorded
        entry["percentage"] = pct
        student_rows.append(entry)

    student_rows.sort(key=lambda r: r["roll_number"])

    class_average = (
        round(
            sum(r["percentage"] for r in student_rows) / len(student_rows),
            2,
        )
        if student_rows
        else 0.0
    )

    below_75 = [r for r in student_rows if r["percentage"] < min_thresh]
    below_65 = [r for r in student_rows if r["percentage"] < warn_thresh]
    perfect_100 = [r for r in student_rows if r["percentage"] == 100.0]

    return {
        "start_date": start_date,
        "end_date": end_date,
        "total_conducted_days": total_conducted_days,
        "holidays": holidays,
        "daily_breakdown": daily_breakdown,
        "student_rows": student_rows,
        "class_average": class_average,
        "below_75": below_75,
        "below_65": below_65,
        "perfect_100": perfect_100,
        "min_threshold": min_thresh,
        "warning_threshold": warn_thresh,
    }


def build_monthly_report(year: int, month: int) -> dict:
    """Build monthly attendance report for a given year and month."""
    _, last_day = monthrange(year, month)
    start_date = date(year, month, 1)
    end_date = date(year, month, last_day)
    report = build_period_report(start_date, end_date)
    report["year"] = year
    report["month"] = month
    report["month_name"] = start_date.strftime("%B %Y")
    return report


def build_student_report(
    student_id: int, start_date: date | None = None, end_date: date | None = None
) -> dict | None:
    """Build individual student attendance report across conducted sessions."""
    student = db.session.get(Student, student_id)
    if student is None:
        return None

    sessions = _get_conducted_sessions(start_date, end_date)
    session_ids = [s.id for s in sessions]
    if not session_ids:
        return {
            "student": student,
            "start_date": start_date,
            "end_date": end_date,
            "conducted_days": 0,
            "present_days": 0,
            "absent_days": 0,
            "percentage": 0.0,
            "history": [],
        }

    records = (
        AttendanceRecord.query.join(AttendanceSession)
        .filter(
            AttendanceRecord.student_id == student.id,
            AttendanceRecord.session_id.in_(session_ids),
        )
        .order_by(AttendanceSession.attendance_date.desc())
        .all()
    )

    present_days = sum(1 for r in records if r.status == "PRESENT")
    absent_days = sum(1 for r in records if r.status == "ABSENT")
    conducted_days = present_days + absent_days
    percentage = (
        round((present_days / conducted_days) * 100.0, 2) if conducted_days > 0 else 0.0
    )

    history = [
        {
            "date": r.session.attendance_date,
            "status": r.status,
            "session_id": r.session_id,
            "notes": r.session.notes,
        }
        for r in records
    ]

    return {
        "student": student,
        "start_date": start_date,
        "end_date": end_date,
        "conducted_days": conducted_days,
        "present_days": present_days,
        "absent_days": absent_days,
        "percentage": percentage,
        "history": history,
    }


# ---------------------------------------------------------------------------
# Excel Export Helpers
# ---------------------------------------------------------------------------

_NAVY_FILL = PatternFill(start_color="0F294A", end_color="0F294A", fill_type="solid")
_SUBHEADER_FILL = PatternFill(start_color="E8EFF8", end_color="E8EFF8", fill_type="solid")
_ALT_ROW_FILL = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
_ABSENT_FILL = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
_PRESENT_FILL = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")

_HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
_TITLE_FONT = Font(name="Calibri", size=15, bold=True, color="0F294A")
_META_LABEL_FONT = Font(name="Calibri", size=10, bold=True, color="1E293B")
_META_VAL_FONT = Font(name="Calibri", size=10, color="334155")
_BODY_FONT = Font(name="Calibri", size=10, color="0F172A")
_ABSENT_FONT = Font(name="Calibri", size=10, bold=True, color="991B1B")
_PRESENT_FONT = Font(name="Calibri", size=10, bold=True, color="166534")

_THIN_BORDER = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)


def _write_excel_header_block(ws, report_title: str, period_label: str, summary_items: list[tuple[str, str]]) -> int:
    """Write ClassTrack metadata block at the top of an Excel worksheet and return next row."""
    settings = get_settings_dict()
    total_enrolled = Student.query.count()
    ws["A1"] = f"ClassTrack — {report_title}"
    ws["A1"].font = _TITLE_FONT

    meta_rows = [
        ("College:", settings.get("institution_name", "")),
        (
            "Class:",
            f"{settings.get('year_of_study', '')} | {settings.get('department', '')} | Section {settings.get('section', '')}",
        ),
        ("Academic Year:", settings.get("academic_year", "")),
        ("Total Students:", str(total_enrolled)),
        ("Reporting Period:", period_label),
        ("Generated On:", datetime.now().strftime("%Y-%m-%d %H:%M")),
    ] + summary_items

    row_idx = 3
    for label, val in meta_rows:
        ws.cell(row=row_idx, column=1, value=label).font = _META_LABEL_FONT
        ws.cell(row=row_idx, column=2, value=val).font = _META_VAL_FONT
        row_idx += 1

    return row_idx + 1


def _autosize_worksheet(ws, min_width: int = 12, max_width: int = 44) -> None:
    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        longest = max((len(str(cell.value or "")) for cell in col), default=min_width)
        ws.column_dimensions[col_letter].width = max(min_width, min(longest + 4, max_width))


def _workbook_to_bytes(wb: Workbook) -> BytesIO:
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def export_daily_excel(target_date: date) -> tuple[BytesIO, str]:
    """Generate formatted Excel report for a single day's attendance."""
    report = build_daily_report(target_date)
    wb = Workbook()
    ws = wb.active
    ws.title = "Daily Attendance"

    summary = [
        ("Total Active Students:", str(report["total_students"])),
        ("Present Count:", str(report["present_count"])),
        ("Absent Count:", str(report["absent_count"])),
        ("Attendance Percentage:", f"{report['attendance_percentage']:.2f}%"),
    ]
    start_row = _write_excel_header_block(
        ws, "Daily Attendance Report", target_date.strftime("%d %b %Y (%Y-%m-%d)"), summary
    )

    headers = ["S.No", "Roll Number", "Student Name", "Status"]
    for col_idx, text in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=col_idx, value=text)
        cell.font = _HEADER_FONT
        cell.fill = _NAVY_FILL
        cell.border = _THIN_BORDER
        cell.alignment = Alignment(horizontal="center" if col_idx != 3 else "left", vertical="center")

    ws.freeze_panes = f"A{start_row + 1}"

    for idx, row in enumerate(report["rows"], start=1):
        r = start_row + idx
        vals = [idx, row["roll_number"], row["full_name"], row["status"]]
        for col_idx, val in enumerate(vals, start=1):
            c = ws.cell(row=r, column=col_idx, value=val)
            c.border = _THIN_BORDER
            c.font = _BODY_FONT
            if idx % 2 == 0:
                c.fill = _ALT_ROW_FILL
            if col_idx == 1:
                c.alignment = Alignment(horizontal="center")
            elif col_idx == 4:
                c.alignment = Alignment(horizontal="center")
                if val == "ABSENT":
                    c.fill = _ABSENT_FILL
                    c.font = _ABSENT_FONT
                else:
                    c.fill = _PRESENT_FILL
                    c.font = _PRESENT_FONT

    _autosize_worksheet(ws)
    filename = f"ClassTrack_Daily_{target_date.isoformat()}.xlsx"
    return _workbook_to_bytes(wb), filename


def export_period_excel(report: dict, title: str, period_label: str, filename: str) -> tuple[BytesIO, str]:
    """Generate formatted Excel report for weekly or monthly attendance."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Student Summary"

    summary = [
        ("Conducted Class Days:", str(report["total_conducted_days"])),
        ("Class Average:", f"{report['class_average']:.2f}%"),
        ("Students Below 75%:", str(len(report["below_75"]))),
        ("Students Below 65%:", str(len(report["below_65"]))),
        ("100% Attendance:", str(len(report["perfect_100"]))),
    ]
    start_row = _write_excel_header_block(ws, title, period_label, summary)

    headers = ["S.No", "Roll Number", "Student Name", "Present Days", "Absent Days", "Conducted Days", "Attendance %"]
    for col_idx, text in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=col_idx, value=text)
        cell.font = _HEADER_FONT
        cell.fill = _NAVY_FILL
        cell.border = _THIN_BORDER
        cell.alignment = Alignment(horizontal="center" if col_idx != 3 else "left", vertical="center")

    ws.freeze_panes = f"A{start_row + 1}"

    for idx, row in enumerate(report["student_rows"], start=1):
        r = start_row + idx
        vals = [
            idx,
            row["roll_number"],
            row["full_name"],
            row["present_days"],
            row["absent_days"],
            row["recorded_days"],
            f"{row['percentage']:.2f}%",
        ]
        for col_idx, val in enumerate(vals, start=1):
            c = ws.cell(row=r, column=col_idx, value=val)
            c.border = _THIN_BORDER
            c.font = _BODY_FONT
            if idx % 2 == 0:
                c.fill = _ALT_ROW_FILL
            if col_idx in (1, 4, 5, 6, 7):
                c.alignment = Alignment(horizontal="center")
            if col_idx == 7 and row["percentage"] < report["min_threshold"]:
                c.fill = _ABSENT_FILL
                c.font = _ABSENT_FONT

    _autosize_worksheet(ws)

    # Sheet 2: Daily Breakdown
    ws2 = wb.create_sheet("Daily Breakdown")
    d_headers = ["Date", "Total Students", "Present", "Absent", "Attendance %"]
    for col_idx, text in enumerate(d_headers, start=1):
        cell = ws2.cell(row=1, column=col_idx, value=text)
        cell.font = _HEADER_FONT
        cell.fill = _NAVY_FILL
        cell.border = _THIN_BORDER
        cell.alignment = Alignment(horizontal="center")
    for idx, d in enumerate(report["daily_breakdown"], start=2):
        vals = [
            d["date"].strftime("%Y-%m-%d"),
            d["total_students"],
            d["present_count"],
            d["absent_count"],
            f"{d['percentage']:.2f}%",
        ]
        for col_idx, val in enumerate(vals, start=1):
            c = ws2.cell(row=idx, column=col_idx, value=val)
            c.border = _THIN_BORDER
            c.font = _BODY_FONT
            c.alignment = Alignment(horizontal="center")
    _autosize_worksheet(ws2)

    return _workbook_to_bytes(wb), filename


def export_student_excel(student_report: dict) -> tuple[BytesIO, str]:
    """Generate Excel report for an individual student."""
    st = student_report["student"]
    wb = Workbook()
    ws = wb.active
    ws.title = "Student Report"

    period_label = "All Conducted Sessions"
    if student_report["start_date"] or student_report["end_date"]:
        s_txt = student_report["start_date"].isoformat() if student_report["start_date"] else "Beginning"
        e_txt = student_report["end_date"].isoformat() if student_report["end_date"] else "Latest"
        period_label = f"{s_txt} to {e_txt}"

    summary = [
        ("Roll Number:", st.roll_number),
        ("Student Name:", st.full_name),
        ("Status:", st.status_label),
        ("Conducted Days:", str(student_report["conducted_days"])),
        ("Present Days:", str(student_report["present_days"])),
        ("Absent Days:", str(student_report["absent_days"])),
        ("Attendance %:", f"{student_report['percentage']:.2f}%"),
    ]
    start_row = _write_excel_header_block(
        ws, "Individual Student Attendance Report", period_label, summary
    )

    headers = ["S.No", "Date", "Status", "Session Notes"]
    for col_idx, text in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=col_idx, value=text)
        cell.font = _HEADER_FONT
        cell.fill = _NAVY_FILL
        cell.border = _THIN_BORDER
        cell.alignment = Alignment(horizontal="center" if col_idx != 4 else "left")

    for idx, item in enumerate(student_report["history"], start=1):
        r = start_row + idx
        vals = [idx, item["date"].strftime("%Y-%m-%d"), item["status"], item["notes"] or ""]
        for col_idx, val in enumerate(vals, start=1):
            c = ws.cell(row=r, column=col_idx, value=val)
            c.border = _THIN_BORDER
            c.font = _BODY_FONT
            if col_idx in (1, 2, 3):
                c.alignment = Alignment(horizontal="center")
            if col_idx == 3:
                if val == "ABSENT":
                    c.fill = _ABSENT_FILL
                    c.font = _ABSENT_FONT
                else:
                    c.fill = _PRESENT_FILL
                    c.font = _PRESENT_FONT

    _autosize_worksheet(ws)
    filename = f"ClassTrack_Student_{st.roll_number}.xlsx"
    return _workbook_to_bytes(wb), filename


def export_complete_history_excel() -> tuple[BytesIO, str]:
    """Export complete attendance history (sessions summary + student summary + date matrix)."""
    sessions = _get_conducted_sessions()
    wb = Workbook()

    # Sheet 1: Sessions Summary
    ws1 = wb.active
    ws1.title = "Sessions Summary"
    start_row = _write_excel_header_block(
        ws1,
        "Complete Attendance History",
        "All Conducted Sessions",
        [("Conducted Sessions:", str(len(sessions)))],
    )
    s_headers = ["Date", "Total Students", "Present", "Absent", "Attendance %", "Notes"]
    for col_idx, text in enumerate(s_headers, start=1):
        c = ws1.cell(row=start_row, column=col_idx, value=text)
        c.font = _HEADER_FONT
        c.fill = _NAVY_FILL
        c.border = _THIN_BORDER
    for idx, s in enumerate(sessions, start=1):
        r = start_row + idx
        vals = [
            s.attendance_date.strftime("%Y-%m-%d"),
            s.total_students,
            s.present_count,
            s.absent_count,
            f"{s.attendance_percentage:.2f}%",
            s.notes or "",
        ]
        for col_idx, val in enumerate(vals, start=1):
            c = ws1.cell(row=r, column=col_idx, value=val)
            c.border = _THIN_BORDER
            c.font = _BODY_FONT
    _autosize_worksheet(ws1)

    # Sheet 2: Overall Student Summary
    ws2 = wb.create_sheet("Student Totals")
    overall = build_period_report(date(1900, 1, 1), date(2100, 12, 31))
    st_headers = ["Roll Number", "Student Name", "Status", "Present", "Absent", "Conducted", "Percentage"]
    for col_idx, text in enumerate(st_headers, start=1):
        c = ws2.cell(row=1, column=col_idx, value=text)
        c.font = _HEADER_FONT
        c.fill = _NAVY_FILL
        c.border = _THIN_BORDER
    for idx, row in enumerate(overall["student_rows"], start=2):
        vals = [
            row["roll_number"],
            row["full_name"],
            "Active" if row["is_active"] else "Inactive",
            row["present_days"],
            row["absent_days"],
            row["recorded_days"],
            f"{row['percentage']:.2f}%",
        ]
        for col_idx, val in enumerate(vals, start=1):
            c = ws2.cell(row=idx, column=col_idx, value=val)
            c.border = _THIN_BORDER
            c.font = _BODY_FONT
    _autosize_worksheet(ws2)

    # Sheet 3: Date-wise Attendance Matrix (P/A)
    ws3 = wb.create_sheet("Attendance Matrix")
    date_cols = [s.attendance_date for s in sessions]
    m_headers = ["Roll Number", "Student Name"] + [d.strftime("%Y-%m-%d") for d in date_cols]
    for col_idx, text in enumerate(m_headers, start=1):
        c = ws3.cell(row=1, column=col_idx, value=text)
        c.font = _HEADER_FONT
        c.fill = _NAVY_FILL
        c.border = _THIN_BORDER

    if sessions:
        records = (
            AttendanceRecord.query.options(joinedload(AttendanceRecord.student))
            .filter(AttendanceRecord.session_id.in_([s.id for s in sessions]))
            .all()
        )
        session_date_by_id = {s.id: s.attendance_date for s in sessions}
        matrix: dict[str, dict] = {}
        for rec in records:
            st = rec.student
            roll = st.roll_number if st else (rec.student_roll_snapshot or str(rec.student_id))
            name = st.full_name if st else (rec.student_name_snapshot or "")
            if roll not in matrix:
                matrix[roll] = {"name": name, "dates": {}}
            d = session_date_by_id.get(rec.session_id)
            if d:
                matrix[roll]["dates"][d] = "P" if rec.status == "PRESENT" else "A"

        for row_idx, roll in enumerate(sorted(matrix.keys()), start=2):
            ws3.cell(row=row_idx, column=1, value=roll).border = _THIN_BORDER
            ws3.cell(row=row_idx, column=2, value=matrix[roll]["name"]).border = _THIN_BORDER
            for c_offset, d in enumerate(date_cols, start=3):
                code = matrix[roll]["dates"].get(d, "-")
                cell = ws3.cell(row=row_idx, column=c_offset, value=code)
                cell.border = _THIN_BORDER
                cell.alignment = Alignment(horizontal="center")
                if code == "A":
                    cell.fill = _ABSENT_FILL
                    cell.font = _ABSENT_FONT
                elif code == "P":
                    cell.fill = _PRESENT_FILL
                    cell.font = _PRESENT_FONT

    _autosize_worksheet(ws3, min_width=10)
    filename = f"ClassTrack_Complete_History_{date.today().isoformat()}.xlsx"
    return _workbook_to_bytes(wb), filename


# ---------------------------------------------------------------------------
# PDF Export Helpers (ReportLab)
# ---------------------------------------------------------------------------

_PDF_NAVY = colors.HexColor("#0F294A")
_PDF_LIGHT_BLUE = colors.HexColor("#E8EFF8")
_PDF_ALT_ROW = colors.HexColor("#F8FAFC")
_PDF_RED_BG = colors.HexColor("#FEE2E2")
_PDF_RED_TXT = colors.HexColor("#991B1B")
_PDF_GREEN_TXT = colors.HexColor("#166534")
_PDF_BORDER = colors.HexColor("#CBD5E1")


def _pdf_header_elements(title: str, period_label: str, summary_lines: list[tuple[str, str]]):
    settings = get_settings_dict()
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "CTTitle",
        parent=styles["Heading1"],
        fontSize=16,
        textColor=colors.white,
        spaceAfter=2,
    )
    sub_style = ParagraphStyle(
        "CTSub",
        parent=styles["Normal"],
        fontSize=9.5,
        textColor=colors.HexColor("#DCE8F8"),
    )

    total_enrolled = Student.query.count()
    banner_data = [
        [
            Paragraph(f"<b>ClassTrack</b> — {title}", title_style),
        ],
        [
            Paragraph(
                f"{settings.get('institution_name', '')} &nbsp;|&nbsp; "
                f"{settings.get('year_of_study', '')} - {settings.get('department', '')} "
                f"(Section {settings.get('section', '')})",
                sub_style,
            )
        ],
        [
            Paragraph(
                f"Academic Year: {settings.get('academic_year', '')} &nbsp;|&nbsp; Total Students: {total_enrolled}",
                sub_style,
            )
        ],
    ]
    banner = Table(banner_data, colWidths=[7.1 * inch])
    banner.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _PDF_NAVY),
                ("LEFTPADDING", (0, 0), (-1, -1), 14),
                ("RIGHTPADDING", (0, 0), (-1, -1), 14),
                ("TOPPADDING", (0, 0), (0, 0), 10),
                ("BOTTOMPADDING", (0, -1), (0, -1), 10),
            ]
        )
    )

    meta_rows = [
        ["Reporting Period:", period_label, "Generated On:", datetime.now().strftime("%d %b %Y, %H:%M")]
    ]
    for i in range(0, len(summary_lines), 2):
        k1, v1 = summary_lines[i]
        if i + 1 < len(summary_lines):
            k2, v2 = summary_lines[i + 1]
        else:
            k2, v2 = "", ""
        meta_rows.append([k1, v1, k2, v2])

    meta_table = Table(meta_rows, colWidths=[1.45 * inch, 2.1 * inch, 1.45 * inch, 2.1 * inch])
    meta_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _PDF_LIGHT_BLUE),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#0F172A")),
                ("GRID", (0, 0), (-1, -1), 0.4, _PDF_BORDER),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    return [banner, Spacer(1, 10), meta_table, Spacer(1, 12)]


def _draw_page_footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#64748B"))
    canvas.drawString(
        0.65 * inch,
        0.4 * inch,
        "ClassTrack — Smart Attendance. Simple Management.",
    )
    canvas.drawRightString(
        doc.pagesize[0] - 0.65 * inch,
        0.4 * inch,
        f"Page {doc.page}",
    )
    canvas.restoreState()


def export_daily_pdf(target_date: date) -> tuple[BytesIO, str]:
    """Generate formatted PDF for daily attendance."""
    report = build_daily_report(target_date)
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=0.6 * inch,
        rightMargin=0.6 * inch,
        topMargin=0.55 * inch,
        bottomMargin=0.65 * inch,
    )

    summary = [
        ("Total Students:", str(report["total_students"])),
        ("Present:", str(report["present_count"])),
        ("Absent:", str(report["absent_count"])),
        ("Attendance %:", f"{report['attendance_percentage']:.2f}%"),
    ]
    elements = _pdf_header_elements(
        "Daily Attendance Report", target_date.strftime("%d %b %Y (%Y-%m-%d)"), summary
    )

    table_data = [["#", "Roll Number", "Student Name", "Status"]]
    style_cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), _PDF_NAVY),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.4, _PDF_BORDER),
        ("ALIGN", (0, 0), (0, -1), "CENTER"),
        ("ALIGN", (3, 0), (3, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]

    for idx, row in enumerate(report["rows"], start=1):
        table_data.append([str(idx), row["roll_number"], row["full_name"], row["status"]])
        if idx % 2 == 0:
            style_cmds.append(("BACKGROUND", (0, idx), (-1, idx), _PDF_ALT_ROW))
        if row["status"] == "ABSENT":
            style_cmds.append(("BACKGROUND", (3, idx), (3, idx), _PDF_RED_BG))
            style_cmds.append(("TEXTCOLOR", (3, idx), (3, idx), _PDF_RED_TXT))
            style_cmds.append(("FONTNAME", (3, idx), (3, idx), "Helvetica-Bold"))
        else:
            style_cmds.append(("TEXTCOLOR", (3, idx), (3, idx), _PDF_GREEN_TXT))
            style_cmds.append(("FONTNAME", (3, idx), (3, idx), "Helvetica-Bold"))

    tbl = Table(table_data, colWidths=[0.45 * inch, 1.45 * inch, 4.1 * inch, 1.1 * inch], repeatRows=1)
    tbl.setStyle(TableStyle(style_cmds))
    elements.append(tbl)

    doc.build(elements, onFirstPage=_draw_page_footer, onLaterPages=_draw_page_footer)
    buf.seek(0)
    return buf, f"ClassTrack_Daily_{target_date.isoformat()}.pdf"


def export_period_pdf(report: dict, title: str, period_label: str, filename: str) -> tuple[BytesIO, str]:
    """Generate formatted PDF for weekly or monthly attendance report."""
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=0.6 * inch,
        rightMargin=0.6 * inch,
        topMargin=0.55 * inch,
        bottomMargin=0.65 * inch,
    )

    summary = [
        ("Conducted Days:", str(report["total_conducted_days"])),
        ("Class Average:", f"{report['class_average']:.2f}%"),
        ("Below 75%:", str(len(report["below_75"]))),
        ("100% Attendance:", str(len(report["perfect_100"]))),
    ]
    elements = _pdf_header_elements(title, period_label, summary)

    table_data = [["#", "Roll Number", "Student Name", "Present", "Absent", "Percentage"]]
    style_cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), _PDF_NAVY),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("GRID", (0, 0), (-1, -1), 0.4, _PDF_BORDER),
        ("ALIGN", (0, 0), (0, -1), "CENTER"),
        ("ALIGN", (3, 0), (5, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 4.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
    ]

    for idx, row in enumerate(report["student_rows"], start=1):
        table_data.append(
            [
                str(idx),
                row["roll_number"],
                row["full_name"],
                str(row["present_days"]),
                str(row["absent_days"]),
                f"{row['percentage']:.2f}%",
            ]
        )
        if idx % 2 == 0:
            style_cmds.append(("BACKGROUND", (0, idx), (-1, idx), _PDF_ALT_ROW))
        if row["percentage"] < report["min_threshold"]:
            style_cmds.append(("BACKGROUND", (5, idx), (5, idx), _PDF_RED_BG))
            style_cmds.append(("TEXTCOLOR", (5, idx), (5, idx), _PDF_RED_TXT))
            style_cmds.append(("FONTNAME", (5, idx), (5, idx), "Helvetica-Bold"))

    tbl = Table(
        table_data,
        colWidths=[0.4 * inch, 1.3 * inch, 3.25 * inch, 0.7 * inch, 0.7 * inch, 0.75 * inch],
        repeatRows=1,
    )
    tbl.setStyle(TableStyle(style_cmds))
    elements.append(tbl)

    doc.build(elements, onFirstPage=_draw_page_footer, onLaterPages=_draw_page_footer)
    buf.seek(0)
    return buf, filename


def export_student_pdf(student_report: dict) -> tuple[BytesIO, str]:
    """Generate formatted PDF for an individual student attendance report."""
    st = student_report["student"]
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=0.6 * inch,
        rightMargin=0.6 * inch,
        topMargin=0.55 * inch,
        bottomMargin=0.65 * inch,
    )

    period_label = "All Conducted Sessions"
    if student_report["start_date"] or student_report["end_date"]:
        s_txt = student_report["start_date"].isoformat() if student_report["start_date"] else "Start"
        e_txt = student_report["end_date"].isoformat() if student_report["end_date"] else "Latest"
        period_label = f"{s_txt} to {e_txt}"

    summary = [
        ("Student:", f"{st.roll_number} — {st.full_name}"),
        ("Status:", st.status_label),
        ("Conducted Days:", str(student_report["conducted_days"])),
        ("Present / Absent:", f"{student_report['present_days']} / {student_report['absent_days']}"),
        ("Attendance %:", f"{student_report['percentage']:.2f}%"),
    ]
    elements = _pdf_header_elements(
        "Individual Student Attendance Report", period_label, summary
    )

    table_data = [["#", "Date", "Status", "Session Notes"]]
    style_cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), _PDF_NAVY),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.4, _PDF_BORDER),
        ("ALIGN", (0, 0), (2, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]

    for idx, item in enumerate(student_report["history"], start=1):
        table_data.append(
            [str(idx), item["date"].strftime("%Y-%m-%d"), item["status"], item["notes"] or "—"]
        )
        if item["status"] == "ABSENT":
            style_cmds.append(("BACKGROUND", (2, idx), (2, idx), _PDF_RED_BG))
            style_cmds.append(("TEXTCOLOR", (2, idx), (2, idx), _PDF_RED_TXT))
            style_cmds.append(("FONTNAME", (2, idx), (2, idx), "Helvetica-Bold"))
        else:
            style_cmds.append(("TEXTCOLOR", (2, idx), (2, idx), _PDF_GREEN_TXT))
            style_cmds.append(("FONTNAME", (2, idx), (2, idx), "Helvetica-Bold"))

    tbl = Table(table_data, colWidths=[0.45 * inch, 1.3 * inch, 1.15 * inch, 4.2 * inch], repeatRows=1)
    tbl.setStyle(TableStyle(style_cmds))
    elements.append(tbl)

    doc.build(elements, onFirstPage=_draw_page_footer, onLaterPages=_draw_page_footer)
    buf.seek(0)
    return buf, f"ClassTrack_Student_{st.roll_number}.pdf"

"""Automated test suite covering all 14+ required ClassTrack scenarios."""

from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
import sys

import openpyxl
import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import create_app
from config import Config, TestingConfig
from extensions import db
from models import AttendanceRecord, AttendanceSession, AuditLog, Holiday, Student, User
from seed_data import INITIAL_STUDENTS
from services.attendance_service import DuplicateSessionError, save_attendance_session
from services.backup_service import create_backup_file, validate_sqlite_backup
from services.report_service import (
    build_monthly_report,
    build_period_report,
    build_student_report,
    export_period_excel,
    export_period_pdf,
)


def _make_file_backed_config(tmp_path: Path):
    db_file = tmp_path / "test_classtrack.db"

    class FileTestConfig(Config):
        TESTING = True
        WTF_CSRF_ENABLED = False
        SEED_INITIAL_STUDENTS = False
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_file.as_posix()}"
        SECRET_KEY = "test-secret"
        INSTANCE_DIR = str(tmp_path / "instance")
        EXPORTS_DIR = str(tmp_path / "exports")
        BACKUPS_DIR = str(tmp_path / "backups")

    return FileTestConfig


@pytest.fixture()
def app():
    application = create_app(TestingConfig)
    with application.app_context():
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


def _create_admin(username: str = "monitor", password: str = "Monitor@123") -> User:
    user = User(username=username, full_name="Class Monitor", role="Class Monitor (Admin)")
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    return user


def _seed_75_students() -> list[Student]:
    students = []
    for i in range(1, 76):
        s = Student(
            roll_number=f"24TEST{i:03d}",
            full_name=f"Student {i:03d}",
            is_active=True,
        )
        db.session.add(s)
        students.append(s)
    db.session.commit()
    return students


def test_auth_setup_login_and_route_protection(client, app):
    # Unauthenticated access redirects to login/setup
    res = client.get("/dashboard", follow_redirects=False)
    assert res.status_code == 302

    # Initial setup creates admin account
    res = client.post(
        "/setup",
        data={
            "full_name": "Test Monitor",
            "username": "admin_monitor",
            "password": "StrongPassword123",
            "confirm_password": "StrongPassword123",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Dashboard" in res.data

    # Logout via POST
    res = client.post("/logout", follow_redirects=True)
    assert res.status_code == 200
    assert b"Sign In" in res.data

    # Wrong password rejected
    res = client.post(
        "/login",
        data={"username": "admin_monitor", "password": "WrongPassword"},
    )
    assert res.status_code == 401

    # Correct login succeeds
    res = client.post(
        "/login",
        data={"username": "admin_monitor", "password": "StrongPassword123"},
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Dashboard" in res.data


def test_absentees_only_75_students_duplicate_prevention_edit_and_reports(app, client):
    with app.app_context():
        admin = _create_admin()
        students = _seed_75_students()
        assert Student.query.count() == 75

        # Scenarios 2, 3, 4, 5: Select 4 students (12, 24, 38, 51) absent -> 71 present (94.67%)
        absent_indices = [11, 23, 37, 50]  # 0-based for students 12, 24, 38, 51
        absent_ids = [students[idx].id for idx in absent_indices]
        target_day = date(2026, 10, 5)

        session, was_updated, _ = save_attendance_session(
            target_date=target_day,
            absent_student_ids=absent_ids,
            user=admin,
            notes="Morning session",
            allow_update=False,
        )
        assert was_updated is False
        assert session.total_students == 75
        assert session.absent_count == 4
        assert session.present_count == 71
        assert session.attendance_percentage == 94.67

        # Verify all 75 records are stored accurately
        records = AttendanceRecord.query.filter_by(session_id=session.id).all()
        assert len(records) == 75
        present_recs = [r for r in records if r.status == "PRESENT"]
        absent_recs = [r for r in records if r.status == "ABSENT"]
        assert len(present_recs) == 71
        assert len(absent_recs) == 4
        assert {r.student_id for r in absent_recs} == set(absent_ids)

        # Scenarios 6 & 7: Attempt duplicate attendance for the same date
        with pytest.raises(DuplicateSessionError):
            save_attendance_session(
                target_date=target_day,
                absent_student_ids=[],
                user=admin,
                allow_update=False,
            )
        assert AttendanceSession.query.filter_by(attendance_date=target_day).count() == 1

        # Add a second session and a holiday in the same month/week
        day2 = date(2026, 10, 6)
        save_attendance_session(
            target_date=day2,
            absent_student_ids=[],  # 100% present
            user=admin,
            allow_update=False,
        )
        db.session.add(
            Holiday(
                holiday_date=date(2026, 10, 7),
                title="Public Holiday",
                holiday_type="HOLIDAY",
                created_by=admin.id,
            )
        )
        db.session.commit()

        # Check monthly report before correction:
        # Student 12 had 1 Absent (Oct 5) and 1 Present (Oct 6) => 50.00%
        monthly_before = build_monthly_report(2026, 10)
        assert monthly_before["total_conducted_days"] == 2
        row_12_before = next(
            r for r in monthly_before["student_rows"] if r["student_id"] == students[11].id
        )
        assert row_12_before["present_days"] == 1
        assert row_12_before["absent_days"] == 1
        assert row_12_before["percentage"] == 50.0

        # Scenarios 8 & 9: Edit previously saved attendance (mark Student 12 PRESENT instead)
        updated_absent_ids = [students[idx].id for idx in [23, 37, 50]]
        session_edited, was_updated, changes = save_attendance_session(
            target_date=target_day,
            absent_student_ids=updated_absent_ids,
            user=admin,
            reason="Student 12 attended afternoon makeup",
            allow_update=True,
        )
        assert was_updated is True
        assert session_edited.present_count == 72
        assert session_edited.absent_count == 3
        assert len(changes) == 1
        assert changes[0]["roll_number"] == students[11].roll_number
        assert changes[0]["old_status"] == "ABSENT"
        assert changes[0]["new_status"] == "PRESENT"

        # Audit log recorded the correction
        update_log = AuditLog.query.filter_by(
            action="SESSION_UPDATED", target_date=target_day
        ).first()
        assert update_log is not None
        assert "makeup" in update_log.reason

        # Verify monthly percentage updates accurately (Student 12 now 2/2 = 100.00%)
        monthly_after = build_monthly_report(2026, 10)
        row_12_after = next(
            r for r in monthly_after["student_rows"] if r["student_id"] == students[11].id
        )
        assert row_12_after["present_days"] == 2
        assert row_12_after["absent_days"] == 0
        assert row_12_after["percentage"] == 100.0

        # Scenario 10: Weekly report excludes holiday and unrecorded days
        weekly = build_period_report(date(2026, 10, 5), date(2026, 10, 11))
        assert weekly["total_conducted_days"] == 2
        assert len(weekly["holidays"]) == 1
        assert len(weekly["student_rows"]) == 75

        # Scenario 11: Monthly Excel export
        xlsx_buf, xlsx_name = export_period_excel(
            monthly_after, "Monthly Attendance Report", "October 2026", "oct.xlsx"
        )
        assert xlsx_name == "oct.xlsx"
        wb = openpyxl.load_workbook(xlsx_buf)
        assert "Student Summary" in wb.sheetnames
        assert "Daily Breakdown" in wb.sheetnames
        ws = wb["Student Summary"]
        values_flat = [
            cell.value for row in ws.iter_rows(values_only=False) for cell in row
        ]
        assert "24TEST001" in values_flat

        # Scenario 12: Monthly PDF export
        pdf_buf, pdf_name = export_period_pdf(
            monthly_after, "Monthly Attendance Report", "October 2026", "oct.pdf"
        )
        assert pdf_name == "oct.pdf"
        pdf_bytes = pdf_buf.read()
        assert pdf_bytes.startswith(b"%PDF-")
        assert len(pdf_bytes) > 1500


def test_persistence_across_restart_and_student_deactivation(tmp_path):
    # Scenarios 13 & 14: Persistence across app restart + deactivation preserves history
    cfg = _make_file_backed_config(tmp_path)
    app1 = create_app(cfg)

    with app1.app_context():
        admin = _create_admin()
        students = _seed_75_students()
        d1 = date(2026, 11, 2)
        save_attendance_session(
            target_date=d1,
            absent_student_ids=[students[0].id],
            user=admin,
            allow_update=False,
        )
        # Deactivate student 0 (who was absent on Nov 2)
        students[0].is_active = False
        db.session.commit()

        # Next day attendance should only include the 74 active students
        d2 = date(2026, 11, 3)
        sess2, _, _ = save_attendance_session(
            target_date=d2,
            absent_student_ids=[],
            user=admin,
            allow_update=False,
        )
        assert sess2.total_students == 74
        assert sess2.present_count == 74

        # Verify backup creation & validation
        backup_path = create_backup_file()
        validate_sqlite_backup(backup_path)
        db.session.remove()
        db.engine.dispose()

    # Simulate full application restart with a fresh Flask app instance on same DB
    app2 = create_app(cfg)
    with app2.app_context():
        assert AttendanceSession.query.count() == 2
        deactivated = Student.query.filter_by(roll_number="24TEST001").first()
        assert deactivated is not None
        assert deactivated.is_active is False

        # Historical attendance for deactivated student is still intact
        st_report = build_student_report(deactivated.id)
        assert st_report is not None
        assert st_report["conducted_days"] == 1
        assert st_report["absent_days"] == 1
        assert st_report["percentage"] == 0.0

        monthly = build_monthly_report(2026, 11)
        assert monthly["total_conducted_days"] == 2
        assert any(r["roll_number"] == "24TEST001" for r in monthly["student_rows"])

        db.session.remove()
        db.engine.dispose()


def test_real_roster_seed_has_all_72_students(tmp_path):
    """Verify default SEED_INITIAL_STUDENTS seeds all 72 provided class students."""
    db_file = tmp_path / "real_seed_check.db"

    class SeedCheckConfig(Config):
        TESTING = True
        SEED_INITIAL_STUDENTS = True
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_file.as_posix()}"
        INSTANCE_DIR = str(tmp_path / "instance")
        EXPORTS_DIR = str(tmp_path / "exports")
        BACKUPS_DIR = str(tmp_path / "backups")

    app = create_app(SeedCheckConfig)
    with app.app_context():
        assert len(INITIAL_STUDENTS) == 72
        assert Student.query.count() == 72
        first = Student.query.filter_by(roll_number="24A31A4401").first()
        last = Student.query.filter_by(roll_number="25A35A4406").first()
        assert first is not None and first.full_name == "ALLA PAVITHRA"
        assert last is not None and last.full_name == "SURAMPUDI VINAY KUMAR"
        db.session.remove()
        db.engine.dispose()


def _login_client(client, username="monitor", password="Monitor@123"):
    with client.application.app_context():
        if User.query.filter_by(username=username).first() is None:
            _create_admin(username=username, password=password)
    return client.post(
        "/login",
        data={"username": username, "password": password},
        follow_redirects=True,
    )


def test_http_students_crud_import_export_and_attendance_routes(app, client):
    _login_client(client)

    # Add student + duplicate roll rejection
    res = client.post(
        "/students/add",
        data={"roll_number": "24A999", "full_name": "Alpha Test", "is_active": "1"},
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"24A999" in res.data

    res_dup = client.post(
        "/students/add",
        data={"roll_number": "24a999", "full_name": "Duplicate", "is_active": "1"},
        follow_redirects=True,
    )
    assert b"already belongs to" in res_dup.data

    # Import CSV students
    csv_payload = BytesIO(b"Roll Number,Full Name,Status\n24A998,Beta Test,Active\n24A999,Dup Skip,Active\n")
    res_imp = client.post(
        "/students/import",
        data={"file": (csv_payload, "students.csv")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"1 student(s) added" in res_imp.data

    # Export students CSV & Excel
    assert client.get("/students/export/csv").status_code == 200
    assert client.get("/students/export/excel").status_code == 200

    with app.app_context():
        s_alpha = Student.query.filter_by(roll_number="24A999").first()
        s_beta = Student.query.filter_by(roll_number="24A998").first()
        assert s_alpha is not None and s_beta is not None
        alpha_id, beta_id = s_alpha.id, s_beta.id

    # Mark attendance via HTTP POST (absentees-only: only Beta absent)
    today_str = date.today().isoformat()
    res_att = client.post(
        "/attendance/save",
        data={
            "attendance_date": today_str,
            "mode": "create",
            "absent_ids": [str(beta_id)],
            "notes": "HTTP integration test",
        },
        follow_redirects=True,
    )
    assert res_att.status_code == 200
    assert b"Present 1, Absent 1" in res_att.data

    # Duplicate create attempt via HTTP POST must be blocked
    res_dup_att = client.post(
        "/attendance/save",
        data={"attendance_date": today_str, "mode": "create"},
        follow_redirects=True,
    )
    assert b"already been recorded" in res_dup_att.data

    # Deleting a student with saved attendance records must be blocked
    res_del = client.post(f"/students/{beta_id}/delete", follow_redirects=True)
    assert b"Cannot permanently delete" in res_del.data

    # Dashboard, History, Reports, Exports, Analytics, Settings pages render cleanly
    assert client.get("/dashboard").status_code == 200
    assert client.get("/history?preset=today").status_code == 200
    assert client.get("/reports?tab=daily").status_code == 200
    assert client.get("/reports?tab=weekly").status_code == 200
    assert client.get("/reports?tab=monthly").status_code == 200
    assert client.get(f"/reports?tab=student&student_id={alpha_id}").status_code == 200
    assert client.get(f"/reports/export/daily/excel?date={today_str}").status_code == 200
    assert client.get(f"/reports/export/daily/pdf?date={today_str}").status_code == 200
    assert client.get(f"/reports/export/student/{alpha_id}/excel").status_code == 200
    assert client.get(f"/reports/export/student/{alpha_id}/pdf").status_code == 200
    assert client.get("/reports/export/history/excel").status_code == 200
    assert client.get("/analytics").status_code == 200
    assert client.get("/settings/").status_code == 200


def test_holiday_conflict_and_backup_restore_endpoints(tmp_path):
    cfg = _make_file_backed_config(tmp_path)
    app = create_app(cfg)
    client = app.test_client()
    _login_client(client)

    with app.app_context():
        _seed_75_students()

    # Add holiday via settings
    holiday_day = "2026-12-25"
    res_h = client.post(
        "/settings/holidays/add",
        data={
            "holiday_date": holiday_day,
            "title": "Christmas",
            "holiday_type": "HOLIDAY",
        },
        follow_redirects=True,
    )
    assert b"Christmas" in res_h.data

    # Attempting to save attendance on holiday is blocked
    res_att = client.post(
        "/attendance/save",
        data={"attendance_date": holiday_day, "mode": "create"},
        follow_redirects=True,
    )
    assert b"marked as" in res_att.data

    # Download backup .db and restore it cleanly
    res_bak = client.get("/settings/backup/download")
    assert res_bak.status_code == 200
    bak_bytes = res_bak.data
    assert bak_bytes.startswith(b"SQLite format 3\x00")

    res_rst = client.post(
        "/settings/backup/restore",
        data={"backup_file": (BytesIO(bak_bytes), "backup.db")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert res_rst.status_code == 200
    assert b"Database restored successfully" in res_rst.data

    # Reject invalid restore file
    res_bad = client.post(
        "/settings/backup/restore",
        data={"backup_file": (BytesIO(b"not a db"), "fake.db")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"Restore aborted" in res_bad.data

    with app.app_context():
        db.session.remove()
        db.engine.dispose()


def test_updated_college_and_class_metadata_across_pages_and_exports(tmp_path):
    """Verify updated Pragati Engineering College & 2026-2027 details across UI and exports."""
    db_file = tmp_path / "meta_check.db"

    class MetaCheckConfig(Config):
        TESTING = True
        WTF_CSRF_ENABLED = False
        SEED_INITIAL_STUDENTS = True
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_file.as_posix()}"
        INSTANCE_DIR = str(tmp_path / "instance")
        EXPORTS_DIR = str(tmp_path / "exports")
        BACKUPS_DIR = str(tmp_path / "backups")

    app = create_app(MetaCheckConfig)
    client = app.test_client()

    # Setup page displays college & class metadata
    setup_html = client.get("/setup").data.decode("utf-8")
    assert "Pragati Engineering College" in setup_html
    assert "3rd B.Tech" in setup_html
    assert "CSE (Data Science)" in setup_html
    assert "Section III-A" in setup_html
    assert "2026–2027" in setup_html

    _login_client(client)
    # Logout to verify login page metadata too
    client.post("/logout")
    login_html = client.get("/login").data.decode("utf-8")
    assert "Pragati Engineering College" in login_html
    assert "3rd B.Tech" in login_html
    assert "CSE (Data Science)" in login_html
    assert "Section III-A" in login_html
    assert "2026–2027" in login_html
    assert "72 Students" in login_html

    _login_client(client)

    for path in (
        "/dashboard",
        "/students",
        "/attendance",
        "/reports?tab=daily",
        "/reports?tab=weekly",
        "/reports?tab=monthly",
    ):
        html = client.get(path).data.decode("utf-8")
        assert "Pragati Engineering College" in html
        assert "3rd B.Tech" in html
        assert "CSE (Data Science)" in html
        assert "III-A" in html
        assert "2026–2027" in html
        assert "72" in html

    # Save 1 session so Excel and PDF exports have full data and check metadata inside Excel & PDF
    today_str = date.today().isoformat()
    client.post(
        "/attendance/save",
        data={"attendance_date": today_str, "mode": "create"},
    )
    xlsx_res = client.get(f"/reports/export/daily/excel?date={today_str}")
    assert xlsx_res.status_code == 200
    wb = openpyxl.load_workbook(BytesIO(xlsx_res.data))
    ws = wb["Daily Attendance"]
    flat_vals = [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]
    joined = " | ".join(flat_vals)
    assert "Pragati Engineering College" in joined
    assert "3rd B.Tech" in joined
    assert "CSE (Data Science)" in joined
    assert "III-A" in joined
    assert "2026–2027" in joined
    assert "72" in joined

    pdf_res = client.get(f"/reports/export/daily/pdf?date={today_str}")
    assert pdf_res.status_code == 200
    assert pdf_res.data.startswith(b"%PDF-")

    with app.app_context():
        db.session.remove()
        db.engine.dispose()


def test_bulk_attendance_input_ui_and_72_student_5_absent_workflow(tmp_path):
    """Verify Bulk Attendance Input UI in create/edit modes and 5-absent / 67-present save + edit audit."""
    db_file = tmp_path / "bulk_check.db"

    class BulkCheckConfig(Config):
        TESTING = True
        WTF_CSRF_ENABLED = False
        SEED_INITIAL_STUDENTS = True
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_file.as_posix()}"
        INSTANCE_DIR = str(tmp_path / "instance")
        EXPORTS_DIR = str(tmp_path / "exports")
        BACKUPS_DIR = str(tmp_path / "backups")

    app = create_app(BulkCheckConfig)
    client = app.test_client()
    _login_client(client)

    target_day = "2026-12-18"

    # Create mode renders Bulk Attendance Input section, placeholder, Apply button, and Preview
    create_html = client.get(f"/attendance?date={target_day}").data.decode("utf-8")
    assert "Bulk Attendance Input" in create_html
    assert "Paste absent students' roll numbers here, one per line..." in create_html
    assert "Apply Absentees List" in create_html
    assert "Total Students" in create_html
    assert "Present Students" in create_html
    assert "Absent Students" in create_html
    assert "Unrecognized Roll Numbers" in create_html
    assert "Save Attendance" in create_html

    # Select 5 absent students out of 72 -> 67 present
    with app.app_context():
        target_rolls = [
            "24A31A4403",
            "24A31A4415",
            "24A31A4432",
            "24A31A4458",
            "25A35A4404",
        ]
        absent_students = Student.query.filter(Student.roll_number.in_(target_rolls)).all()
        assert len(absent_students) == 5
        absent_ids = [str(s.id) for s in absent_students]

    res_save = client.post(
        "/attendance/save",
        data={
            "attendance_date": target_day,
            "mode": "create",
            "absent_ids": absent_ids,
        },
        follow_redirects=True,
    )
    assert res_save.status_code == 200
    assert b"Present 67, Absent 5" in res_save.data

    # Duplicate create attempt on same date is blocked
    res_dup = client.post(
        "/attendance/save",
        data={"attendance_date": target_day, "mode": "create"},
        follow_redirects=True,
    )
    assert b"already been recorded" in res_dup.data

    # Edit mode retains Bulk Attendance Input + Reason for Correction + Update Attendance
    edit_html = client.get(f"/attendance?date={target_day}").data.decode("utf-8")
    assert "Bulk Attendance Input" in edit_html
    assert "Apply Absentees List" in edit_html
    assert "Reason for Correction" in edit_html
    assert "Update Attendance" in edit_html

    # Apply a corrected list (e.g. 4 absentees -> 68 present) with Reason for Correction
    res_edit = client.post(
        "/attendance/save",
        data={
            "attendance_date": target_day,
            "mode": "edit",
            "absent_ids": absent_ids[:4],
            "reason": "Updated via bulk absentees list",
        },
        follow_redirects=True,
    )
    assert res_edit.status_code == 200
    assert b"Present 68, Absent 4" in res_edit.data

    with app.app_context():
        log = AuditLog.query.filter_by(action="SESSION_UPDATED").first()
        assert log is not None
        assert log.reason == "Updated via bulk absentees list"
        db.session.remove()
        db.engine.dispose()


def test_short_roll_number_mapping_present_absent_modes_duplicates_and_invalid(tmp_path):
    """Verify 1-66 & LE-01..LE-06 recognition, PRESENT/ABSENT modes, duplicates, invalid tokens, and 72-student preview."""
    from services.roll_parser import expand_short_roll_number

    assert expand_short_roll_number("1") == "24A31A4401"
    assert expand_short_roll_number("15") == "24A31A4415"
    assert expand_short_roll_number("38") == "24A31A4438"
    assert expand_short_roll_number("66") == "24A31A4466"
    assert expand_short_roll_number("LE-01") == "25A35A4401"
    assert expand_short_roll_number("le-03") == "25A35A4403"
    assert expand_short_roll_number("Le-06") == "25A35A4406"
    assert expand_short_roll_number("0") is None
    assert expand_short_roll_number("67") is None
    assert expand_short_roll_number("LE-07") is None

    db_file = tmp_path / "short_roll_check.db"

    class ShortRollConfig(Config):
        TESTING = True
        WTF_CSRF_ENABLED = False
        SEED_INITIAL_STUDENTS = True
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_file.as_posix()}"
        INSTANCE_DIR = str(tmp_path / "instance")
        EXPORTS_DIR = str(tmp_path / "exports")
        BACKUPS_DIR = str(tmp_path / "backups")

    app = create_app(ShortRollConfig)
    client = app.test_client()
    _login_client(client)

    # Exact structured PRESENT mode input from user specification
    sample_input = """Date: 18-12-2026

Mode: PRESENT

Roll numbers:
1, 2, 4, 5, 6, 7, 8, 11, 13, 15, 16, 17, 18, 19, 23, 24, 26, 27, 31, 35, 44, 51, 54, 59, 38, 41, 46, 47, 49, 53, 55, LE-01, LE-02, LE-03"""

    res_present = client.post(
        "/attendance/parse-bulk",
        json={"text": sample_input, "mode": "ABSENT", "date": "2026-12-18"},
    )
    assert res_present.status_code == 200
    data_p = res_present.get_json()
    assert data_p["mode"] == "PRESENT"
    assert data_p["parsed_date"] == "2026-12-18"
    assert data_p["total_students"] == 72
    assert data_p["present_count"] == 34
    assert data_p["absent_count"] == 38
    assert len(data_p["preview_rows"]) == 72
    assert data_p["invalid_tokens"] == []
    assert data_p["duplicate_tokens"] == []

    # Verify specific mapped statuses in preview_rows
    status_by_roll = {r["roll_number"]: r["status"] for r in data_p["preview_rows"]}
    assert status_by_roll["24A31A4401"] == "PRESENT"
    assert status_by_roll["24A31A4403"] == "ABSENT"
    assert status_by_roll["25A35A4401"] == "PRESENT"
    assert status_by_roll["25A35A4406"] == "ABSENT"

    # ABSENT mode with lowercase LE, mixed separators, duplicates, and invalid codes
    absent_input = "15, 15\nle-02 LE-02 24A31A4415\n67 LE-07 INVALID99"
    res_absent = client.post(
        "/attendance/parse-bulk",
        json={"text": absent_input, "mode": "ABSENT", "date": "2026-12-18"},
    )
    assert res_absent.status_code == 200
    data_a = res_absent.get_json()
    assert data_a["mode"] == "ABSENT"
    assert data_a["total_students"] == 72
    assert data_a["absent_count"] == 2  # 24A31A4415 and 25A35A4402
    assert data_a["present_count"] == 70
    assert set(data_a["invalid_tokens"]) == {"67", "LE-07", "INVALID99"}
    assert len(data_a["duplicate_tokens"]) == 3

    # Verify database student count remains strictly 72 (no new students created)
    with app.app_context():
        assert Student.query.count() == 72
        db.session.remove()
        db.engine.dispose()


def test_production_health_check_security_and_postgres_url_normalization(app, client, monkeypatch):
    """Verify /health, route privacy without login, and Render config helpers."""
    from config import _normalize_database_url, _resolve_secure_cookies

    # Health check returns 200 without leaking private student/user info
    res_health = client.get("/health")
    assert res_health.status_code == 200
    payload = res_health.get_json()
    assert payload == {"status": "ok", "database": "connected", "service": "ClassTrack"}

    # Seed user and student, then confirm unauthenticated routes expose zero student data
    with app.app_context():
        _create_admin()
        db.session.add(Student(roll_number="24A31A4401", full_name="ALLA PAVITHRA", is_active=True))
        db.session.commit()

    for protected in (
        "/dashboard",
        "/students",
        "/attendance",
        "/history",
        "/reports",
        "/analytics",
        "/settings",
        "/settings/backup/download",
    ):
        resp = client.get(protected, follow_redirects=False)
        assert resp.status_code in (302, 401)
        assert b"ALLA PAVITHRA" not in resp.data
        assert b"24A31A4401" not in resp.data

    login_page = client.get("/login")
    assert login_page.status_code == 200
    assert b"ALLA PAVITHRA" not in login_page.data
    assert b"password_hash" not in login_page.data

    # Render postgres:// URL normalization
    assert (
        _normalize_database_url("postgres://u:p@db.render.com/classtrack", ROOT_DIR)
        == "postgresql://u:p@db.render.com/classtrack"
    )

    # Production cookie security auto-enables under RENDER=true
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("CLASSTRACK_SECURE_COOKIES", raising=False)
    assert _resolve_secure_cookies() is True


def _build_temp_sqlite_source(tmp_path: Path) -> Path:
    """Create an isolated temporary SQLite source DB with realistic records (never touches real DB)."""
    src_db = tmp_path / "source_classtrack.db"

    class SrcConfig(Config):
        TESTING = True
        SEED_INITIAL_STUDENTS = True
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{src_db.as_posix()}"
        INSTANCE_DIR = str(tmp_path / "src_instance")
        EXPORTS_DIR = str(tmp_path / "src_exports")
        BACKUPS_DIR = str(tmp_path / "src_backups")

    src_app = create_app(SrcConfig)
    with src_app.app_context():
        admin = _create_admin(username="src_monitor", password="Password123!")
        students = Student.query.order_by(Student.id.asc()).all()
        save_attendance_session(
            target_date=date(2026, 12, 10),
            absent_student_ids=[students[0].id, students[1].id],
            user=admin,
            notes="Day 1",
        )
        db.session.add(
            Holiday(
                holiday_date=date(2026, 12, 11),
                title="Test Holiday",
                holiday_type="HOLIDAY",
                created_by=admin.id,
            )
        )
        db.session.commit()
        db.session.remove()
        db.engine.dispose()
    return src_db


def test_migration_preserves_matching_72_students_and_migrates_remaining_data(tmp_path):
    """Matching 72 target students are preserved untouched while users/sessions/records/holidays/audit migrate."""
    from models import AppSetting
    from scripts.migrate_sqlite_to_postgres import migrate

    src_db = _build_temp_sqlite_source(tmp_path)
    tgt_db = tmp_path / "target_match.db"
    tgt_url = f"sqlite:///{tgt_db.as_posix()}"

    class TgtInitConfig(Config):
        TESTING = True
        SEED_INITIAL_STUDENTS = True
        SQLALCHEMY_DATABASE_URI = tgt_url
        INSTANCE_DIR = str(tmp_path / "tgt_instance")
        EXPORTS_DIR = str(tmp_path / "tgt_exports")
        BACKUPS_DIR = str(tmp_path / "tgt_backups")

    tgt_app = create_app(TgtInitConfig)
    with tgt_app.app_context():
        # Record original created_at of target student #1 and customize an app_setting
        original_ts = db.session.get(Student, 1).created_at
        setting_row = db.session.get(AppSetting, "class_name")
        setting_row.value = "Custom Preserved Target Setting"
        db.session.commit()
        assert Student.query.count() == 72
        assert User.query.count() == 0
        db.session.remove()
        db.engine.dispose()

    summary = migrate(src_db, tgt_url, _allow_non_pg_for_test=True)
    assert summary == {
        "users": 1,
        "students": 72,
        "attendance_sessions": 1,
        "attendance_records": 72,
        "holidays": 1,
        "audit_logs": 1,
    }

    # Verify original target student timestamp and app_setting were preserved untouched
    verify_app = create_app(TgtInitConfig)
    with verify_app.app_context():
        assert db.session.get(Student, 1).created_at == original_ts
        assert db.session.get(AppSetting, "class_name").value == "Custom Preserved Target Setting"
        db.session.remove()
        db.engine.dispose()


def test_migration_aborts_on_mismatched_or_extra_missing_students(tmp_path):
    """Any student mismatch or count difference must abort without migrating any data."""
    from scripts.migrate_sqlite_to_postgres import migrate

    src_db = _build_temp_sqlite_source(tmp_path)
    tgt_db = tmp_path / "target_mismatch.db"
    tgt_url = f"sqlite:///{tgt_db.as_posix()}"

    class TgtMismatchConfig(Config):
        TESTING = True
        SEED_INITIAL_STUDENTS = True
        SQLALCHEMY_DATABASE_URI = tgt_url
        INSTANCE_DIR = str(tmp_path / "mm_instance")
        EXPORTS_DIR = str(tmp_path / "mm_exports")
        BACKUPS_DIR = str(tmp_path / "mm_backups")

    tgt_app = create_app(TgtMismatchConfig)
    with tgt_app.app_context():
        st = db.session.get(Student, 1)
        st.full_name = "TAMPERED NAME"
        db.session.commit()
        db.session.remove()
        db.engine.dispose()

    with pytest.raises(RuntimeError, match="Student record mismatch"):
        migrate(src_db, tgt_url, _allow_non_pg_for_test=True)

    # Confirm nothing migrated
    with tgt_app.app_context():
        assert User.query.count() == 0
        assert AttendanceSession.query.count() == 0
        assert AttendanceRecord.query.count() == 0

        # Restore name, then test extra student (73 vs 72)
        db.session.get(Student, 1).full_name = "ALLA PAVITHRA"
        db.session.add(Student(roll_number="25A35A4499", full_name="EXTRA STUDENT", is_active=True))
        db.session.commit()
        db.session.remove()
        db.engine.dispose()

    with pytest.raises(RuntimeError, match="Student count mismatch"):
        migrate(src_db, tgt_url, _allow_non_pg_for_test=True)

    with tgt_app.app_context():
        assert User.query.count() == 0
        assert AttendanceSession.query.count() == 0
        db.session.remove()
        db.engine.dispose()


def test_migration_aborts_on_non_empty_protected_tables_and_rejects_force_flag(tmp_path):
    """Non-empty users/sessions/holidays/audit_logs abort; --force CLI flag is disabled."""
    import subprocess
    from scripts.migrate_sqlite_to_postgres import migrate

    src_db = _build_temp_sqlite_source(tmp_path)
    tgt_db = tmp_path / "target_nonempty.db"
    tgt_url = f"sqlite:///{tgt_db.as_posix()}"

    class TgtNonEmptyConfig(Config):
        TESTING = True
        SEED_INITIAL_STUDENTS = True
        SQLALCHEMY_DATABASE_URI = tgt_url
        INSTANCE_DIR = str(tmp_path / "ne_instance")
        EXPORTS_DIR = str(tmp_path / "ne_exports")
        BACKUPS_DIR = str(tmp_path / "ne_backups")

    tgt_app = create_app(TgtNonEmptyConfig)
    with tgt_app.app_context():
        _create_admin(username="existing_user", password="Password123!")
        db.session.remove()
        db.engine.dispose()

    with pytest.raises(RuntimeError, match="protected table"):
        migrate(src_db, tgt_url, _allow_non_pg_for_test=True)

    with tgt_app.app_context():
        assert User.query.count() == 1
        assert AttendanceSession.query.count() == 0
        db.session.remove()
        db.engine.dispose()

    # Verify --force is rejected by CLI parser
    proc = subprocess.run(
        [sys.executable, str(ROOT_DIR / "scripts" / "migrate_sqlite_to_postgres.py"), "--force"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2
    assert "unrecognized arguments: --force" in proc.stderr


def test_migration_rolls_back_all_changes_on_mid_migration_error(tmp_path):
    """A failure during attendance_records insertion must roll back users and sessions atomically."""
    import sqlite3
    from scripts.migrate_sqlite_to_postgres import migrate

    src_db = _build_temp_sqlite_source(tmp_path)
    # Corrupt source attendance_records with a broken session_id FK (bypassing SQLite FK temporarily)
    conn = sqlite3.connect(src_db)
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("UPDATE attendance_records SET session_id = 99999 WHERE id = 1")
    conn.commit()
    conn.close()

    tgt_db = tmp_path / "target_rollback.db"
    tgt_url = f"sqlite:///{tgt_db.as_posix()}"

    class TgtRollbackConfig(Config):
        TESTING = True
        SEED_INITIAL_STUDENTS = True
        SQLALCHEMY_DATABASE_URI = tgt_url
        INSTANCE_DIR = str(tmp_path / "rb_instance")
        EXPORTS_DIR = str(tmp_path / "rb_exports")
        BACKUPS_DIR = str(tmp_path / "rb_backups")

    tgt_app = create_app(TgtRollbackConfig)
    with tgt_app.app_context():
        db.session.remove()
        db.engine.dispose()

    with pytest.raises(Exception):
        migrate(src_db, tgt_url, _allow_non_pg_for_test=True)

    # Confirm users and attendance_sessions were rolled back cleanly to 0
    with tgt_app.app_context():
        assert User.query.count() == 0
        assert AttendanceSession.query.count() == 0
        assert AttendanceRecord.query.count() == 0
        assert Holiday.query.count() == 0
        assert AuditLog.query.count() == 0
        db.session.remove()
        db.engine.dispose()


def test_delete_attendance_session_and_audit_log(app, client):
    """Deleting a marked session removes its records, logs SESSION_DELETED, and allows re-marking."""
    _login_client(client)

    with app.app_context():
        students = _seed_75_students()
        absent_id = students[0].id

    target_day = date(2026, 12, 10)
    target_str = target_day.isoformat()

    # Mark attendance
    res_create = client.post(
        "/attendance/save",
        data={
            "attendance_date": target_str,
            "mode": "create",
            "absent_ids": [str(absent_id)],
            "notes": "Marked by mistake",
        },
        follow_redirects=True,
    )
    assert res_create.status_code == 200

    with app.app_context():
        session = AttendanceSession.query.filter_by(attendance_date=target_day).first()
        assert session is not None
        session_id = session.id
        assert AttendanceRecord.query.filter_by(session_id=session_id).count() == 75

    # Delete buttons render on Mark Attendance (edit mode), History, and Session Detail
    res_edit_page = client.get(f"/attendance?date={target_str}")
    assert res_edit_page.status_code == 200
    assert f"/history/{session_id}/delete".encode() in res_edit_page.data

    res_detail_page = client.get(f"/history/{session_id}")
    assert res_detail_page.status_code == 200
    assert f"/history/{session_id}/delete".encode() in res_detail_page.data

    res_history_page = client.get("/history")
    assert res_history_page.status_code == 200
    assert f"/history/{session_id}/delete".encode() in res_history_page.data

    # Delete from Mark Attendance page with next=mark redirects back to create mode
    res_del = client.post(
        f"/history/{session_id}/delete",
        data={"reason": "Wrong date selected", "next": "mark"},
        follow_redirects=True,
    )
    assert res_del.status_code == 200
    assert b"Deleted attendance for 10 Dec 2026" in res_del.data
    assert b"New Attendance Session" in res_del.data

    with app.app_context():
        assert AttendanceSession.query.filter_by(attendance_date=target_day).first() is None
        assert AttendanceRecord.query.filter_by(session_id=session_id).count() == 0
        del_log = AuditLog.query.filter_by(
            action="SESSION_DELETED", target_date=target_day
        ).first()
        assert del_log is not None
        assert del_log.reason == "Wrong date selected"

    # History page renders the Deleted audit entry
    res_history_after = client.get("/history")
    assert res_history_after.status_code == 200
    assert b"Deleted" in res_history_after.data
    assert b"Wrong date selected" in res_history_after.data

    # Deleting a non-existent session handles cleanly
    res_missing = client.post("/history/999999/delete", follow_redirects=True)
    assert res_missing.status_code == 200
    assert b"Attendance session not found" in res_missing.data

    # Date can be re-marked after deletion and session detail shows the prior deletion log
    res_remark = client.post(
        "/attendance/save",
        data={"attendance_date": target_str, "mode": "create", "absent_ids": []},
        follow_redirects=True,
    )
    assert res_remark.status_code == 200
    assert b"Present 75, Absent 0" in res_remark.data
    assert b"SESSION_DELETED" in res_remark.data

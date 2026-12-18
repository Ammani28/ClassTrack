"""
Safe migration utility to copy existing local SQLite data
(users, missing settings, students if empty, attendance sessions/records, holidays, audit logs)
into a target Render PostgreSQL database without modifying or deleting existing records.

Usage:
    python scripts/migrate_sqlite_to_postgres.py
"""

import argparse
from datetime import date, datetime
import os
from pathlib import Path
import sqlite3
import sys

from sqlalchemy import text

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import create_app
from config import Config
from extensions import db
from models import (
    AppSetting,
    AttendanceRecord,
    AttendanceSession,
    AuditLog,
    Holiday,
    Student,
    User,
)


def _normalize_pg_url(raw: str) -> str:
    if raw.startswith("postgres://"):
        return raw.replace("postgres://", "postgresql://", 1)
    return raw


def _parse_d(val) -> date | None:
    if val is None or isinstance(val, date):
        return val
    return date.fromisoformat(str(val)[:10])


def _parse_dt(val) -> datetime | None:
    if val is None or isinstance(val, datetime):
        return val
    return datetime.fromisoformat(str(val))


def _verify_target_safety(src: sqlite3.Connection) -> bool:
    """
    Verify target database state before any writes.

    - Aborts if users, attendance_sessions, attendance_records, holidays, or audit_logs
      already contain any records.
    - If students is non-empty, verifies an exact 1:1 match of (id, roll_number, full_name,
      is_active) against SQLite. Returns True if matching students should be preserved
      untouched, or False if students is empty and should be migrated.
    """
    non_empty = {
        "users": User.query.count(),
        "attendance_sessions": AttendanceSession.query.count(),
        "attendance_records": AttendanceRecord.query.count(),
        "holidays": Holiday.query.count(),
        "audit_logs": AuditLog.query.count(),
    }
    populated = {table: count for table, count in non_empty.items() if count > 0}
    if populated:
        raise RuntimeError(
            f"Target database already contains records in protected table(s): {populated}. "
            "Aborting migration without modifying target data."
        )

    sqlite_students = [
        (r["id"], r["roll_number"], r["full_name"], bool(r["is_active"]))
        for r in src.execute(
            "SELECT id, roll_number, full_name, is_active FROM students ORDER BY id"
        )
    ]
    target_students = [
        (s.id, s.roll_number, s.full_name, bool(s.is_active))
        for s in Student.query.order_by(Student.id.asc()).all()
    ]

    if not target_students:
        return False

    if len(target_students) != len(sqlite_students):
        raise RuntimeError(
            f"Student count mismatch: target has {len(target_students)} student(s), "
            f"SQLite has {len(sqlite_students)} student(s). Aborting migration."
        )

    for sq_row, tg_row in zip(sqlite_students, target_students):
        if sq_row != tg_row:
            raise RuntimeError(
                f"Student record mismatch detected: SQLite={sq_row} vs Target={tg_row}. "
                "Aborting migration without modifying target data."
            )

    return True


def migrate(
    sqlite_path: Path, target_url: str, *, _allow_non_pg_for_test: bool = False
) -> dict[str, int]:
    """Migrate SQLite data into target PostgreSQL inside a single atomic transaction."""
    if not sqlite_path.exists():
        raise FileNotFoundError(f"Source SQLite database not found: {sqlite_path}")
    if not _allow_non_pg_for_test and not target_url.startswith("postgresql://"):
        raise ValueError("Target DATABASE_URL must be a PostgreSQL connection string.")

    class PgMigrateConfig(Config):
        SQLALCHEMY_DATABASE_URI = target_url
        SEED_INITIAL_STUDENTS = False

    pg_app = create_app(PgMigrateConfig)
    with pg_app.app_context():
        src = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
        src.row_factory = sqlite3.Row
        try:
            preserve_existing_students = _verify_target_safety(src)

            try:
                # 1. Users
                for r in src.execute("SELECT * FROM users ORDER BY id"):
                    db.session.add(
                        User(
                            id=r["id"],
                            username=r["username"],
                            full_name=r["full_name"],
                            password_hash=r["password_hash"],
                            role=r["role"],
                            is_active_account=bool(r["is_active"]),
                            created_at=_parse_dt(r["created_at"]),
                            last_login_at=_parse_dt(r["last_login_at"]),
                        )
                    )

                # 2. AppSettings (preserve existing target settings; add only missing keys)
                for r in src.execute("SELECT * FROM app_settings"):
                    if db.session.get(AppSetting, r["key"]) is None:
                        db.session.add(
                            AppSetting(
                                key=r["key"],
                                value=r["value"],
                                updated_at=_parse_dt(r["updated_at"]),
                            )
                        )

                # 3. Students (only insert if target students table was empty)
                if not preserve_existing_students:
                    for r in src.execute("SELECT * FROM students ORDER BY id"):
                        db.session.add(
                            Student(
                                id=r["id"],
                                roll_number=r["roll_number"],
                                full_name=r["full_name"],
                                is_active=bool(r["is_active"]),
                                created_at=_parse_dt(r["created_at"]),
                                updated_at=_parse_dt(r["updated_at"]),
                            )
                        )

                # Flush users/students before dependent tables
                db.session.flush()

                # 4. AttendanceSessions
                for r in src.execute("SELECT * FROM attendance_sessions ORDER BY id"):
                    db.session.add(
                        AttendanceSession(
                            id=r["id"],
                            attendance_date=_parse_d(r["attendance_date"]),
                            total_students=r["total_students"],
                            present_count=r["present_count"],
                            absent_count=r["absent_count"],
                            notes=r["notes"],
                            created_by=r["created_by"],
                            updated_by=r["updated_by"],
                            created_at=_parse_dt(r["created_at"]),
                            updated_at=_parse_dt(r["updated_at"]),
                        )
                    )

                db.session.flush()

                # 5. AttendanceRecords
                for r in src.execute("SELECT * FROM attendance_records ORDER BY id"):
                    db.session.add(
                        AttendanceRecord(
                            id=r["id"],
                            session_id=r["session_id"],
                            student_id=r["student_id"],
                            status=r["status"],
                            student_roll_snapshot=r["student_roll_snapshot"],
                            student_name_snapshot=r["student_name_snapshot"],
                        )
                    )

                # 6. Holidays
                for r in src.execute("SELECT * FROM holidays ORDER BY id"):
                    db.session.add(
                        Holiday(
                            id=r["id"],
                            holiday_date=_parse_d(r["holiday_date"]),
                            title=r["title"],
                            holiday_type=r["holiday_type"],
                            reason=r["reason"],
                            created_by=r["created_by"],
                            created_at=_parse_dt(r["created_at"]),
                        )
                    )

                # 7. AuditLogs
                for r in src.execute("SELECT * FROM audit_logs ORDER BY id"):
                    db.session.add(
                        AuditLog(
                            id=r["id"],
                            user_id=r["user_id"],
                            username_snapshot=r["username_snapshot"],
                            action=r["action"],
                            entity_type=r["entity_type"],
                            entity_id=r["entity_id"],
                            target_date=_parse_d(r["target_date"]),
                            details=r["details"],
                            reason=r["reason"],
                            created_at=_parse_dt(r["created_at"]),
                        )
                    )

                db.session.flush()

                # Reset PostgreSQL sequences to max(id) inside the same transaction
                if db.engine.dialect.name == "postgresql":
                    for table in (
                        "users",
                        "students",
                        "attendance_sessions",
                        "attendance_records",
                        "holidays",
                        "audit_logs",
                    ):
                        db.session.execute(
                            text(
                                f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                                f"COALESCE((SELECT MAX(id) FROM {table}), 1), true)"
                            )
                        )

                db.session.commit()
            except Exception:
                db.session.rollback()
                raise

            summary = {
                "users": User.query.count(),
                "students": Student.query.count(),
                "attendance_sessions": AttendanceSession.query.count(),
                "attendance_records": AttendanceRecord.query.count(),
                "holidays": Holiday.query.count(),
                "audit_logs": AuditLog.query.count(),
            }
            print("Migration complete:", summary)
            return summary
        finally:
            src.close()
            db.session.remove()
            db.engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Safely migrate local SQLite ClassTrack database to Render PostgreSQL."
    )
    parser.add_argument(
        "--sqlite-path",
        default=str(ROOT_DIR / "instance" / "classtrack.db"),
        help="Path to local SQLite database file.",
    )
    args = parser.parse_args()

    raw_db_url = os.environ.get("DATABASE_URL")
    if not raw_db_url:
        print("Error: DATABASE_URL environment variable is required.", file=sys.stderr)
        sys.exit(1)

    migrate(Path(args.sqlite_path), _normalize_pg_url(raw_db_url))

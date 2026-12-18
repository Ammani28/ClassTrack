"""
Idempotent migration utility to copy existing local SQLite data
(users, settings, 72 students, attendance sessions/records, holidays, audit logs)
into a target Render PostgreSQL database without modifying the source SQLite file.

Usage:
    $env:DATABASE_URL="postgresql://..."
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


def migrate(sqlite_path: Path, target_url: str, force: bool = False) -> None:
    if not sqlite_path.exists():
        raise FileNotFoundError(f"Source SQLite database not found: {sqlite_path}")
    if not target_url.startswith("postgresql://"):
        raise ValueError("Target DATABASE_URL must be a PostgreSQL connection string.")

    # Ensure target schema exists using Flask-SQLAlchemy models
    class PgMigrateConfig(Config):
        SQLALCHEMY_DATABASE_URI = target_url
        SEED_INITIAL_STUDENTS = False

    pg_app = create_app(PgMigrateConfig)
    with pg_app.app_context():
        existing_sessions = AttendanceSession.query.count()
        existing_students = Student.query.count()
        if (existing_sessions > 0 or existing_students > 0) and not force:
            raise RuntimeError(
                f"Target PostgreSQL already contains {existing_students} student(s) and "
                f"{existing_sessions} session(s). Aborting to prevent overwriting data. "
                "Pass --force only if you intentionally want to append/merge into an empty-of-conflicts target."
            )

        src = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
        src.row_factory = sqlite3.Row
        try:
            # 1. Users
            for r in src.execute("SELECT * FROM users ORDER BY id"):
                if db.session.get(User, r["id"]) is None:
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

            # 2. AppSettings
            for r in src.execute("SELECT * FROM app_settings"):
                existing = db.session.get(AppSetting, r["key"])
                if existing is None:
                    db.session.add(
                        AppSetting(
                            key=r["key"],
                            value=r["value"],
                            updated_at=_parse_dt(r["updated_at"]),
                        )
                    )
                else:
                    existing.value = r["value"]

            # 3. Students
            for r in src.execute("SELECT * FROM students ORDER BY id"):
                if db.session.get(Student, r["id"]) is None:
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

            # 4. AttendanceSessions
            for r in src.execute("SELECT * FROM attendance_sessions ORDER BY id"):
                if db.session.get(AttendanceSession, r["id"]) is None:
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

            # 5. AttendanceRecords
            for r in src.execute("SELECT * FROM attendance_records ORDER BY id"):
                if db.session.get(AttendanceRecord, r["id"]) is None:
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
                if db.session.get(Holiday, r["id"]) is None:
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
                if db.session.get(AuditLog, r["id"]) is None:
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

            db.session.commit()

            # Reset PostgreSQL sequences to max(id)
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

            print(
                "Migration complete:",
                {
                    "users": User.query.count(),
                    "students": Student.query.count(),
                    "sessions": AttendanceSession.query.count(),
                    "records": AttendanceRecord.query.count(),
                    "holidays": Holiday.query.count(),
                    "audit_logs": AuditLog.query.count(),
                },
            )
        finally:
            src.close()
            db.session.remove()
            db.engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Migrate local SQLite ClassTrack database to Render PostgreSQL."
    )
    parser.add_argument(
        "--sqlite-path",
        default=str(ROOT_DIR / "instance" / "classtrack.db"),
        help="Path to local SQLite database file.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Allow migrating into a non-empty PostgreSQL database.",
    )
    args = parser.parse_args()

    raw_db_url = os.environ.get("DATABASE_URL")
    if not raw_db_url:
        print("Error: DATABASE_URL environment variable is required.", file=sys.stderr)
        sys.exit(1)

    migrate(Path(args.sqlite_path), _normalize_pg_url(raw_db_url), force=args.force)

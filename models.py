"""SQLAlchemy database models for ClassTrack."""

from datetime import datetime, timezone
from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from extensions import db


def utc_now() -> datetime:
    """Return naive UTC timestamp cleanly without Python 3.13 deprecation warnings."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(UserMixin, db.Model):
    """Class monitor / administrator account."""

    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False, index=True)
    full_name = db.Column(db.String(120), nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(32), nullable=False, default="Class Monitor")
    is_active_account = db.Column("is_active", db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    last_login_at = db.Column(db.DateTime, nullable=True)

    @property
    def is_active(self) -> bool:
        return bool(self.is_active_account)

    def set_password(self, raw_password: str) -> None:
        self.password_hash = generate_password_hash(raw_password)

    def check_password(self, raw_password: str) -> bool:
        return check_password_hash(self.password_hash, raw_password)

    def __repr__(self) -> str:
        return f"<User {self.username}>"


class Student(db.Model):
    """Student enrolled in the class."""

    __tablename__ = "students"

    id = db.Column(db.Integer, primary_key=True)
    roll_number = db.Column(db.String(40), unique=True, nullable=False, index=True)
    full_name = db.Column(db.String(150), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=utc_now, onupdate=utc_now
    )

    attendance_records = db.relationship(
        "AttendanceRecord",
        back_populates="student",
        passive_deletes=True,
        lazy="dynamic",
    )

    @property
    def status_label(self) -> str:
        return "Active" if self.is_active else "Inactive"

    def __repr__(self) -> str:
        return f"<Student {self.roll_number} - {self.full_name}>"


class AttendanceSession(db.Model):
    """Single attendance session for a specific calendar date."""

    __tablename__ = "attendance_sessions"

    id = db.Column(db.Integer, primary_key=True)
    attendance_date = db.Column(db.Date, unique=True, nullable=False, index=True)
    total_students = db.Column(db.Integer, nullable=False)
    present_count = db.Column(db.Integer, nullable=False)
    absent_count = db.Column(db.Integer, nullable=False)
    notes = db.Column(db.String(500), nullable=True)
    created_by = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=utc_now, onupdate=utc_now
    )

    records = db.relationship(
        "AttendanceRecord",
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    creator = db.relationship("User", foreign_keys=[created_by])
    updater = db.relationship("User", foreign_keys=[updated_by])

    @property
    def attendance_percentage(self) -> float:
        if not self.total_students:
            return 0.0
        return round((self.present_count / self.total_students) * 100.0, 2)

    def __repr__(self) -> str:
        return f"<AttendanceSession {self.attendance_date} ({self.present_count}/{self.total_students})>"


class AttendanceRecord(db.Model):
    """Individual student attendance status within a session."""

    __tablename__ = "attendance_records"

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(
        db.Integer,
        db.ForeignKey("attendance_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    student_id = db.Column(
        db.Integer,
        db.ForeignKey("students.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    status = db.Column(db.String(10), nullable=False)
    student_roll_snapshot = db.Column(db.String(40), nullable=True)
    student_name_snapshot = db.Column(db.String(150), nullable=True)

    __table_args__ = (
        db.UniqueConstraint("session_id", "student_id", name="uq_session_student"),
        db.CheckConstraint(
            "status IN ('PRESENT', 'ABSENT')", name="ck_attendance_status"
        ),
    )

    session = db.relationship("AttendanceSession", back_populates="records")
    student = db.relationship("Student", back_populates="attendance_records")

    def __repr__(self) -> str:
        return f"<AttendanceRecord session={self.session_id} student={self.student_id} {self.status}>"


class Holiday(db.Model):
    """Holidays or cancelled class days excluded from conducted working days."""

    __tablename__ = "holidays"

    id = db.Column(db.Integer, primary_key=True)
    holiday_date = db.Column(db.Date, unique=True, nullable=False, index=True)
    title = db.Column(db.String(120), nullable=False)
    holiday_type = db.Column(db.String(20), nullable=False, default="HOLIDAY")
    reason = db.Column(db.String(300), nullable=True)
    created_by = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        db.CheckConstraint(
            "holiday_type IN ('HOLIDAY', 'CANCELLED')", name="ck_holiday_type"
        ),
    )

    def __repr__(self) -> str:
        return f"<Holiday {self.holiday_date} {self.title}>"


class AuditLog(db.Model):
    """Immutable audit log of attendance creations, corrections, and system events."""

    __tablename__ = "audit_logs"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    username_snapshot = db.Column(db.String(80), nullable=True)
    action = db.Column(db.String(64), nullable=False, index=True)
    entity_type = db.Column(db.String(64), nullable=False)
    entity_id = db.Column(db.Integer, nullable=True)
    target_date = db.Column(db.Date, nullable=True, index=True)
    details = db.Column(db.Text, nullable=True)
    reason = db.Column(db.String(300), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now, index=True)

    user = db.relationship("User")

    def __repr__(self) -> str:
        return f"<AuditLog {self.action} {self.entity_type} {self.created_at}>"


class AppSetting(db.Model):
    """Persistent application settings (class metadata, academic year, thresholds)."""

    __tablename__ = "app_settings"

    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.String(500), nullable=False)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=utc_now, onupdate=utc_now
    )

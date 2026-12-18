"""Settings, holidays/cancelled classes, password update, and database backup/restore routes."""

from datetime import datetime
from pathlib import Path

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from flask_login import current_user, login_required
from werkzeug.utils import secure_filename

from extensions import db
from models import AppSetting, AttendanceSession, AuditLog, Holiday
from seed_data import get_settings_dict
from services.attendance_service import log_audit_event
from services.backup_service import (
    BackupValidationError,
    create_backup_file,
    list_backups,
    restore_from_upload,
)

settings_bp = Blueprint("settings", __name__, url_prefix="/settings")


@settings_bp.route("/", methods=["GET"])
@login_required
def index():
    """Render application settings, holidays manager, backup/restore, and audit log."""
    settings = get_settings_dict()
    holidays = Holiday.query.order_by(Holiday.holiday_date.desc()).all()
    backups = list_backups()
    recent_logs = AuditLog.query.order_by(AuditLog.created_at.desc()).limit(30).all()

    return render_template(
        "settings.html",
        settings=settings,
        holidays=holidays,
        backups=backups,
        recent_logs=recent_logs,
    )


@settings_bp.route("/general", methods=["POST"])
@login_required
def update_general():
    """Save class metadata and attendance threshold settings."""
    year_of_study = (request.form.get("year_of_study") or "").strip() or "3rd B.Tech"
    department = (request.form.get("department") or "").strip() or "CSE (Data Science)"
    section = (request.form.get("section") or "").strip() or "III-A"
    class_name = (
        request.form.get("class_name") or ""
    ).strip() or f"{year_of_study} — {department} — Section {section}"
    academic_year = (request.form.get("academic_year") or "").strip() or "2026–2027"
    institution_name = (
        request.form.get("institution_name") or ""
    ).strip() or "Pragati Engineering College"
    min_thresh = (request.form.get("min_attendance_threshold") or "75").strip()
    warn_thresh = (request.form.get("warning_threshold") or "65").strip()

    try:
        min_val = float(min_thresh)
        warn_val = float(warn_thresh)
        if not (0 < warn_val <= min_val <= 100):
            raise ValueError()
    except ValueError:
        flash(
            "Attendance thresholds must be valid percentages (Warning <= Minimum <= 100).",
            "danger",
        )
        return redirect(url_for("settings.index"))

    updates = {
        "institution_name": institution_name,
        "year_of_study": year_of_study,
        "department": department,
        "section": section,
        "class_name": f"{year_of_study} — {department} — Section {section}"
        if (request.form.get("year_of_study") or request.form.get("department") or request.form.get("section"))
        else class_name,
        "academic_year": academic_year,
        "min_attendance_threshold": str(int(min_val) if min_val.is_integer() else min_val),
        "warning_threshold": str(int(warn_val) if warn_val.is_integer() else warn_val),
    }

    for k, v in updates.items():
        row = db.session.get(AppSetting, k)
        if row is None:
            db.session.add(AppSetting(key=k, value=v))
        else:
            row.value = v
    db.session.commit()

    log_audit_event(
        current_user,
        action="SETTINGS_UPDATED",
        entity_type="AppSetting",
        details=updates,
    )
    flash("Class and threshold settings saved.", "success")
    return redirect(url_for("settings.index"))


@settings_bp.route("/password", methods=["POST"])
@login_required
def change_password():
    """Allow the signed-in class monitor to change their password securely."""
    current_pw = request.form.get("current_password") or ""
    new_pw = request.form.get("new_password") or ""
    confirm_pw = request.form.get("confirm_password") or ""

    if not current_user.check_password(current_pw):
        flash("Current password is incorrect.", "danger")
        return redirect(url_for("settings.index"))

    if len(new_pw) < 8:
        flash("New password must be at least 8 characters long.", "danger")
        return redirect(url_for("settings.index"))

    if new_pw != confirm_pw:
        flash("New password and confirmation do not match.", "danger")
        return redirect(url_for("settings.index"))

    current_user.set_password(new_pw)
    db.session.commit()
    log_audit_event(
        current_user,
        action="PASSWORD_CHANGED",
        entity_type="User",
        entity_id=current_user.id,
    )
    flash("Password updated successfully.", "success")
    return redirect(url_for("settings.index"))


@settings_bp.route("/holidays/add", methods=["POST"])
@login_required
def add_holiday():
    """Record a holiday or cancelled class date."""
    raw_date = (request.form.get("holiday_date") or "").strip()
    title = (request.form.get("title") or "").strip()
    holiday_type = (request.form.get("holiday_type") or "HOLIDAY").strip().upper()
    reason = (request.form.get("reason") or "").strip()

    try:
        target_date = datetime.strptime(raw_date, "%Y-%m-%d").date()
    except ValueError:
        flash("Please choose a valid holiday date.", "danger")
        return redirect(url_for("settings.index"))

    if not title:
        flash("Please enter a title/description for the holiday or cancelled class.", "danger")
        return redirect(url_for("settings.index"))

    if holiday_type not in {"HOLIDAY", "CANCELLED"}:
        holiday_type = "HOLIDAY"

    if Holiday.query.filter_by(holiday_date=target_date).first() is not None:
        flash(f"{target_date.isoformat()} is already marked as a holiday/cancelled day.", "warning")
        return redirect(url_for("settings.index"))

    if AttendanceSession.query.filter_by(attendance_date=target_date).first() is not None:
        flash(
            f"Attendance session already exists for {target_date.isoformat()}. "
            "A conducted class day cannot be marked as a holiday.",
            "danger",
        )
        return redirect(url_for("settings.index"))

    holiday = Holiday(
        holiday_date=target_date,
        title=title,
        holiday_type=holiday_type,
        reason=reason or None,
        created_by=current_user.id,
    )
    db.session.add(holiday)
    db.session.commit()

    log_audit_event(
        current_user,
        action="HOLIDAY_ADDED",
        entity_type="Holiday",
        entity_id=holiday.id,
        target_date=target_date,
        details={"title": title, "type": holiday_type},
    )
    flash(f"Added {holiday_type.lower()} for {target_date.strftime('%d %b %Y')}: {title}.", "success")
    return redirect(url_for("settings.index"))


@settings_bp.route("/holidays/<int:holiday_id>/delete", methods=["POST"])
@login_required
def delete_holiday(holiday_id: int):
    """Remove a recorded holiday/cancelled class day."""
    holiday = db.session.get(Holiday, holiday_id)
    if holiday is None:
        flash("Holiday entry not found.", "danger")
        return redirect(url_for("settings.index"))

    h_date = holiday.holiday_date
    h_title = holiday.title
    db.session.delete(holiday)
    db.session.commit()

    log_audit_event(
        current_user,
        action="HOLIDAY_REMOVED",
        entity_type="Holiday",
        entity_id=holiday_id,
        target_date=h_date,
        details={"title": h_title},
    )
    flash(f"Removed holiday on {h_date.strftime('%d %b %Y')} ({h_title}).", "info")
    return redirect(url_for("settings.index"))


@settings_bp.route("/backup/download", methods=["GET"])
@login_required
def download_backup():
    """Create a fresh SQLite backup snapshot and send it for download."""
    try:
        backup_path = create_backup_file()
    except BackupValidationError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("settings.index"))

    log_audit_event(
        current_user,
        action="BACKUP_CREATED",
        entity_type="Database",
        details={"filename": backup_path.name},
    )
    return send_file(
        backup_path,
        as_attachment=True,
        download_name=backup_path.name,
        mimetype="application/x-sqlite3",
    )


@settings_bp.route("/backup/download/<filename>", methods=["GET"])
@login_required
def download_existing_backup(filename: str):
    """Download a previously saved backup snapshot from BACKUPS_DIR."""
    safe_name = secure_filename(filename)
    backups_dir = Path(current_app.config["BACKUPS_DIR"]).resolve()
    candidate = (backups_dir / safe_name).resolve()
    if not candidate.is_file() or candidate.parent != backups_dir or candidate.suffix != ".db":
        flash("Requested backup file was not found.", "danger")
        return redirect(url_for("settings.index"))

    return send_file(
        candidate,
        as_attachment=True,
        download_name=safe_name,
        mimetype="application/x-sqlite3",
    )


@settings_bp.route("/backup/restore", methods=["POST"])
@login_required
def restore_backup():
    """Validate and restore the database from an uploaded .db backup file."""
    uploaded = request.files.get("backup_file")
    if uploaded is None or not uploaded.filename:
        flash("Please select a .db backup file to restore.", "danger")
        return redirect(url_for("settings.index"))

    if not uploaded.filename.lower().endswith(".db"):
        flash("Invalid backup file type. Only .db SQLite backups are accepted.", "danger")
        return redirect(url_for("settings.index"))

    try:
        safety_backup = restore_from_upload(uploaded)
    except BackupValidationError as exc:
        flash(f"Restore aborted: {exc}", "danger")
        return redirect(url_for("settings.index"))
    except Exception as exc:
        flash(f"Unexpected error during restore: {exc}", "danger")
        return redirect(url_for("settings.index"))

    log_audit_event(
        current_user,
        action="BACKUP_RESTORED",
        entity_type="Database",
        details={
            "uploaded_filename": secure_filename(uploaded.filename),
            "safety_backup": safety_backup.name,
        },
    )
    flash(
        f"Database restored successfully! A pre-restore safety backup ({safety_backup.name}) was saved.",
        "success",
    )
    return redirect(url_for("settings.index"))

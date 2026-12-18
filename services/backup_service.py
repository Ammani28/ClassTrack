"""Database backup and safe restore service for ClassTrack."""

from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
import tempfile

from flask import current_app

from extensions import db

REQUIRED_TABLES = {
    "users",
    "students",
    "attendance_sessions",
    "attendance_records",
    "holidays",
    "audit_logs",
}


class BackupValidationError(Exception):
    """Raised when an uploaded backup file fails integrity or schema checks."""


def _get_sqlite_db_path() -> Path:
    uri = current_app.config["SQLALCHEMY_DATABASE_URI"]
    if not uri.startswith("sqlite:///"):
        raise BackupValidationError(
            "Online file backup/restore is only available when using the SQLite database backend. "
            "For PostgreSQL, use pg_dump and pg_restore."
        )
    raw_path = uri.replace("sqlite:///", "", 1)
    if raw_path == ":memory:":
        raise BackupValidationError("Cannot create file backup of an in-memory database.")
    return Path(raw_path)


def create_backup_file(prefix: str = "classtrack_backup") -> Path:
    """Create a consistent SQLite backup snapshot in BACKUPS_DIR."""
    src_path = _get_sqlite_db_path()
    backups_dir = Path(current_app.config["BACKUPS_DIR"])
    backups_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest_path = backups_dir / f"{prefix}_{timestamp}.db"

    with closing(sqlite3.connect(src_path, timeout=10)) as src_conn, closing(
        sqlite3.connect(dest_path, timeout=10)
    ) as dst_conn:
        src_conn.backup(dst_conn)

    return dest_path


def list_backups() -> list[dict]:
    """Return metadata for backup files stored in BACKUPS_DIR."""
    backups_dir = Path(current_app.config["BACKUPS_DIR"])
    if not backups_dir.exists():
        return []
    items = []
    for f in sorted(backups_dir.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True):
        stat = f.stat()
        items.append(
            {
                "filename": f.name,
                "size_kb": round(stat.st_size / 1024, 1),
                "modified_at": datetime.fromtimestamp(stat.st_mtime),
            }
        )
    return items


def validate_sqlite_backup(file_path: Path) -> None:
    """Validate SQLite header, integrity check, and ClassTrack schema tables."""
    if not file_path.exists() or file_path.stat().st_size < 100:
        raise BackupValidationError("Uploaded file is empty or not a valid SQLite database.")

    with open(file_path, "rb") as fh:
        header = fh.read(16)
    if header != b"SQLite format 3\x00":
        raise BackupValidationError("Invalid file format: expected a SQLite 3 database (.db).")

    try:
        conn = sqlite3.connect(f"file:{file_path}?mode=ro", uri=True)
        try:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()
            if not integrity or integrity[0] != "ok":
                raise BackupValidationError("Database integrity check failed on backup file.")
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
            tables = {r[0] for r in rows}
            missing = REQUIRED_TABLES - tables
            if missing:
                raise BackupValidationError(
                    f"Backup is missing required ClassTrack tables: {', '.join(sorted(missing))}."
                )
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        raise BackupValidationError(f"Unreadable database file: {exc}") from exc


def restore_from_upload(file_storage) -> Path:
    """Validate an uploaded .db backup, take a safety snapshot, and restore atomically."""
    target_path = _get_sqlite_db_path()
    backups_dir = Path(current_app.config["BACKUPS_DIR"])
    backups_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        file_storage.save(tmp_path)
        validate_sqlite_backup(tmp_path)

        # Take automatic pre-restore safety snapshot
        safety_backup = create_backup_file(prefix="pre_restore_safety")

        # Close SQLAlchemy connections before replacing database file
        db.session.remove()
        db.engine.dispose()

        with closing(sqlite3.connect(tmp_path, timeout=10)) as src_conn, closing(
            sqlite3.connect(target_path, timeout=10)
        ) as dst_conn:
            src_conn.backup(dst_conn)

        return safety_backup
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

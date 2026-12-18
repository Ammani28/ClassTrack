# ClassTrack — Smart Class Attendance Management System

**Tagline:** *Smart Attendance. Simple Management.*

ClassTrack is a full-stack college class attendance management web application built with **Flask**, **Flask-SQLAlchemy**, **Flask-Login**, **Bootstrap 5**, **Chart.js**, **OpenPyXL/Pandas**, and **ReportLab**. It implements an **absentees-only attendance workflow**, permanent database persistence, audit-logged attendance corrections, holiday exclusions, analytics, Excel/PDF exports, and SQLite backup/restore.

---

## Features

- **Secure Authentication & Initial Setup**: First-run setup creates the class monitor administrator account with hashed passwords (`Werkzeug`), CSRF protection (`Flask-WTF`), and protected routes (`Flask-Login`).
- **Student Directory (Pre-loaded with 72 Students)**: Add, edit, search, sort by roll number, activate/deactivate (preserving historical attendance), delete (blocked if attendance exists), and import/export via CSV or Excel.
- **Absentees-Only Attendance Marking**: Automatically loads all active students as `PRESENT`; the monitor checks only `ABSENT` students, sees live Present/Absent/Percentage counts, confirms in a summary modal, and saves atomically inside a database transaction.
- **Duplicate Prevention & Correction Audit Log**: Enforces one session per calendar date (`UNIQUE` constraint). Opening an existing date loads it in edit mode with a warning banner and records every change in `audit_logs` with timestamp, user, and reason.
- **Attendance History**: Filter by Today, Yesterday, Last 7 Days, Last 30 Days, exact date, or custom date range, and inspect present/absent rosters and correction trails.
- **Daily, Weekly, Monthly & Individual Student Reports**: Calculated strictly from saved attendance sessions, automatically excluding recorded holidays, cancelled classes, and unrecorded dates.
- **Excel & PDF Exports**: Formatted `.xlsx` (OpenPyXL) and `.pdf` (ReportLab) reports for Daily, Weekly, Monthly, Individual Student, and Complete Attendance History.
- **Dashboard & Analytics**: Live KPI cards and Chart.js visualizations (daily trend, monthly trend, present/absent distribution, student comparison, and `<75%` / `100%` watchlists).
- **Backup & Restore**: Download consistent `.db` backups and restore safely with schema/integrity verification and automatic pre-restore safety snapshots.

---

## Project Structure

```text
attendance/
├── app.py                  # Flask application factory & entry point
├── config.py               # Configuration (SQLite default, PostgreSQL-ready via DATABASE_URL)
├── extensions.py           # SQLAlchemy, LoginManager, CSRFProtect, SQLite FK pragma
├── models.py               # Users, Students, AttendanceSessions, AttendanceRecords, Holidays, AuditLogs, AppSetting
├── seed_data.py            # Pre-populated 72-student class roster & default settings
├── requirements.txt        # Python dependencies
├── routes/                 # Blueprints (auth, dashboard, students, attendance, reports, settings)
├── services/               # Business logic (attendance_service, report_service, backup_service)
├── templates/              # Jinja2 HTML templates
├── static/                 # CSS & JavaScript
├── instance/               # SQLite database (classtrack.db) & persisted secret key
├── backups/                # Saved database backup snapshots
├── exports/                # Export directory
└── tests/                  # Automated pytest suite
```

---

## Quick Start (Local)

1. **Install dependencies**:
   ```powershell
   python -m pip install -r requirements.txt
   ```
   *(If using Anaconda on Windows: `C:\Users\kotip\anaconda3\python.exe -m pip install -r requirements.txt`)*

2. **Start the application**:
   ```powershell
   python app.py
   ```
   *(Or `C:\Users\kotip\anaconda3\python.exe app.py`)*

3. **Open in your browser**:
   `http://127.0.0.1:5000`
   On first visit, ClassTrack opens the **Initial Setup** page so you can create your class monitor username and password. The 72-student class roster is already loaded in **Students**.

4. **Stop the application**:
   Press `Ctrl + C` in the terminal running `app.py`.

---

## Database Backup & Periodic Maintenance

- **In the UI**: Go to **Settings → Database Backup & Restore** and click **Create & Download Backup (.db)**.
- **Recommended schedule**: Download a weekly `.db` backup every Friday (or after major corrections) and store a copy in cloud storage or an external drive.
- **Restore**: Upload any valid ClassTrack `.db` backup in **Settings → Restore From Valid Backup**. ClassTrack validates the SQLite header, integrity (`PRAGMA integrity_check`), and required tables, and automatically saves a `pre_restore_safety_*.db` snapshot in `backups/` before restoring.

---

## Migrating to PostgreSQL & Production Deployment (Render)

ClassTrack is production-ready for **Render** with `gunicorn.conf.py`, `render.yaml`, `ProxyFix`, `/health` check, and PostgreSQL support. See [DEPLOYMENT.md](DEPLOYMENT.md) for the exact Render settings and the zero-data-loss migration workflow (`scripts/migrate_sqlite_to_postgres.py`).

---

## Running Automated Tests

```powershell
python -m pytest -v
```

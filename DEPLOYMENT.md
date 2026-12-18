# ClassTrack — Production Deployment Guide (Render)

This guide covers deploying **ClassTrack** to **Render** while preserving your existing student roster (`72` students), user account (`1`), attendance sessions (`13`), records (`936`), holidays (`2`), and audit logs (`17`).

---

## Pre-Deployment Checklist (Verified)

1. **Verified Backup Created:** `backups/pre_render_deploy_20261218_183730.db` (validated SQLite header, `PRAGMA integrity_check`, and all 6 required tables).
2. **Production Dependencies (`requirements.txt`):** Includes `gunicorn>=22.0.0` and `psycopg2-binary>=2.9.10`.
3. **Gunicorn Configuration (`gunicorn.conf.py`):** Binds to `0.0.0.0:$PORT`, uses `preload_app = True`, `workers = 2`, `threads = 4`, `timeout = 120`.
4. **Reverse Proxy & Secure Cookies (`app.py`, `config.py`):** `ProxyFix` enabled for Render HTTPS headers; `SESSION_COOKIE_SECURE` and `REMEMBER_COOKIE_SECURE` automatically default to `True` when `RENDER=true` or `CLASSTRACK_ENV=production`.
5. **Health Check:** `GET /health` verifies DB connectivity (`SELECT 1`) and returns `{"status": "ok", "database": "connected", "service": "ClassTrack"}` without exposing any student or user data.
6. **Git Privacy (`.gitignore`):** Ignores `instance/*.db`, `instance/.secret_key`, `backups/*.db`, `exports/*`, `.env`, and `venv/` so private student data and secret keys are never committed to GitHub.

---

## Exact Render Web Service Settings

Use either the included **`render.yaml`** (Render Blueprint) or configure a **Web Service** manually in the Render Dashboard:

| Render Field | Exact Value |
| :--- | :--- |
| **Runtime** | `Python 3` |
| **Build Command** | `pip install -r requirements.txt` |
| **Start Command** | `gunicorn -c gunicorn.conf.py app:app` |
| **Health Check Path** | `/health` |

### Required Environment Variables

| Key | Value |
| :--- | :--- |
| `CLASSTRACK_ENV` | `production` |
| `SECRET_KEY` | Click **Generate** in Render (or provide a 64-char random hex string) |
| `WEB_CONCURRENCY` | `2` |
| `DATABASE_URL` | Internal/External Connection String from your **Render PostgreSQL** database |

*(Optional if using SQLite on a Render Persistent Disk instead of PostgreSQL: set `CLASSTRACK_DATA_DIR=/var/data` and attach a Persistent Disk mounted at `/var/data`.)*

---

## Preserving Existing Data During Deployment

Render's container filesystem is ephemeral—never rely on local `instance/classtrack.db` inside a plain container without PostgreSQL or a Persistent Disk.

### Option A: Render PostgreSQL (Recommended)

1. In Render, create a **PostgreSQL** database (e.g., `classtrack-db`).
2. Copy its **External Database URL** temporarily on your local machine to migrate your existing local SQLite data without overwriting anything:
   ```powershell
   $env:DATABASE_URL = "postgresql://USER:PASSWORD@HOST/classtrack"
   python scripts/migrate_sqlite_to_postgres.py
   ```
   This copies all `users`, `app_settings`, `students`, `attendance_sessions`, `attendance_records`, `holidays`, and `audit_logs` from `instance/classtrack.db` into PostgreSQL and resets PostgreSQL ID sequences (`setval`). It refuses to overwrite if the target PostgreSQL database already contains records.
3. In your Render Web Service, set `DATABASE_URL` to the **Internal Database URL** of `classtrack-db` and deploy.
4. Confirm `https://<your-app>.onrender.com/health` returns `200 OK`, then sign in with your existing class monitor username and password.

### Option B: Render Persistent Disk (SQLite)

1. Attach a **Render Persistent Disk** mounted at `/var/data`.
2. Add environment variable `CLASSTRACK_DATA_DIR=/var/data` (and `WEB_CONCURRENCY=1` for single-writer SQLite safety).
3. Deploy, open the app, complete or sign in, and go to **Settings → Database Backup & Restore → Restore From Valid Backup** to upload `backups/pre_render_deploy_20261218_183730.db` (or download a fresh `.db` backup from your local **Settings** page first).

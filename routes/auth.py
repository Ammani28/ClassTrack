"""Authentication and initial admin setup routes."""

from datetime import datetime
from urllib.parse import urlsplit

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from extensions import db
from models import User, utc_now
from services.attendance_service import log_audit_event

auth_bp = Blueprint("auth", __name__)


def _is_safe_next_url(target: str | None) -> bool:
    """Ensure post-login redirect stays on the local origin."""
    if not target:
        return False
    parsed = urlsplit(target)
    return not parsed.scheme and not parsed.netloc and target.startswith("/")


@auth_bp.route("/setup", methods=["GET", "POST"])
def setup():
    """Initial class monitor/admin account creation when no users exist."""
    if User.query.count() > 0:
        if current_user.is_authenticated:
            return redirect(url_for("dashboard.index"))
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        full_name = (request.form.get("full_name") or "").strip()
        username = (request.form.get("username") or "").strip().lower()
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        errors = []
        if len(full_name) < 2:
            errors.append("Full name must be at least 2 characters.")
        if len(username) < 3 or not username.replace("_", "").replace(".", "").isalnum():
            errors.append(
                "Username must be at least 3 characters (letters, numbers, dots, or underscores)."
            )
        if len(password) < 8:
            errors.append("Password must be at least 8 characters long.")
        if password != confirm_password:
            errors.append("Password and confirmation do not match.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template("setup.html", full_name=full_name, username=username)

        admin = User(
            username=username,
            full_name=full_name,
            role="Class Monitor (Admin)",
            is_active_account=True,
            last_login_at=utc_now(),
        )
        admin.set_password(password)
        db.session.add(admin)
        db.session.commit()

        login_user(admin)
        log_audit_event(
            admin,
            action="ADMIN_INITIALIZED",
            entity_type="User",
            entity_id=admin.id,
            details={"username": admin.username},
        )
        flash("Initial ClassTrack account created. Welcome!", "success")
        return redirect(url_for("dashboard.index"))

    return render_template("setup.html")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    """Authenticate class monitor with username and password."""
    if User.query.count() == 0:
        return redirect(url_for("auth.setup"))

    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))

    if request.method == "POST":
        username = (request.form.get("username") or "").strip().lower()
        password = request.form.get("password") or ""
        remember = request.form.get("remember") == "on"

        user = User.query.filter_by(username=username).first()
        if user is None or not user.check_password(password):
            flash("Invalid username or password.", "danger")
            return render_template("login.html", username=username), 401

        if not user.is_active:
            flash("This account has been deactivated.", "danger")
            return render_template("login.html", username=username), 403

        user.last_login_at = utc_now()
        db.session.commit()
        login_user(user, remember=remember)

        log_audit_event(
            user,
            action="USER_LOGIN",
            entity_type="User",
            entity_id=user.id,
            details={"username": user.username},
        )

        next_url = request.args.get("next")
        if _is_safe_next_url(next_url):
            return redirect(next_url)
        return redirect(url_for("dashboard.index"))

    return render_template("login.html")


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    """Log out the current user safely via POST."""
    log_audit_event(
        current_user,
        action="USER_LOGOUT",
        entity_type="User",
        entity_id=current_user.id,
    )
    logout_user()
    flash("You have been signed out of ClassTrack.", "info")
    return redirect(url_for("auth.login"))

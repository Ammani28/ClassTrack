"""Application factory and entry point for ClassTrack."""

import os
from pathlib import Path

from flask import Flask, flash, jsonify, redirect, request, url_for
from flask_wtf.csrf import CSRFError
from sqlalchemy import text
from werkzeug.middleware.proxy_fix import ProxyFix

from config import Config
from extensions import csrf, db, login_manager
from models import Student, User
from seed_data import ensure_default_settings, ensure_initial_students, get_settings_dict


def create_app(config_class=Config) -> Flask:
    """Create and configure the ClassTrack Flask application."""
    app = Flask(__name__)
    app.config.from_object(config_class)
    app.url_map.strict_slashes = False
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)

    Path(app.config["INSTANCE_DIR"]).mkdir(parents=True, exist_ok=True)
    Path(app.config["EXPORTS_DIR"]).mkdir(parents=True, exist_ok=True)
    Path(app.config["BACKUPS_DIR"]).mkdir(parents=True, exist_ok=True)

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    @login_manager.user_loader
    def load_user(user_id: str):
        try:
            return db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None

    from routes.attendance import attendance_bp
    from routes.auth import auth_bp
    from routes.dashboard import dashboard_bp
    from routes.reports import reports_bp
    from routes.settings import settings_bp
    from routes.students import students_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(students_bp)
    app.register_blueprint(attendance_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(settings_bp)

    @app.context_processor
    def inject_global_context():
        return {
            "app_settings": get_settings_dict(),
            "global_total_students": Student.query.count(),
            "global_active_students": Student.query.filter_by(is_active=True).count(),
        }

    @app.route("/health", methods=["GET"])
    def health_check():
        """Lightweight production health-check endpoint without exposing private data."""
        try:
            db.session.execute(text("SELECT 1"))
            return jsonify({"status": "ok", "database": "connected", "service": "ClassTrack"}), 200
        except Exception:
            return jsonify({"status": "error", "database": "unavailable", "service": "ClassTrack"}), 503

    @app.errorhandler(CSRFError)
    def handle_csrf_error(exc):
        flash("Your session form token expired or was invalid. Please try again.", "warning")
        return redirect(request.referrer or url_for("dashboard.index"))

    @app.errorhandler(413)
    def handle_file_too_large(_exc):
        flash("Uploaded file exceeds the 10 MB size limit.", "danger")
        return redirect(request.referrer or url_for("dashboard.index"))

    with app.app_context():
        db.create_all()
        ensure_default_settings()
        if app.config.get("SEED_INITIAL_STUDENTS", True):
            ensure_initial_students()

    return app


app = create_app()

if __name__ == "__main__":
    host = os.environ.get("CLASSTRACK_HOST", "0.0.0.0" if os.environ.get("PORT") else "127.0.0.1")
    port = int(os.environ.get("PORT") or os.environ.get("CLASSTRACK_PORT", "5000"))
    debug = os.environ.get("CLASSTRACK_DEBUG", "false").lower() == "true"
    app.run(host=host, port=port, debug=debug)

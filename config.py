"""Application configuration for ClassTrack."""

from datetime import timedelta
import os
from pathlib import Path
import secrets

def _is_vercel_env() -> bool:
    return bool(os.environ.get("VERCEL"))


def _is_production_env() -> bool:
    return (
        os.environ.get("RENDER", "").lower() == "true"
        or _is_vercel_env()
        or os.environ.get("CLASSTRACK_ENV", "").lower() == "production"
        or os.environ.get("FLASK_ENV", "").lower() == "production"
    )


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(
    os.environ.get("CLASSTRACK_DATA_DIR")
    or ("/tmp/classtrack" if _is_vercel_env() else BASE_DIR)
)
INSTANCE_DIR = Path(os.environ.get("CLASSTRACK_INSTANCE_DIR") or (DATA_DIR / "instance"))
EXPORTS_DIR = Path(os.environ.get("CLASSTRACK_EXPORTS_DIR") or (DATA_DIR / "exports"))
BACKUPS_DIR = Path(os.environ.get("CLASSTRACK_BACKUPS_DIR") or (DATA_DIR / "backups"))


def _load_or_create_secret_key(instance_dir: Path) -> str:
    """Return SECRET_KEY from environment or a persisted local instance secret file."""
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key

    instance_dir.mkdir(parents=True, exist_ok=True)
    secret_file = instance_dir / ".secret_key"
    if secret_file.exists():
        stored = secret_file.read_text(encoding="utf-8").strip()
        if stored:
            return stored

    generated = secrets.token_hex(32)
    secret_file.write_text(generated, encoding="utf-8")
    return generated


def _normalize_database_url(raw_url: str | None, instance_dir: Path) -> str:
    """Build SQLAlchemy URI, supporting Render PostgreSQL and persistent SQLite."""
    if raw_url:
        if raw_url.startswith("postgres://"):
            return raw_url.replace("postgres://", "postgresql://", 1)
        return raw_url
    instance_dir.mkdir(parents=True, exist_ok=True)
    db_path = (instance_dir / "classtrack.db").as_posix()
    return f"sqlite:///{db_path}"


def _resolve_secure_cookies() -> bool:
    explicit = os.environ.get("CLASSTRACK_SECURE_COOKIES")
    if explicit is not None:
        return explicit.lower() == "true"
    return _is_production_env()


class Config:
    """Default production-ready configuration."""

    SECRET_KEY = _load_or_create_secret_key(INSTANCE_DIR)
    SQLALCHEMY_DATABASE_URI = _normalize_database_url(
        os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL"),
        INSTANCE_DIR,
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _resolve_secure_cookies()
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_SECURE = _resolve_secure_cookies()
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)

    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 28800

    MAX_CONTENT_LENGTH = 10 * 1024 * 1024  # 10 MB upload cap

    INSTANCE_DIR = str(INSTANCE_DIR)
    EXPORTS_DIR = str(EXPORTS_DIR)
    BACKUPS_DIR = str(BACKUPS_DIR)
    SEED_INITIAL_STUDENTS = True


class TestingConfig(Config):
    """Isolated configuration for automated tests."""

    TESTING = True
    WTF_CSRF_ENABLED = False
    SEED_INITIAL_STUDENTS = False
    SESSION_COOKIE_SECURE = False
    REMEMBER_COOKIE_SECURE = False
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SECRET_KEY = "test-only-ephemeral-key"

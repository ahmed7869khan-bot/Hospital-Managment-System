"""Settings, read from environment variables or a .env file next to manage.py.

See .env.example for every setting. Nothing secret is stored in code.
"""
import os
import secrets
from datetime import timedelta

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTANCE_DIR = os.path.join(BASE_DIR, "instance")


def load_env_file(path=os.path.join(BASE_DIR, ".env")):
    """Minimal .env reader: KEY=VALUE lines, # comments. Existing env vars win."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _secret_key():
    """Use HMS_SECRET_KEY if set, otherwise create one once and keep it in instance/secret_key."""
    if os.environ.get("HMS_SECRET_KEY"):
        return os.environ["HMS_SECRET_KEY"]
    os.makedirs(INSTANCE_DIR, exist_ok=True)
    path = os.path.join(INSTANCE_DIR, "secret_key")
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(secrets.token_hex(32))
    with open(path, encoding="utf-8") as fh:
        return fh.read().strip()


class Config:
    def __init__(self, overrides=None):
        load_env_file()
        os.makedirs(INSTANCE_DIR, exist_ok=True)
        self.SECRET_KEY = _secret_key()
        self.SQLALCHEMY_DATABASE_URI = os.environ.get(
            "DATABASE_URL", "sqlite:///" + os.path.join(INSTANCE_DIR, "hospital.db").replace("\\", "/"))
        self.SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
        self.SESSION_COOKIE_HTTPONLY = True
        self.SESSION_COOKIE_SAMESITE = "Lax"
        self.SESSION_COOKIE_SECURE = os.environ.get("HMS_HTTPS", "0") == "1"
        self.IDLE_TIMEOUT = timedelta(minutes=int(os.environ.get("HMS_IDLE_MINUTES", "30")))
        self.PERMANENT_SESSION_LIFETIME = timedelta(hours=12)
        self.MAX_LOGIN_FAILURES = int(os.environ.get("HMS_MAX_LOGIN_FAILURES", "5"))
        self.LOCKOUT_MINUTES = int(os.environ.get("HMS_LOCKOUT_MINUTES", "15"))
        self.MIN_PASSWORD_LENGTH = 10
        self.BACKUP_DIR = os.environ.get("HMS_BACKUP_DIR", os.path.join(BASE_DIR, "backups"))
        self.BACKUP_KEEP = int(os.environ.get("HMS_BACKUP_KEEP", "30"))
        self.OFFSITE_DIRS = [d.strip() for d in os.environ.get("HMS_OFFSITE_DIR", "").split(";") if d.strip()]
        self.OFFSITE_KEEP = int(os.environ.get("HMS_OFFSITE_KEEP", "14"))
        self.MAX_CONTENT_LENGTH = 20 * 1024 * 1024  # 20 MB uploads (Excel imports)
        self.TESTING = False
        self.DISABLED_MODULES = ()  # set by the multi-hospital platform
        self.HOSPITAL_CODE = ""
        self.SESSION_COOKIE_NAME = "session"
        for k, v in (overrides or {}).items():
            setattr(self, k, v)

"""Multi-hospital platform: one program, one separate database (and folders) per hospital.

Switched on by creating the registry:   python manage.py platform-init --code cmc --name "CMC Hospital"
(registers the current database as the default hospital - nothing is moved) and a platform admin:
python manage.py platform-admin.  run_server.py then serves every hospital:
  - by its own address (Host), e.g. hms.cmc.local -> CMC, hms.city.local -> City Hospital
  - or by path: /h/<code>/...   (LAN without DNS names)
  - the default hospital also at /
  - the platform console at /platform
"""
import os
import re
import secrets
import string

from .registry import Registry

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_BASE = os.path.join(BASE_DIR, "platform")


def enabled(base=DEFAULT_BASE):
    return os.path.exists(os.path.join(base, "platform.db"))


def temp_password():
    alphabet = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(12))
        if re.search(r"[A-Za-z]", pw) and re.search(r"\d", pw):
            return pw


def hospital_app(registry, h):
    from .. import create_app
    return create_app(registry.config_for(h))


def provision(registry, code, name, hosts=(), admin_username="admin", admin_name="Administrator", theme="blue"):
    """Create a new hospital: folder, database (all tables), name, theme and a first admin with a temporary password."""
    from flask_migrate import upgrade
    from ..extensions import db
    from ..models import Setting, User
    h = registry.add(code, name, hosts=hosts)
    app = hospital_app(registry, h)
    pw = temp_password()
    with app.app_context():
        upgrade(directory=os.path.join(BASE_DIR, "migrations"))
        Setting.put("hospital_name", name.strip()[:120])
        Setting.put("theme", theme if theme in ("blue", "teal", "green", "purple", "maroon") else "blue")
        u = User(username=admin_username.strip().lower()[:60] or "admin", name=admin_name.strip()[:120] or "Administrator", role="admin",
                 must_change_password=True)
        u.set_password(pw)
        db.session.add(u)
        db.session.commit()
        db.engine.dispose()
    return h, pw


class Dispatcher:
    """WSGI app that sends each request to the right hospital's app (each with its own database)."""

    def __init__(self, base=DEFAULT_BASE):
        self.registry = Registry(base)
        self.apps = {}
        from .console import create_console
        self.console = create_console(self)

    def reload(self, code=None):
        if code:
            self.apps.pop(code, None)
        else:
            self.apps.clear()

    def app_for(self, code):
        if code not in self.apps:
            h = self.registry.get(code)
            if not h:
                return None
            self.apps[code] = hospital_app(self.registry, h)
        return self.apps[code]

    def _pick(self, environ):
        path = environ.get("PATH_INFO", "") or "/"
        if path == "/platform" or path.startswith("/platform/"):
            return "console", "/platform", path[len("/platform"):] or "/"
        m = re.match(r"^/h/([a-z][a-z0-9_]{1,19})(/.*)?$", path)
        if m:
            return m.group(1), f"/h/{m.group(1)}", m.group(2) or "/"
        host = (environ.get("HTTP_HOST") or "").split(":")[0].lower()
        hospitals = self.registry.hospitals()
        for h in hospitals:
            if host and host in h["hosts"]:
                return h["code"], "", path
        default = next((h for h in hospitals if h["is_default"]), None)
        return (default["code"], "", path) if default else (None, "", path)

    def __call__(self, environ, start_response):
        code, prefix, rest = self._pick(environ)
        if code == "console":
            target = self.console
        else:
            h = self.registry.get(code) if code else None
            if h is None:
                return self._page(start_response, "404 Not Found", "No hospital at this address.")
            if not h["active"]:
                return self._page(start_response, "503 Service Unavailable", f"{h['name']} is not active on this platform.")
            target = self.app_for(code)
        environ = dict(environ)
        environ["SCRIPT_NAME"] = environ.get("SCRIPT_NAME", "") + prefix
        environ["PATH_INFO"] = rest
        return target(environ, start_response)

    @staticmethod
    def _page(start_response, status, text):
        body = f"<!doctype html><meta charset=utf-8><title>{status}</title><p style='font:16px sans-serif;margin:40px'>{text}</p>".encode()
        start_response(status, [("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(body)))])
        return [body]

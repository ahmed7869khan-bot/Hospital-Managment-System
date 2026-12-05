"""Multi-hospital platform registry: which hospitals exist, where their data lives, and which modules they use.

Kept in its own small SQLite file (platform/platform.db), separate from every hospital's own database.
Each hospital has its own folder:  platform/hospitals/<code>/  (database, logo and photos, backups, claim documents,
secret key). Nothing is shared between hospitals except the program code.
"""
import json
import os
import re
import secrets
import sqlite3
from datetime import datetime

from werkzeug.security import check_password_hash, generate_password_hash

CODE_RE = re.compile(r"^[a-z][a-z0-9_]{1,19}$")
SCHEMA = """
create table if not exists hospitals (
  code text primary key, name text not null, hosts text default '', db_url text default '', folder text not null,
  disabled_modules text default '[]', active integer default 1, is_default integer default 0, created_at text,
  backup_dir text default '');
create table if not exists platform_users (
  id integer primary key, username text unique not null, password_hash text not null, created_at text);
create table if not exists platform_log (
  id integer primary key, at text, username text, action text, detail text);
"""


class Registry:
    def __init__(self, base):
        self.base = os.path.abspath(base)
        os.makedirs(os.path.join(self.base, "hospitals"), exist_ok=True)
        self.path = os.path.join(self.base, "platform.db")
        with self._con() as c:
            c.executescript(SCHEMA)

    def _con(self):
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        return con

    # ------------------------------------------------------------------ hospitals
    def hospitals(self):
        with self._con() as c:
            return [self._row(r) for r in c.execute("select * from hospitals order by is_default desc, name")]

    def get(self, code):
        with self._con() as c:
            r = c.execute("select * from hospitals where code = ?", (code,)).fetchone()
        return self._row(r) if r else None

    @staticmethod
    def _row(r):
        d = dict(r)
        d["disabled_modules"] = json.loads(d.get("disabled_modules") or "[]")
        d["hosts"] = [h for h in (d.get("hosts") or "").split(",") if h]
        return d

    def folder_for(self, code):
        return os.path.join(self.base, "hospitals", code)

    def add(self, code, name, hosts=(), db_url="", folder="", is_default=False, backup_dir=""):
        if not CODE_RE.match(code or ""):
            raise ValueError("The code must be 2-20 small letters, numbers or _ and start with a letter.")
        if self.get(code):
            raise ValueError("That code is already used.")
        folder = folder or self.folder_for(code)
        for sub in ("", "branding", "backups", "claim_docs"):
            os.makedirs(os.path.join(folder, sub), exist_ok=True)
        key = os.path.join(folder, "secret_key")
        if not os.path.exists(key):
            with open(key, "w", encoding="utf-8") as fh:
                fh.write(secrets.token_hex(32))
        with self._con() as c:
            if is_default:
                c.execute("update hospitals set is_default = 0")
            c.execute("insert into hospitals (code, name, hosts, db_url, folder, active, is_default, created_at, backup_dir) "
                      "values (?,?,?,?,?,1,?,?,?)",
                      (code, name.strip()[:120], ",".join(h.strip().lower() for h in hosts if h.strip()), db_url, folder,
                       1 if is_default else 0, datetime.now().isoformat(timespec="seconds"), backup_dir))
        return self.get(code)

    def update(self, code, **fields):
        allowed = {"name", "hosts", "disabled_modules", "active", "is_default"}
        sets, vals = [], []
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == "hosts":
                v = ",".join(h.strip().lower() for h in v if h.strip())
            if k == "disabled_modules":
                v = json.dumps(sorted(v))
            if k in ("active", "is_default"):
                v = 1 if v else 0
            sets.append(f"{k} = ?")
            vals.append(v)
        if not sets:
            return
        with self._con() as c:
            if fields.get("is_default"):
                c.execute("update hospitals set is_default = 0")
            c.execute(f"update hospitals set {', '.join(sets)} where code = ?", (*vals, code))  # column names from the allow-list

    def host_taken(self, host, except_code=None):
        host = host.strip().lower()
        return any(host in h["hosts"] for h in self.hospitals() if h["code"] != except_code)

    def config_for(self, h):
        """Flask config overrides that give this hospital its own database and folders."""
        folder = h["folder"]
        with open(os.path.join(folder, "secret_key"), encoding="utf-8") as fh:
            key = fh.read().strip()
        return {"SQLALCHEMY_DATABASE_URI": h["db_url"] or "sqlite:///" + os.path.join(folder, "hospital.db").replace("\\", "/"),
                "SECRET_KEY": key, "BRANDING_DIR": os.path.join(folder, "branding"), "BACKUP_DIR": h.get("backup_dir") or os.path.join(folder, "backups"),
                "CLAIM_DOCS_DIR": os.path.join(folder, "claim_docs"), "DISABLED_MODULES": tuple(h["disabled_modules"]),
                "HOSPITAL_CODE": h["code"], "SESSION_COOKIE_NAME": f"hms_{h['code']}"}

    # ------------------------------------------------------------------ platform admins
    def add_admin(self, username, password):
        with self._con() as c:
            c.execute("insert into platform_users (username, password_hash, created_at) values (?,?,?)",
                      (username.strip().lower(), generate_password_hash(password), datetime.now().isoformat(timespec="seconds")))

    def check_admin(self, username, password):
        with self._con() as c:
            r = c.execute("select * from platform_users where username = ?", ((username or "").strip().lower(),)).fetchone()
        return bool(r and check_password_hash(r["password_hash"], password or ""))

    def admin_count(self):
        with self._con() as c:
            return c.execute("select count(*) from platform_users").fetchone()[0]

    def log(self, username, action, detail=""):
        with self._con() as c:
            c.execute("insert into platform_log (at, username, action, detail) values (?,?,?,?)",
                      (datetime.now().isoformat(timespec="seconds"), username, action, detail[:255]))

    def recent_log(self, n=40):
        with self._con() as c:
            return [dict(r) for r in c.execute("select * from platform_log order by id desc limit ?", (n,))]

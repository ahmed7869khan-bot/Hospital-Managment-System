"""Database backups. SQLite: online copy with the backup API. PostgreSQL: pg_dump.

Keeps the newest HMS_BACKUP_KEEP files (default 30) in HMS_BACKUP_DIR.
Schedule `python manage.py backup` daily with Windows Task Scheduler (see docs/INSTALL.md).

Offsite copies: HMS_OFFSITE_DIR = one or more folders separated by ";" (USB disk, second PC, NAS share). After each
backup the newest file is copied there, checked byte-for-byte (SHA-256), and the newest HMS_OFFSITE_KEEP (default 14)
are kept. A missing drive (USB not plugged in) never stops the main backup; it catches up when the drive is back.
The result is saved in <backup folder>/offsite_status.json for the Go-live checklist.
"""
import glob
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
from datetime import datetime
from urllib.parse import urlparse


def run_backup(app):
    url = app.config["SQLALCHEMY_DATABASE_URI"]
    folder = app.config["BACKUP_DIR"]
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if url.startswith("sqlite:///"):
        src_path = url[len("sqlite:///"):]
        dest = os.path.join(folder, f"hms-{stamp}.db")
        src = sqlite3.connect(src_path)
        dst = sqlite3.connect(dest)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
        pattern = "hms-*.db"
    elif url.startswith("postgresql"):
        if not shutil.which("pg_dump"):
            raise RuntimeError("pg_dump was not found. Install the PostgreSQL client tools and add them to PATH.")
        u = urlparse(url.replace("+psycopg", "").replace("+psycopg2", ""))
        dest = os.path.join(folder, f"hms-{stamp}.dump")
        env = dict(os.environ, PGPASSWORD=u.password or "")
        cmd = ["pg_dump", "-Fc", "-h", u.hostname or "localhost", "-p", str(u.port or 5432), "-U", u.username or "postgres",
               "-f", dest, (u.path or "/hms").lstrip("/")]
        subprocess.run(cmd, check=True, env=env, capture_output=True)
        pattern = "hms-*.dump"
    else:
        raise RuntimeError("Backups support SQLite and PostgreSQL only.")
    keep = app.config["BACKUP_KEEP"]
    for old in sorted(glob.glob(os.path.join(folder, pattern)))[:-keep]:
        os.remove(old)
    if app.config.get("OFFSITE_DIRS"):
        copy_offsite(app, dest)
    return dest


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def copy_offsite(app, path):
    """Copy one backup file to every offsite folder. Never raises: returns and saves a list of per-folder results."""
    results = []
    digest = _sha256(path)
    name = os.path.basename(path)
    pattern = "hms-*" + os.path.splitext(name)[1]
    for folder in app.config["OFFSITE_DIRS"]:
        r = {"folder": folder, "ok": False, "file": name, "at": datetime.now().isoformat(timespec="minutes")}
        try:
            drive = os.path.splitdrive(os.path.abspath(folder))[0]
            if drive and not os.path.exists(drive + os.sep):
                raise OSError(f"drive {drive} is not connected")
            os.makedirs(folder, exist_ok=True)
            final = os.path.join(folder, name)
            if not (os.path.exists(final) and _sha256(final) == digest):
                tmp = final + ".part"
                shutil.copyfile(path, tmp)
                if _sha256(tmp) != digest:
                    os.remove(tmp)
                    raise OSError("the copy does not match the backup (disk error?)")
                os.replace(tmp, final)
            for old in sorted(glob.glob(os.path.join(folder, pattern)))[:-app.config["OFFSITE_KEEP"]]:
                os.remove(old)
            r["ok"] = True
        except OSError as e:
            r["error"] = str(e)[:200]
        results.append(r)
    status_file = os.path.join(app.config["BACKUP_DIR"], "offsite_status.json")
    try:
        with open(status_file, encoding="utf-8") as f:
            status = json.load(f)
    except (OSError, ValueError):
        status = {}
    for r in results:
        prev = status.get(r["folder"], {})
        r["last_ok"] = r["at"] if r["ok"] else prev.get("last_ok")
        status[r["folder"]] = r
    with open(status_file, "w", encoding="utf-8") as f:
        json.dump(status, f, indent=1)
    return results


def offsite_status(app):
    """{folder: {ok, last_ok, error, file, at}} for the folders currently configured."""
    try:
        with open(os.path.join(app.config["BACKUP_DIR"], "offsite_status.json"), encoding="utf-8") as f:
            status = json.load(f)
    except (OSError, ValueError):
        status = {}
    return {d: status.get(d, {}) for d in app.config.get("OFFSITE_DIRS", [])}

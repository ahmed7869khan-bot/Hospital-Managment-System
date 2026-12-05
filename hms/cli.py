"""Admin commands: python manage.py <command>  (also: python manage.py db upgrade)."""
import getpass

import click

from .extensions import db


def register_cli(app):
    @app.cli.command("backup")
    def backup():
        """Back up the database now."""
        from .backup import run_backup
        click.echo("Backup saved: " + run_backup(app))
        from .backup import offsite_status
        for d, r in offsite_status(app).items():
            click.echo(f"Offsite copy to {d}: " + ("OK" if r.get("ok") else "FAILED - " + r.get("error", "")))

    @app.cli.command("create-admin")
    @click.option("--username", prompt=True)
    @click.option("--name", prompt="Full name")
    def create_admin(username, name):
        """Create an admin account (e.g. if every admin is locked out)."""
        from .models import User
        from .security import password_problem
        username = username.strip().lower()
        if User.query.filter_by(username=username).first():
            raise click.ClickException("That username exists. Use a different one.")
        pw = getpass.getpass("Password: ")
        with app.test_request_context():
            problem = password_problem(pw, username)
        if problem:
            raise click.ClickException(problem)
        if pw != getpass.getpass("Repeat password: "):
            raise click.ClickException("Passwords do not match.")
        u = User(username=username, name=name, role="admin", must_change_password=False)
        u.set_password(pw)
        db.session.add(u)
        db.session.commit()
        click.echo(f"Admin {username} created.")

    @app.cli.command("reset-password")
    @click.option("--username", prompt=True)
    def reset_password(username):
        """Forgotten password: set a one-time temporary password (must be changed at login) and unlock the account.
        Runs only on the server itself, so it needs access to the server PC."""
        import secrets
        from .models import AuditLog, User
        u = User.query.filter(db.func.lower(User.username) == username.strip().lower()).first()
        if not u:
            raise click.ClickException("No user with that username.")
        temp = "Tmp-" + secrets.token_urlsafe(9)
        u.set_password(temp)
        u.must_change_password = True
        u.failed_logins, u.locked_until = 0, None
        u.active = True
        db.session.add(AuditLog(user_id=None, action="password reset (server command)", entity="user", entity_id=u.id,
                                detail=f"{u.username} via manage.py on the server"))
        db.session.commit()
        click.echo(f"Password reset for {u.username} ({u.role}). Account unlocked.")
        click.echo(f"Temporary password: {temp}")
        click.echo("Log in with it now; the HMS will ask for a new password straight away.")

    @app.cli.command("import-masters")
    @click.argument("xlsx_path")
    @click.option("--dry-run", is_flag=True, help="Check the file without saving anything.")
    def import_masters(xlsx_path, dry_run):
        """Import the filled-in master data Excel template."""
        from .importer import import_workbook
        with open(xlsx_path, "rb") as fh:
            rep = import_workbook(fh, dry_run=dry_run)
        for name, s in rep["sheets"].items():
            click.echo(f"{name:20} added {s['added']:5}  updated {s['updated']:5}  skipped {s['skipped']:5}")
        for e in rep["errors"]:
            click.echo("  ! " + e)
        if rep["new_users"]:
            click.echo("\nNew user accounts (give each person their temporary password privately):")
            for u, n, r, pw in rep["new_users"]:
                click.echo(f"  {u:15} {r:11} {n:30} {pw}")
        click.echo("\nDRY RUN - nothing was saved." if dry_run else "\nImport saved.")

    @app.cli.command("load-protocol-drafts")
    def load_protocol_drafts():
        """Add 3 DRAFT protocols (dengue, gastroenteritis, pneumonia) for your doctors to review, edit and approve."""
        from .starter_content import load_protocol_drafts as run
        click.echo(run())

    @app.cli.command("load-interaction-starter")
    def load_interaction_starter():
        """Add a short starter list of well-known drug interactions for your pharmacist to review and extend."""
        from .starter_content import load_interactions as run
        click.echo(run())

    @app.cli.command("platform-init")
    @click.option("--code", prompt="Short code for THIS hospital (e.g. cmc)")
    @click.option("--name", prompt="Hospital name")
    @click.option("--hosts", default="", help="Web addresses, comma separated")
    def platform_init(code, name, hosts):
        """Switch on the multi-hospital platform. The current database becomes the default hospital (nothing is moved)."""
        from .multi import DEFAULT_BASE, enabled
        from .multi.registry import Registry
        if enabled():
            raise click.ClickException("The platform is already set up. Use the console at /platform.")
        reg = Registry(DEFAULT_BASE)
        reg.add(code.strip().lower(), name, hosts=[h for h in hosts.split(",") if h], db_url=app.config["SQLALCHEMY_DATABASE_URI"],
                folder=app.instance_path, is_default=True, backup_dir=app.config["BACKUP_DIR"])
        click.echo(f"Platform ready. '{name}' is the default hospital (served at / and /h/{code.strip().lower()}/).")
        click.echo("Next: python manage.py platform-admin   then restart run_server.py and open /platform")

    @app.cli.command("platform-admin")
    @click.option("--username", prompt=True)
    @click.password_option()
    def platform_admin(username, password):
        """Create a platform (group) administrator for the /platform console."""
        from .multi import DEFAULT_BASE, enabled
        from .multi.registry import Registry
        from .security import password_problem
        if not enabled():
            raise click.ClickException("Run platform-init first.")
        problem = password_problem(password, username)
        if problem:
            raise click.ClickException(problem)
        Registry(DEFAULT_BASE).add_admin(username, password)
        click.echo("Platform administrator created.")

    @app.cli.command("platform-backup")
    def platform_backup():
        """Back up every hospital on the platform (schedule daily)."""
        from .backup import run_backup
        from .multi import DEFAULT_BASE, enabled, hospital_app
        from .multi.registry import Registry
        if not enabled():
            raise click.ClickException("The platform is not set up.")
        reg, failed = Registry(DEFAULT_BASE), 0
        for h in reg.hospitals():
            try:
                click.echo(f"{h['code']}: {run_backup(hospital_app(reg, h))}")
            except Exception as exc:
                failed += 1
                click.echo(f"{h['code']}: FAILED {exc}")
        if failed:
            raise SystemExit(1)

    @app.cli.command("copy-database")
    @click.option("--to", "target", required=True, help="Target database URL, e.g. postgresql+psycopg://hms:PASSWORD@localhost/hms")
    def copy_database_cmd(target):
        """Copy all data into another EMPTY database (e.g. move from SQLite to PostgreSQL). See docs/POSTGRES.md."""
        from .dbcopy import copy_database
        src = app.config["SQLALCHEMY_DATABASE_URI"]
        click.echo("Copying from the current database (only read) ...")
        try:
            counts = copy_database(db.metadata, src, target, echo=click.echo)
        except RuntimeError as e:
            raise click.ClickException(str(e))
        click.echo(f"DONE: {sum(counts.values())} rows in {len(counts)} tables copied and checked.")

    @app.cli.command("send-reminders")
    def send_reminders():
        """Prepare (and send, if an SMS gateway is set up) reminders for tomorrow's appointments. Schedule daily, e.g. 18:00."""
        from .extensions import db
        from .messaging import queue_reminders
        n = queue_reminders()
        db.session.commit()
        click.echo(f"{n} reminder(s) prepared.")

    @app.cli.command("restore-drill")
    def restore_drill():
        """Restore the newest backup into a temporary copy and check it works (never touches the live database)."""
        from .golive import restore_drill as run, save_drill
        result = run(app)
        save_drill(result)
        for s in result["steps"]:
            click.echo(f"  [{'ok' if s['ok'] else 'FAIL'}] {s['step']}: {s['detail']}")
        click.echo("RESTORE DRILL " + ("PASSED" if result["ok"] else "FAILED"))
        if not result["ok"]:
            raise SystemExit(1)

    @app.cli.command("import-icd")
    @click.argument("path")
    @click.option("--dry-run", is_flag=True, help="Check the file without saving anything.")
    def import_icd(path, dry_run):
        """Import ICD-10 codes from a CSV or Excel file (columns: code, title, chapter)."""
        from .icd import import_codes
        with open(path, "rb") as fh:
            added, updated, errors = import_codes(path, fh.read(), dry_run=dry_run)
        click.echo(f"{'Would add' if dry_run else 'Added'} {added}, update {updated}. Skipped rows: {len(errors)}")
        for e in errors:
            click.echo("  " + e)

    @app.cli.command("load-icd-sample")
    def load_icd_sample():
        """Add about 110 common ICD-10 codes (starter / training list)."""
        from .icd import load_sample
        click.echo(f"Added {load_sample()} sample codes.")

    @app.cli.command("load-website-starter")
    def load_website_starter():
        """Add starter specialties, health packages (sample prices), insurers (hidden) and draft health tips for the website."""
        from .website_starter import load_website_starter as run
        click.echo(run())

    @app.cli.command("load-more-specialties")
    def load_more_specialties():
        """Add about 28 more specialties (oncology, neurosurgery, NICU, dietetics ...) SWITCHED OFF, to turn on when you have the doctor."""
        from .website_starter import load_more_specialties as run
        click.echo(run())

    @app.cli.command("load-training-data")
    @click.confirmation_option(prompt="This adds FICTIONAL patients and staff for staff training. Never run it on the live hospital database. Continue?")
    def load_training_data():
        """Fill an EMPTY training database with fictional data."""
        from .training_data import load
        load()
        click.echo("Training data loaded. All demo staff passwords: Training2026")

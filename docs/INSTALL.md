# Installing the Hospital Management System on the hospital server

For the hospital's IT person. Takes about half a day. A fuller go-live kit (HTTPS, restore drills,
user guides) follows in Phase 6.

## 1. The server

- A dedicated Windows Server 2019+ or Windows 10/11 Pro PC, always on, on a UPS.
- For 300 beds: 8 CPU cores, 16 GB RAM, 2 x 1 TB SSD (mirrored), plus a separate disk or NAS for backups.
- Give it a fixed IP address on the hospital network (e.g. `192.168.1.10`).
- Install **Python 3.12** (python.org; tick "Add to PATH").
- Install **PostgreSQL 16** (postgresql.org). During install, set a strong password for the `postgres` user.

## 2. Database

In "SQL Shell (psql)" as `postgres`:

```sql
CREATE USER hms_user WITH PASSWORD 'choose-a-long-password';
CREATE DATABASE hms OWNER hms_user;
```

(For a small clinic or a trial you can skip PostgreSQL; the app then uses a SQLite file.)

## 3. The app

1. Copy the `hospital_app` folder to `C:\HMS\hospital_app`.
2. Open Command Prompt in that folder:
   ```
   python -m pip install -r requirements.txt
   copy .env.example .env
   ```
3. Edit `.env`: set `DATABASE_URL=postgresql+psycopg://hms_user:<password>@localhost:5432/hms` and `HMS_BACKUP_DIR` (a different disk).
4. Create the tables:
   ```
   python manage.py db upgrade
   ```
5. Start the server:
   ```
   python run_server.py
   ```
6. On any hospital computer, open `http://192.168.1.10:8000`. The **first-time setup** page appears once:
   name the hospital and create the admin account.

## 4. Run it as a service (starts with Windows)

Use NSSM (nssm.cc): `nssm install HMS "C:\Path\To\python.exe" "C:\HMS\hospital_app\run_server.py"`, set the
start directory to `C:\HMS\hospital_app`, then `nssm start HMS`.

Allow port 8000 in Windows Firewall for the hospital network only.

## 5. Backups (do this before the first real patient)

Task Scheduler, a daily task at 02:00:
- Program: `C:\Path\To\python.exe`
- Arguments: `manage.py backup`
- Start in: `C:\HMS\hospital_app`

For PostgreSQL, the PostgreSQL `bin` folder must be on PATH (for `pg_dump`). Copy the backup folder to a second
place (NAS or encrypted cloud) every week. **Test a restore once a month** on a spare PC:
`pg_restore -d hms_test <file>.dump`.

## 6. Load the hospital's lists

Admin → **Import Excel** → upload the filled-in `Hospital_300Bed_Master_Data_Templates.xlsx`
(tick "Check only" first). Print the temporary passwords for new staff and hand them out privately.
Then set each bed's daily rate under Master data → Beds (the template has no bed price column).

## 7. Updating to a new version

1. Admin → Settings → **Back up now**.
2. Stop the service, replace the code (keep `.env` and `instance/`), run `python -m pip install -r requirements.txt`
   and `python manage.py db upgrade`, then start the service.

## 8. Before going live

- [ ] HTTPS in front of the app (Caddy; Phase 6 guide), then `HMS_HTTPS=1` in `.env`
- [ ] Nightly backup tested, and one restore tested
- [ ] All staff accounts created; leavers deactivated
- [ ] Master data checked by each department head
- [ ] A one-week trial run alongside the old system
- [ ] Security check by an independent tester

## 9. AI clinical assistant (optional)

1. Get an API key from console.anthropic.com (a paid plan is needed). The server needs internet access to api.anthropic.com.
2. Add `ANTHROPIC_API_KEY=...` to `.env` and restart the service.
3. Admin > Settings > AI clinical assistant: enter who approved sharing de-identified data (e.g. the Medical Director) and switch it on.
4. Check the hospital's DPDP Act obligations and consent wording first. Only de-identified case details are sent.

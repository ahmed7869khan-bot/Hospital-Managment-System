# Moving the HMS database from SQLite to PostgreSQL

**When to do it:** SQLite works well for one server and a few dozen staff. Move to PostgreSQL when you
have many people entering data at the same time, the database file grows past a few GB, or you want
point-in-time backups. Plan **about 1 hour** at a quiet time, such as late night. The HMS is offline for
about 10–15 minutes of that hour.

**Safety:** the move only *reads* the SQLite file. If anything goes wrong, put the old `DATABASE_URL`
line back and you are exactly where you started.

---

## 1. Install PostgreSQL (once, on the server PC)

1. Download the PostgreSQL 16 (or newer) Windows installer from https://www.postgresql.org/download/windows/ and run it.
   - Keep the defaults (port 5432) and select the **Command Line Tools**.
   - Write the `postgres` superuser password into the hospital's password register.
2. Add the tools folder to the system PATH so the HMS backup can find `pg_dump`.
   - The folder is `C:\Program Files\PostgreSQL\16\bin`.
   - Go to System Properties > Environment Variables > System variables > Path > New.
   - Restart the PC afterwards so the scheduled tasks see the new PATH.
3. Open **SQL Shell (psql)**, log in as `postgres`, and create the HMS database and its own user.
   Use a long, random password:

   ```sql
   CREATE USER hms WITH PASSWORD 'CHANGE-ME-long-random';
   CREATE DATABASE hms OWNER hms ENCODING 'UTF8' TEMPLATE template0;
   ```
4. PostgreSQL listens only on the server itself by default (`listen_addresses = 'localhost'`). That is
   what you want: the app runs on the same PC. **Do not** open port 5432 in the firewall.

## 2. Create the empty tables in PostgreSQL

Open a terminal in the HMS folder (`hospital_app`):

```powershell
$env:DISABLE_SQLALCHEMY_CEXT = "1"
$env:DATABASE_URL = "postgresql+psycopg://hms:CHANGE-ME-long-random@localhost/hms"
python manage.py db upgrade
Remove-Item Env:DATABASE_URL
```

This uses the same migrations as SQLite, so both databases have the same tables and version.

## 3. Stop the HMS and take a backup

Run these as Administrator:

```powershell
schtasks /End /TN "HMS server"
python manage.py backup
```

Users see an error page from this point until step 5. Tell the staff beforehand.

## 4. Copy the data

```powershell
$env:DISABLE_SQLALCHEMY_CEXT = "1"
python manage.py copy-database --to "postgresql+psycopg://hms:CHANGE-ME-long-random@localhost/hms"
```

The command:

- refuses if the target has no tables, is at a different version, or already has any data;
- copies every table parents-first, in **one transaction**, so the copy either finishes completely or saves nothing;
- moves the PostgreSQL id counters past the copied records;
- compares the row counts of every table and rolls back if any differ.

It ends with `DONE: N rows in M tables copied and checked.`

## 5. Switch the HMS to PostgreSQL

1. In the `.env` file, add this line. Do not put a comment on the same line.

   ```
   DATABASE_URL=postgresql+psycopg://hms:CHANGE-ME-long-random@localhost/hms
   ```
2. Start the HMS again (as Administrator): `deploy\restart_server.cmd`.
3. Check, logged in as admin:
   - a few patients, bills and lab reports open correctly;
   - registering a test patient gets the next UHID number, then **cancel or delete it**;
   - **Admin > Go-live checklist > Run restore drill** reports that the backup file is readable by
     `pg_restore` (this needs step 1.2).
4. Keep the old file `instance\hospital.db` (read-only) for at least 3 months. Do not delete it.

## Going back (if something is wrong)

Remove the `DATABASE_URL` line from `.env` and restart. The HMS uses the SQLite file again.
Anything entered while running on PostgreSQL is **not** in SQLite. Go back on the same day, or ask
for help before you do.

## Backups after the move

- `python manage.py backup` (and the 02:00 scheduled task) now runs `pg_dump` and writes `hms-YYYYMMDD-HHMMSS.dump` files.
- To restore one into a **separate test database** (never over the live one):

  ```
  createdb -U postgres hms_test
  pg_restore -U postgres -d hms_test backups\hms-....dump
  ```
- The offsite copy (`HMS_OFFSITE_DIR`, see [GO_LIVE.md](GO_LIVE.md)) copies `.dump` files just like `.db` files.

## Tested so far

- The copy command was tested from SQLite to a fresh SQLite database on a copy of the real data:
  all 66 tables came out identical, a second run was refused, and the app ran on the copy.
- The PostgreSQL-only step (moving the id counters) has **not yet been run** against a real
  PostgreSQL server. Do the whole procedure once on a test PC, or into a test database `hms_try`,
  before the real move.

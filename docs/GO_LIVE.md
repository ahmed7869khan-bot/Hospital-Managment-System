# Go-live kit

Open **Go-live checklist** in the admin menu: it checks most of this automatically and shows what is left.

## 1. HTTPS (encrypted connection)

Without HTTPS, passwords and patient data cross the network in plain text. Use **Caddy** (free, one file) in front of the app.

1. Download Caddy for Windows from https://caddyserver.com/download and put `caddy.exe` in `C:\HMS\caddy\`.
2. Staff network only: edit `deploy\Caddyfile.lan` - change `hms.cmc.local` to the name staff will type, and make that
   name point to this server (router DNS, or `C:\Windows\System32\drivers\etc\hosts` on each PC: `192.168.1.10  hms.cmc.local`).
3. Test: `C:\HMS\caddy\caddy.exe run --config deploy\Caddyfile.lan`, then open `https://hms.cmc.local` on another PC.
4. Trust the certificate once on each staff PC: on the server run `caddy trust`; copy
   `%AppData%\Caddy\pki\authorities\local\root.crt` to each PC and double-click > Install > Local Machine > Trusted Root.
5. In `.env` set:
   ```
   HMS_HTTPS=1
   HMS_HOST=127.0.0.1
   HMS_TRUSTED_PROXY=127.0.0.1
   ```
   `HMS_HOST=127.0.0.1` makes the app reachable only through Caddy (HTTPS). Restart the app.
6. Run Caddy as a service: `sc create Caddy binPath= "C:\HMS\caddy\caddy.exe run --config C:\HMS\app\deploy\Caddyfile.lan" start= auto`.

**Public website** (patients on the internet): get a domain, point it to the hospital's public IP, forward ports 80/443
to this server and use `deploy\Caddyfile.public` (free automatic certificate). It blocks staff pages from outside the
hospital network by default. Ask your IT / network person to check the firewall.

## 2. Backups

- Set `HMS_BACKUP_DIR` in `.env` to **another disk or a NAS** (not the C: drive with the database), e.g. `D:\HMS-backups`.
- Run `deploy\schedule_tasks.ps1` once (Administrator PowerShell): daily backup at 2 am, a restore drill every 4 weeks,
  and the app starting when the server starts.
- **Offsite copies (automatic):** set `HMS_OFFSITE_DIR` in `.env` to one or more folders separated by `;`. After every
  backup, the newest file is copied there, checked byte-for-byte (SHA-256), and the newest `HMS_OFFSITE_KEEP` (default 14) are kept.
  - **USB disk** (e.g. `E:\HMS-offsite`): use two disks and swap them every week. One stays plugged in and the other is kept
    **outside the building** (fire / theft). While a disk is unplugged the backup still runs; the copy catches up when it is back.
    Encrypt both with **BitLocker To Go** (right-click the drive > Turn on BitLocker). Keep the recovery key in the password register.
  - **NAS / other PC** (e.g. `\\NAS\hms-backups`): the scheduled task runs as SYSTEM, so give the **server computer account**
    (`DOMAIN\SERVERNAME$`) write access to the share, or map it with a dedicated backup user. Do not use an ordinary shared folder.
  - `python manage.py backup` prints the result for each folder, and the Go-live checklist shows a red line when no offsite
    copy has succeeded for a week.
- Moving to PostgreSQL later: see [POSTGRES.md](POSTGRES.md).

## 3. Restore drill (monthly)

Go-live checklist > **Run restore drill now** (or `python manage.py restore-drill`). It restores the newest backup into a
temporary copy, runs an integrity check, checks the database version and record counts, and starts the app on it.
The live database is never touched. The result is kept in `backups\restore_drills.log`.

## 4. If the database is damaged (real restore)

1. Stop the app (close the window / stop the "HMS server" task) and Caddy.
2. Rename `instance\hospital.db` to `hospital-damaged-<date>.db` (keep it).
3. Copy the newest good backup `backups\hms-YYYYMMDD-HHMMSS.db` to `instance\hospital.db`.
4. `python manage.py db upgrade` (no change if already current), start the app, log in, check the latest patients and bills.
5. Re-enter on paper anything done after the backup time. Write down what happened.

## 5. Before the first real patient

- [ ] Go-live checklist all green (or each red item accepted in writing by the medical director).
- [ ] Every staff member has their own account and has changed the password; shared accounts are not used.
- [ ] Master data checked by each department head (tests and ranges, tariff, medicines and stock, beds, doctors and fees).
- [ ] Disease protocols and drug interactions reviewed and approved by the medical director / pharmacist.
- [ ] Training: one session per role using the in-app **Help** page, practising on a **separate training copy**.
- [ ] Paper fallback forms printed (registration, prescription, MAR, receipt) and the power-cut plan shared; UPS on the server.
- [ ] Privacy policy and consent wording reviewed under the DPDP Act 2023; data processing approval recorded for the AI.
- [ ] First week: an IT person on site; daily check of backups and the audit log.

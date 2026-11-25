# Printer Watcher

A local web dashboard for printer status, toner, errors, and replacement history. It runs in Docker, stores its data in a local SQLite volume, and reads printer status over the LAN. Discord is optional and is used only for notifications.

## Start on a local server

1. Install Docker Engine and the Docker Compose plugin on a host that can reach the printer network over HTTP and UDP/161.
2. From the repository directory, start the app:

   ```powershell
   docker compose up
   ```

3. Open `http://localhost:8080` on the host, or `http://<server-address>:8080` from a browser on the trusted LAN.
4. Choose **Import CSV** and use `example-printers.csv`, or add printers individually. The sample CSV contains the seven IP addresses and model adapters found in the supplied screenshots; remove rows for printers you do not want to monitor.

The first run builds the image, applies database migrations, and generates an encryption key at `/data/encryption.key`. The key and database stay in the Docker volume across container restarts and recreation. No `.env`, local Python, or local Node.js installation is required.

Use `docker compose up -d` to run in the background and `docker compose down` to stop. After updating the source, use `docker compose up --build` to rebuild the image.

To customize the port or other settings, optionally copy `.env.example` to `.env`. An explicit `APP_ENCRYPTION_KEY` overrides the generated key. **Existing installations must keep their original `APP_ENCRYPTION_KEY`** so saved SNMP and Discord secrets remain readable.

The app is open to users who can reach its port. Restrict that port using your server firewall to the trusted LAN. The application itself has no login.

## Monitoring behavior

- Automatic collection tries SNMP v2c first, then a verified model web adapter if SNMP cannot provide usable information.
- Verified adapters cover HP LaserJet P2055dn, Konica Minolta bizhub 4422, Konica Minolta bizhub 758, and Ricoh IM C4510.
- A model-specific adapter can be selected while adding or editing a printer. Some printers may need the correct adapter selected because their guest landing page does not expose the model in its title.
- The default poll interval is 60 seconds; the low toner threshold is 20 percent. Both can be changed in Monitor settings.
- Unknown supply readings remain unknown; the app does not treat them as empty.
- Toner replacement suggestions require confirmation. You can also record a replacement manually.
- Configure an incoming Discord webhook in Monitor settings. The webhook is encrypted at rest and is never returned through the API.
- Standard Printer-MIB data may not be fully implemented by every model. The UI records the collection source, timestamps, and parser diagnostics.

## CSV format

Required headers: `name,address`. Optional headers: `location,collection_mode,web_adapter`.

- `collection_mode` accepts `auto`, `snmp_only`, or `web_only`.
- `web_adapter` accepts `hp_p2055`, `km_4422`, `km_758`, or `ricoh_im_c4510`.
- Imports accept UTF-8 (with or without BOM), up to 1 MiB and 500 rows. The UI previews errors and duplicates before adding rows.
- Only RFC1918 IPv4 addresses are accepted by default. Adjust `ALLOWED_NETWORKS` if your printer VLAN uses another private range.

## Data and backups

The Compose volume `printer-watcher-data` stores the database at `/data/printer-watcher.db`. Poll history and supply readings are retained for 90 days. Confirmed replacements are retained indefinitely.

Create an online SQLite backup from PowerShell:

```powershell
./scripts/backup.ps1
```

Restore an integrity-checked backup:

```powershell
./scripts/restore.ps1 -Backup ./backups/printer-watcher-20261125-120000.db
```

The backup script copies the database only. For installations using the generated key, also copy it to your secure backup location:

```powershell
docker compose cp printer-watcher:/data/encryption.key ./backups/encryption.key
```

When restoring to a new volume, restore the matching key before starting the app (or set `APP_ENCRYPTION_KEY` to that key). For installations using an explicit key, back up `.env` separately. Without the matching key, encrypted SNMP community strings and Discord settings are unusable. `docker compose down -v` deletes the data volume, including the generated key and database.

## Development and checks

Backend:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt
cd backend
ruff check app tests migrations
ruff format --check app tests migrations
pytest
```

Frontend:

```powershell
cd frontend
npm ci
npm run lint
npm run typecheck
npm run build
npx playwright install chromium
npm run test:e2e
```

Start the development UI and API in separate terminals:

```powershell
cd backend
python -m uvicorn app.main:app --reload --port 8000
```

```powershell
cd frontend
npm run dev
```

The Vite development server proxies `/api` to port 8000. Browser tests use a separate SQLite test database and never require access to the printer LAN.

## CI

GitHub Actions checks backend lint/format/tests, frontend lint/types/build/audit, Playwright browser tests, and Docker Compose startup without `.env` or a supplied encryption key. The container job runs Playwright against the built dashboard, recreates the container, and verifies that saved printer data and encrypted secrets survive. CI uses only local test data and does not send messages to a real Discord webhook.

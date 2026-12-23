# Callia for Roshod

A Bangla AI voice agent that calls factory employees with unused Roshod credit and invites them to shop at their workplace Roshod shop. Roshod staff control it from a web dashboard.

- **Dashboard:** React + Vite (`frontend/`)
- **Backend:** Python FastAPI (`backend/app/`)
- **Calling worker:** a separate Python process (`backend/worker/`)
- **Database:** PostgreSQL
- **Voice:** ElevenLabs + Twilio

## First-time setup

```bash
# Database (runs on port 5433)
/usr/lib/postgresql/16/bin/initdb -D .pgdata -U callia --auth=trust -E UTF8
/usr/lib/postgresql/16/bin/pg_ctl -D .pgdata -o "-p 5433 -k /tmp -c listen_addresses=127.0.0.1" -l .pgdata/log.txt start
createdb -h 127.0.0.1 -p 5433 -U callia callia

# Backend
cd backend
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
cp ../.env.example ../.env          # then fill in the values, including ADMIN_EMAIL and ADMIN_PASSWORD
.venv/bin/alembic upgrade head
.venv/bin/python -m scripts.seed_sample

# Frontend
cd ../frontend
npm install
```

## Run

Start the database (if it is not running):

```bash
/usr/lib/postgresql/16/bin/pg_ctl -D .pgdata -o "-p 5433 -k /tmp -c listen_addresses=127.0.0.1" -l .pgdata/log.txt start
```

Backend, in two terminals from `backend/`:

```bash
CALLS_ENABLED=true TELEPHONY=simulate .venv/bin/uvicorn app.main:app --port 8000
CALLS_ENABLED=true TELEPHONY=simulate .venv/bin/python -m worker.main
```

Frontend, from `frontend/`:

```bash
npm run dev       # http://localhost:5173
```

Or build it once with `npm run build`; the backend then serves it at http://127.0.0.1:8000.

`TELEPHONY=simulate` makes fake calls only, so no real phone rings.

## Prices

With `PRICE_SOURCE=chainlink`, branches and today's prices come from the POS database at `ANALYST_RO_URL` (read-only). With `PRICE_SOURCE=sample`, made-up data is used.

## Employees (credit lists)

With `ROSHOD_SOURCE=upload`, employees and their credit come from the lists uploaded on the **Credit lists** page (.xlsx or .csv).

- Columns: Customer ID, Name, Phone, Credit Balance, Store Code (others optional).
- Optional: Spent Credit, Employee Type (Regular buyer / Infrequent buyer / Never bought). Both can also be set on the employee's page (Edit). An empty cell keeps the value already set.
- An upload updates people with the same Customer ID and adds new ones. Tick "Replace the shop's whole list" to drop everyone else at that shop.
- On the 1st of each month all lists are deleted. Upload the new month's lists.
- Numbers that are not valid Bangladeshi mobiles are kept but never called.

## Login

There is one admin account. Its email and password are `ADMIN_EMAIL` and `ADMIN_PASSWORD` in `.env`. After changing them, restart the backend; everyone is logged out.

## Tests

```bash
createdb -h 127.0.0.1 -p 5433 -U callia callia_test   # first time only
cd backend
.venv/bin/python -m pytest -q
```

## Real calls

1. Put a public HTTPS address for the backend in `PUBLIC_BASE_URL` (a tunnel in development).
2. Fill in `TWILIO_ACCOUNT_SID` and `TWILIO_AUTH_TOKEN` in `.env`.
3. Create the agent: `.venv/bin/python -m scripts.setup_agent --apply`
4. Put only the team's own phones in `TEST_NUMBER_ALLOWLIST`.
5. Set `TELEPHONY=elevenlabs` and `CALLS_ENABLED=true`, restart, and turn calling on in the dashboard.

## Still needed

- Access to the real Roshod database (from Taz)
- Approval of the Bangla wording by the Roshod team

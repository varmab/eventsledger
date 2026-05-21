# Event Ledger API

A small FastAPI service that ingests financial `CREDIT` / `DEBIT` events,
stores them in SQLite (`eventledger.sqlite`), and exposes per-account balance
computation. Designed to be idempotent and tolerant of out-of-order arrivals.

---

## Project layout

```
eventsledger/
├── app/
│   ├── main.py        # FastAPI app + validation error handler
│   ├── routes.py      # Endpoints (events, balance)
│   ├── schemas.py     # Pydantic request/response models
│   ├── models.py      # SQLAlchemy ORM model
│   └── database.py    # SQLite engine / session
├── tests/
│   ├── conftest.py    # Isolated SQLite DB per test
│   └── test_events.py # Idempotency, ordering, balance, validation
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
└── pytest.ini
```

---

## Prerequisites

- Python 3.11+ (only needed for local, non-Docker runs)
- `pip`
- Docker + Docker Compose (only needed for the containerized run)

---

## Setup (local)

```bash
# 1. Create and activate a virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt
```

The SQLite database file (`eventledger.sqlite`) is created automatically on
first run in the project root. Override the location with the
`EVENTLEDGER_DB_PATH` environment variable if needed.

---

## Running the application

### Local (uvicorn)

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

API will be available at:

- Swagger UI: <http://localhost:8000/docs>
- ReDoc:      <http://localhost:8000/redoc>
- Health:     <http://localhost:8000/health>

### Docker

```bash
docker compose up --build
```

The compose file mounts `./data` into the container so the SQLite file
persists across container restarts at `./data/eventledger.sqlite`.

To stop:

```bash
docker compose down
```

---

## API

### `POST /events`
Submit a transaction event. Returns `201 Created` for new events and
`200 OK` for duplicate `eventId` (idempotent — original event is returned).

Request body:

```json
{
  "eventId": "evt-001",
  "accountId": "acct-123",
  "type": "CREDIT",
  "amount": 150.00,
  "currency": "USD",
  "eventTimestamp": "2026-05-15T14:02:11Z",
  "metadata": {
    "source": "mainframe-batch",
    "batchId": "B-9042"
  }
}
```

### `GET /events/{id}`
Retrieve a single event by its ID. Returns `404` if not found.

### `GET /events?account={accountId}&limit={n}&offset={n}`
List events for an account, sorted chronologically by `eventTimestamp`.
The `account` query parameter is required (`400` if missing).

Pagination query parameters (optional):

| Param | Default | Bounds | Description |
|---|---|---|---|
| `limit` | `50` | `1..200` | Max items per page |
| `offset` | `0` | `>= 0` | Items to skip |

Response shape:

```json
{
  "items": [ /* EventOut[] */ ],
  "total": 123,
  "limit": 50,
  "offset": 0
}
```

Invalid pagination values return `422`.

### `GET /accounts/{accountId}/balance`
Returns the net balance:

```
balance = sum(CREDIT.amount) - sum(DEBIT.amount)
```

Unknown accounts return `0.0`.

---

## Validation rules

Events are rejected (`422 Unprocessable Entity`) if:

- A required field is missing (`eventId`, `accountId`, `type`, `amount`,
  `currency`, `eventTimestamp`)
- `amount` is `0` or negative
- `type` is anything other than `CREDIT` or `DEBIT`
- `eventTimestamp` is not a valid ISO 8601 datetime

Validation errors return a structured body, for example:

```json
{
  "detail": "Validation failed",
  "errors": [
    { "field": "amount", "message": "Input should be greater than 0", "type": "greater_than" }
  ]
}
```

---

## Special behaviors

### Idempotency
Submitting an event with an `eventId` that already exists does **not** create
a duplicate and does **not** change the balance. The original stored event is
returned with `200 OK`.

### Out-of-order tolerance
Events can arrive in any order. `GET /events?account=...` always returns
results sorted by `eventTimestamp`, and `GET /accounts/{id}/balance` sums all
events regardless of insertion order.

### Balance computation
Computed on-demand from the events table via SQL aggregation — there is no
materialized balance to drift.

### Concurrency

Simultaneous POSTs with the same `eventId` are race-safe. The handler does an
optimistic existence check (fast path for known duplicates), then attempts the
`INSERT`. If two requests both pass the existence check and try to insert
concurrently, the `eventId` primary-key constraint guarantees only one row
lands; the loser catches `IntegrityError`, rolls back, re-reads the winner's
row, and returns it with `200`. Net result for N concurrent identical
submissions: exactly **one** row, one `201`, and `N-1` idempotent `200`s.

SQLite is configured with `journal_mode=WAL` and a 30s `busy_timeout` so
readers don't block on writers and brief lock contention doesn't surface as
errors.

---

## Running the tests

```bash
pytest
```

Each test uses an isolated temporary SQLite file (see
[tests/conftest.py](tests/conftest.py)), so tests do not touch your dev
database.

Covered cases:

- `POST /events` happy path → `201` and full response payload
- `GET /events/{id}` happy path and `404`
- Idempotency: duplicate `eventId` returns the original, no extra rows,
  balance unchanged — even if the duplicate payload differs
- Out-of-order arrival: listing is chronological; balance is correct
- Balance computation: credits minus debits, isolated per account, `0.0`
  for unknown accounts
- Validation: missing fields, zero/negative amounts, unknown types,
  malformed timestamps, missing `account` query param

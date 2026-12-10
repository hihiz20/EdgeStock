# EdgeStock

![Tests](https://github.com/hihiz20/EdgeStock/actions/workflows/tests.yml/badge.svg)

Offline-first inventory sync engine for warehouse scanners. Scans are saved locally with no network wait, queued in an outbox, and synced to a Django server when the connection returns. Retries never double-count, and simultaneous offline edits never push stock below zero.

![demo](PASTE_DEMO_VIDEO_OR_GIF_HERE)

## Problems it solves

| Problem | Solution |
|---|---|
| Wi-Fi dead zones freeze scanning | Scans write to IndexedDB instantly and queue in an outbox |
| Retries after a dropped connection double-count stock | Each scan has a client-generated UUID; the server records processed IDs and skips repeats |
| Two offline scanners take the same last item | Server locks the row, rejects scans that would go negative, and logs them for review |
| Re-downloading every item on reconnect wastes data | Cursor-based delta pull returns only rows changed since the device's last checkpoint |

## How it works

<!-- WRITE THIS YOURSELF. 1–3 sentences each, in your own words. -->

**Scanning offline:**

**Pushing (idempotency):**

**Conflicts:**

**Pulling (delta sync with a global cursor):**

**Why push before pull:**

**Retry with exponential backoff:**

## Tech stack

- **Backend:** Python, Django, PostgreSQL (SQLite fallback for quick local runs), pytest + pytest-django
- **CI:** GitHub Actions running the test suite against a PostgreSQL service on every push
- **Client:** HTML, vanilla JavaScript, IndexedDB via Dexie.js

## API

| Endpoint | Method | Description |
|---|---|---|
| `/api/sync/push/` | POST | Body: `{"mutations": [{"mutation_id", "sku", "delta"}]}`. Returns a status per mutation: `applied`, `duplicate`, `conflict`, or `rejected` |
| `/api/sync/pull/?since_version=N` | GET | Returns items changed after version `N`, plus a new `cursor` |

## Run it locally

```bash
git clone https://github.com/hihiz20/EdgeStock.git
cd EdgeStock
python3 -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Add a few items at `http://127.0.0.1:8000/admin/`, then open `http://127.0.0.1:8000/`.

**Try the conflict demo:** open the app in a normal window and an Incognito window (separate local databases, like two devices). Tick **Simulate offline** in both, scan the same item down in each, then go back online one at a time.

## Tests

```bash
python -m pytest -v
```

To run against PostgreSQL (needed for the concurrency test):

```bash
createdb edgestock
POSTGRES_DB=edgestock python -m pytest -v
```

- Duplicate retry applies only once
- Two scanners colliding on the last items: one applied, one conflict, no negative stock
- Delta pull never misses updates across items
- Unknown SKU is rejected without blocking the rest of the batch
- 10 threads hit the last item at the same moment: exactly 1 applied, 9 conflicts, stock never negative (PostgreSQL only). With the row lock removed, 8 of the 10 requests succeed and the item is oversold

See [benchmark results](benchmarks/RESULTS.md) for delta-pull savings, push throughput, and concurrency stress (including the PostgreSQL connection limit at 150 simultaneous requests).


## Limitations and next steps
- **Connection limit:** at 150 simultaneous requests, PostgreSQL's default 100-connection limit rejects some requests (they fail safely: nothing is oversold, and clients retry). Next step: connection pooling (psycopg pool or PgBouncer)
- **Load testing:** concurrency benchmarks use threads in one Python process; a multi-process load test (gunicorn + Locust) would measure real capacity
- **Push throughput:** each scan commits in its own transaction (~250 scans/sec); batching could raise this
- **Offline page load:** the page itself needs the server to load; a service worker would make it fully offline
- No authentication or per-device identity
- Conflicts are logged for review but not yet shown per item in the client


## Architecture

```mermaid
flowchart TB
    subgraph Browser["Browser (scanner device)"]
        UI["Table UI<br/>+1 / −1 buttons"]
        LOCAL["IndexedDB<br/>local_items · outbox_queue · cursor"]
        SYNC["Sync loop<br/>push → pull · exponential backoff"]
    end

    subgraph Server["Django server"]
        API["POST /push/ · GET /pull/"]
        DB[("Database<br/>InventoryItem · ProcessedMutation<br/>ConflictLog · SyncCounter")]
    end

    UI <--> LOCAL
    LOCAL <--> SYNC
    SYNC <-->|"HTTP + JSON"| API
    API <--> DB
```

### Life of one scan

```mermaid
sequenceDiagram
    participant U as User
    participant C as Browser (IndexedDB)
    participant S as Django server

    U->>C: Click −1
    C->>C: Update local_items + add to outbox (one transaction)
    Note over C: Screen shows new number instantly, row = Pending
    C->>S: POST /push/ (mutation_id, sku, delta)
    S->>S: Seen this mutation_id? → "duplicate"
    S->>S: Lock row, check stock ≥ 0
    S-->>C: "applied" or "conflict"
    C->>C: Remove answered scans from outbox
    C->>S: GET /pull/?since_version=cursor
    S-->>C: Changed items + new cursor
    C->>C: Save items (+ any unsent scans), save cursor
    Note over C: Row = Synced
```
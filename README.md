# EdgeStock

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

- **Backend:** Python, Django, SQLite (dev), pytest + pytest-django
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

- Duplicate retry applies only once
- Two scanners colliding on the last items: one applied, one conflict, no negative stock
- Delta pull never misses updates across items
- Unknown SKU is rejected without blocking the rest of the batch

## Limitations and next steps

- SQLite ignores `select_for_update()`, so row locking only takes effect on PostgreSQL; true concurrent-request tests need Postgres
- The page itself needs the server to load; a service worker would make it fully offline
- No authentication or per-device identity
- Conflicts are logged for review but not yet shown per item in the client

## Architecture

```mermaid
flowchart LR
    subgraph Browser["Browser (scanner device)"]
        UI["Table UI<br/>+1 / −1 buttons"]
        subgraph IDB["IndexedDB (Dexie)"]
            LI["local_items"]
            OB["outbox_queue"]
            META["meta (cursor)"]
        end
        SYNC["Sync loop<br/>push → pull<br/>exponential backoff"]
    end

    subgraph Server["Django server"]
        PUSH["POST /api/sync/push/"]
        PULL["GET /api/sync/pull/"]
        subgraph DB["Database"]
            INV["InventoryItem"]
            PM["ProcessedMutation"]
            CL["ConflictLog"]
            SC["SyncCounter"]
        end
    end

    UI -- "scan (one transaction)" --> LI
    UI -- "scan (one transaction)" --> OB
    LI -- "render" --> UI
    SYNC -- "read queued scans" --> OB
    SYNC -- "send batch" --> PUSH
    SYNC -- "since_version = cursor" --> PULL
    PUSH --> INV
    PUSH --> PM
    PUSH --> CL
    INV --> SC
    PULL -- "changed items + new cursor" --> SYNC
    SYNC -- "update items + cursor" --> LI
    SYNC --> META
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
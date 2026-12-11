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
<!-- Reminder: WRITE WHAT IS NECESSARY IN 1-3 or MORE -->

**Scanning offline:** When a user scans an item (clicks +1 or -1), the change is saved on the device first, not the server. The new quantity goes into local_items so the screen updates instantly, and the scan goes into outbox_queue to be sent later. The device can do the math offline because it already has the latest quantities from its last pull. Both saves happen in one transaction, so the screen never shows a change that isn't queued to be sent. 

**Pushing (idempotency):** When the device is online, it sends its queued scans to the server. Each scan has three things: a `mutation_id` (a unique ID made on the device), the `sku`, and the `delta` (+1 or −1). Networks are unreliable: sometimes the server applies a scan but the reply gets lost, so the device sends it again. The server records every `mutation_id` it has processed in `ProcessedMutation`, so when the same scan arrives twice it skips the repeat and replies "duplicate". This prevents double-counting stock.

*Example:* a scanner sends a −1 scan. The server applies it (10 → 9) and records its ID, but the Wi-Fi drops before the reply arrives. The scanner retries the same scan. The server finds the ID already recorded, skips it, and replies "duplicate". Stock stays at 9, not 8. If the first request had never reached the server, the retry would simply be applied once, so the result is correct either way.
Sending a scan twice has the same effect as sending it once. That is what *idempotent* means.

**Conflicts:** Two scanners can both take the last item while offline. When their scans reach the server, it locks that item's row first, so requests take turns: each one waits until the previous one finishes and then sees the updated quantity. If a scan would push stock below 0, the server rejects it as a conflict instead of saving a negative number, and records it in ConflictLog (scan ID, SKU, amount, reason) for a manager to review. The rejected scanner sees an alert.

Example: 1 laptop left. Scanner A's −1 is processed first: 1 → 0. Scanner B's −1 waits for A, then sees 0 and is rejected. Without the lock, both could read "1 left" at the same moment and both succeed. A test with 10 simultaneous scanners showed 8 of 10 overselling without the lock, and exactly 1 succeeding with it.


**Pulling (delta sync with a global cursor):** Pulling is how a device learns about changes made by other scanners. Every change on the server is stamped with the next number from one warehouse-wide counter (`SyncCounter`). Each device keeps a **cursor**: the highest number it has already seen, saved in IndexedDB. When pulling, the device sends its cursor, and the server returns only the items changed after it, plus a new cursor. So a device downloads only what changed, not the whole inventory.

*Example:* a device's cursor is 25. Meanwhile, two other scanners change the iPhone and the AirPods, stamped 26 and 27. The device asks "what changed after 25?" and gets back just those two items and a new cursor of 27. With 50,000 items and 1 change, this sends 0.12 KB instead of 4.85 MB.


**Why push before pull:** The device sends its own scans first, then pulls. If it pulled first, the server's numbers wouldn't include the device's unsent scans yet, so the screen would briefly jump back to old values. Pushing first means the pull returns the final state, including this device's changes and everyone else's. Any scans made during the sync stay in the outbox, and `pull()` adds them on top of the server's numbers so the screen stays correct.


**Retry with exponential backoff:** The device tries to sync every 2 seconds. If a sync fails (server down, no network), the scans stay safely in the outbox and the device waits longer before each retry: 4s, 8s, 16s, up to a maximum of 30s. This avoids flooding a struggling server with constant retries from many devices, and saves battery and data. As soon as a sync succeeds, the wait resets to 2 seconds.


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

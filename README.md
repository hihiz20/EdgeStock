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
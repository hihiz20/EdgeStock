"""
EdgeStock benchmarks: performance numbers, not pass/fail correctness tests.

Run (PostgreSQL recommended; the concurrency benchmarks need it):
    POSTGRES_DB=edgestock python -m pytest benchmarks -s

Results are written to benchmarks/RESULTS.md.

Note: requests go through Django's in-process test client, so the times measure
server-side work (Django + database), not real network latency.
"""
import platform
import statistics
import threading
import time
import uuid
from datetime import date
from pathlib import Path

import pytest
from django.db import connection
from django.test import Client

from sync_engine.models import InventoryItem, SyncCounter

PUSH_URL = "/api/sync/push/"
PULL_URL = "/api/sync/pull/"
RESULTS_FILE = Path(__file__).parent / "RESULTS.md"

results = []  # (benchmark, setup, result) rows, collected as benchmarks run


def record(benchmark, setup, result):
    results.append((benchmark, setup, result))
    print(f"\n{benchmark} | {setup} | {result}")


@pytest.fixture(scope="session", autouse=True)
def write_results_file():
    """After all benchmarks finish, write the collected rows to RESULTS.md."""
    yield
    if not results:
        return
    
    lines = [
        "# EdgeStock benchmark results",
        "",
        f"- **Date:** {date.today()}",
        f"- **Machine:** {platform.platform()} ({platform.machine()})",
        f"- **Python:** {platform.python_version()}",
        f"- **Database:** {connection.vendor}",
        "- **Method:** Django in-process test client (server-side time only, no network)",
        "- **Caveat:** concurrency runs use threads in one Python process (GIL), so latency mixes lock waits and GIL waits; use a multi-process load test (e.g. gunicorn + Locust) for real capacity limits",
        "",
        "| Benchmark | Setup | Result |",
        "| --- | --- | --- |",
    ]

    lines += [f"| {b} | {s} | {r} |" for b, s, r in results]
    RESULTS_FILE.write_text("\n".join(lines) + "\n")


def seed_items(n):
    """Create n items fast. bulk_create skips save(), so set versions and the counter by hand."""
    InventoryItem.objects.bulk_create([
        InventoryItem(sku=f"SKU-{i}", name=f"Item {i}", category="Bench",
                      quantity=100, version=i + 1)
        for i in range(n)
    ])
    SyncCounter.objects.create(pk=1, value=n)


# ---------- 1. Delta pull vs full pull ----------

@pytest.mark.parametrize("n", [1_000, 10_000, 50_000])
@pytest.mark.django_db
def test_delta_vs_full_pull(client, n):
    seed_items(n)

    t = time.perf_counter()
    full = client.get(PULL_URL, {"since_version": 0})
    full_ms = (time.perf_counter() - t) * 1000
    cursor = full.json()["cursor"]

    # One item changes
    box = {"mutations": [{"mutation_id": str(uuid.uuid4()), "sku": "SKU-42", "delta": -1}]}
    client.post(PUSH_URL, box, content_type="application/json")

    t = time.perf_counter()
    delta = client.get(PULL_URL, {"since_version": cursor})
    delta_ms = (time.perf_counter() - t) * 1000

    assert len(delta.json()["items"]) == 1

    full_kb = len(full.content) / 1024
    delta_kb = len(delta.content) / 1024
    saved = 100 * (1 - delta_kb / full_kb)
    record(
        "Delta vs full pull",
        f"{n:,} items, 1 changed",
        f"full {full_kb:,.1f} KB in {full_ms:.0f} ms · delta {delta_kb:.2f} KB in {delta_ms:.1f} ms · {saved:.3f}% less data",
    )


# ---------- 2. Push throughput ----------

@pytest.mark.django_db
def test_push_throughput(client):
    InventoryItem.objects.create(sku="BULK", name="Bulk", category="Bench", quantity=1_000_000)
    total, batch = 1_000, 100

    t = time.perf_counter()
    for _ in range(total // batch):
        box = {"mutations": [
            {"mutation_id": str(uuid.uuid4()), "sku": "BULK", "delta": -1}
            for _ in range(batch)
        ]}
        assert client.post(PUSH_URL, box, content_type="application/json").status_code == 200
    elapsed = time.perf_counter() - t

    assert InventoryItem.objects.get(sku="BULK").quantity == 1_000_000 - total
    record("Push throughput", f"{total:,} scans, batches of {batch}", f"{total / elapsed:,.0f} scans/sec")


# ---------- 3. Concurrency stress: many scanners, one last item ----------

def run_scanners(sku, scanners):
    """Fire `scanners` push requests at the same moment. Returns [(status, ms)]."""
    gate = threading.Barrier(scanners)
    out = []
    out_lock = threading.Lock()

    def worker():
        status, ms = "error", None
        try:
            box = {"mutations": [{"mutation_id": str(uuid.uuid4()), "sku": sku, "delta": -1}]}
            gate.wait(timeout=30)
            t = time.perf_counter()
            res = Client().post(PUSH_URL, box, content_type="application/json")
            ms = (time.perf_counter() - t) * 1000
            status = res.json()["results"][0]["status"]
        except Exception as e:  # record failures instead of crashing the benchmark
            status = f"error ({type(e).__name__})"
        finally:
            with out_lock:
                out.append((status, ms))
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(scanners)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    return out


@pytest.mark.skipif(connection.vendor != "postgresql", reason="Needs PostgreSQL row locks")
@pytest.mark.parametrize("scanners", [10, 50, 100, 150])
@pytest.mark.django_db(transaction=True)
def test_concurrency_stress(scanners):
    InventoryItem.objects.create(sku="LAST", name="Last", category="Bench", quantity=1)

    t = time.perf_counter()
    out = run_scanners("LAST", scanners)
    total_ms = (time.perf_counter() - t) * 1000

    statuses = [s for s, _ in out]
    applied = statuses.count("applied")
    conflicts = statuses.count("conflict")
    errors = [s for s in statuses if s.startswith("error")]
    times = sorted(ms for _, ms in out if ms is not None)

    p50 = statistics.median(times) if times else 0
    p95 = statistics.quantiles(times, n=20)[18] if len(times) >= 2 else p50

    # The safety guarantee: never oversold, even when some requests fail
    assert applied <= 1
    assert InventoryItem.objects.get(sku="LAST").quantity >= 0

    error_note = f" · {len(errors)} errors: {errors[0]}" if errors else ""
    record(
        "Concurrency stress",
        f"{scanners} scanners, 1 item left",
        f"{applied} applied · {conflicts} conflicts{error_note} · p50 {p50:.0f} ms · p95 {p95:.0f} ms · total {total_ms:.0f} ms",
    )
import uuid
import pytest
from .models import InventoryItem, ProcessedMutation, ConflictLog

import threading
from django.db import connection
from django.test import Client

PUSH_URL = "/api/sync/push/"
PULL_URL = "/api/sync/pull/"


@pytest.mark.django_db
def test_duplicate_retry_only_applies_once(client):
    item = InventoryItem.objects.create(
        sku="MBA-M5", name="MacBook Air M5", category="Computer", quantity=5
    )
    box = {
        "mutations": [
            {"mutation_id": str(uuid.uuid4()), "sku": "MBA-M5", "delta": -2},
        ]
    }

    # Same batch sent twice, like a retry after a dropped connection
    first = client.post(PUSH_URL, box, content_type="application/json")
    second = client.post(PUSH_URL, box, content_type="application/json")

    assert first.status_code == 200
    assert first.json()["results"][0]["status"] == "applied"
    assert second.json()["results"][0]["status"] == "duplicate"

    item.refresh_from_db()
    assert item.quantity == 3
    assert item.version == 2
    assert ProcessedMutation.objects.count() == 1


@pytest.mark.django_db
def test_two_scanners_collide_on_last_items(client):
    item = InventoryItem.objects.create(
        sku="MBA-M5", name="MacBook Air M5", category="Computer", quantity=2
    )
    id_a = str(uuid.uuid4())
    id_b = str(uuid.uuid4())

    # Both scanners saw 2 laptops offline and both took 2
    box_a = {"mutations": [{"mutation_id": id_a, "sku": "MBA-M5", "delta": -2}]}
    box_b = {"mutations": [{"mutation_id": id_b, "sku": "MBA-M5", "delta": -2}]}

    res_a = client.post(PUSH_URL, box_a, content_type="application/json")
    res_b = client.post(PUSH_URL, box_b, content_type="application/json")

    assert res_a.json()["results"][0]["status"] == "applied"
    assert res_b.json()["results"][0]["status"] == "conflict"

    item.refresh_from_db()
    assert item.quantity == 0       # not -2
    assert item.version == 2        # only A's change bumped it

    log = ConflictLog.objects.get()  # fails unless there's exactly 1 row
    assert str(log.mutation_id) == id_b
    assert log.sku == "MBA-M5"
    assert log.attempted_delta == -2
    assert log.reason == "Insufficient stock"

    # The ID is recorded for conflicts too, so both get counted
    assert ProcessedMutation.objects.count() == 2


def push(client, sku, delta):
    """Send one scan to the server, like a scanner would."""
    box = {"mutations": [{"mutation_id": str(uuid.uuid4()), "sku": sku, "delta": delta}]}
    return client.post(PUSH_URL, box, content_type="application/json")


@pytest.mark.django_db
def test_pull_does_not_miss_updates(client):
    InventoryItem.objects.create(sku="A", name="Item A", category="Test", quantity=10)
    InventoryItem.objects.create(sku="B", name="Item B", category="Test", quantity=10)

    # A changes 3 times, so its count runs ahead of B's
    for _ in range(3):
        push(client, "A", -1)

    # Scanner syncs and saves its checkpoint
    cursor = client.get(PULL_URL, {"since_version": 0}).json()["cursor"]

    # Then B changes once
    push(client, "B", -1)

    # Scanner pulls again and must see B's change
    items = client.get(PULL_URL, {"since_version": cursor}).json()["items"]
    assert [i["sku"] for i in items] == ["B"]


@pytest.mark.django_db
def test_unknown_sku_does_not_block_batch(client):
    item = InventoryItem.objects.create(sku="A", name="Item A", category="Test", quantity=10)
    bad_id = str(uuid.uuid4())
    box = {
        "mutations": [
            {"mutation_id": bad_id, "sku": "DOES-NOT-EXIST", "delta": -1},
            {"mutation_id": str(uuid.uuid4()), "sku": "A", "delta": -1},
        ]
    }

    res = client.post(PUSH_URL, box, content_type="application/json")

    assert res.status_code == 200
    statuses = [r["status"] for r in res.json()["results"]]
    assert statuses == ["rejected", "applied"]

    item.refresh_from_db()
    assert item.quantity == 9

    log = ConflictLog.objects.get()
    assert str(log.mutation_id) == bad_id
    assert log.reason == "Unknown SKU"

@pytest.mark.skipif(
    connection.vendor != "postgresql",
    reason="Row locks need PostgreSQL; SQLite ignores select_for_update",
)
@pytest.mark.django_db(transaction=True)
def test_concurrent_scanners_on_last_item():
    item = InventoryItem.objects.create(
        sku="LAST-1", name="Last Item", category="Test", quantity=1
    )
    scanners = 10
    gate = threading.Barrier(scanners)  # holds threads until all 10 are ready
    statuses = []
    statuses_lock = threading.Lock()   # so threads don't write to the list at once

    def scanner():
        try:
            box = {"mutations": [{"mutation_id": str(uuid.uuid4()), "sku": "LAST-1", "delta": -1}]}
            gate.wait(timeout=10)  # everyone fires at the same moment
            res = Client().post(PUSH_URL, box, content_type="application/json")
            with statuses_lock:
                statuses.append(res.json()["results"][0]["status"])
        finally:
            connection.close()  # each thread opened its own DB connection

    threads = [threading.Thread(target=scanner) for _ in range(scanners)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    item.refresh_from_db()
    assert len(statuses) == scanners               # every scanner got an answer
    assert statuses.count("applied") == 1          # exactly one winner
    assert statuses.count("conflict") == scanners - 1
    assert item.quantity == 0                      # never negative
    assert ConflictLog.objects.count() == scanners - 1
import json

from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.shortcuts import render

from .models import InventoryItem, ProcessedMutation, ConflictLog


def pull_updates(request):
    """Send the scanner every item that changed after its last checkpoint."""
    since = int(request.GET.get("since_version", 0))

    # Only items changed after the checkpoint, oldest first
    rows = InventoryItem.objects.filter(version__gt=since).order_by("version")

    results = []
    cursor = since  # If nothing changed, send the same checkpoint back
    for item in rows:
        results.append({
            "sku": item.sku,
            "name": item.name,
            "category": item.category,
            "quantity": item.quantity,
            "version": item.version,
        })
        cursor = max(cursor, item.version)  # Track the highest version sent

    # The scanner saves "cursor" and sends it back next time
    return JsonResponse({"items": results, "cursor": cursor})


@csrf_exempt  # Scanners aren't browsers, so they can't send CSRF tokens
def push_updates(request):
    """Apply a scanner's queued offline scans, one at a time."""
    if request.method != "POST":
        return JsonResponse({"error": "POST required"}, status=405)

    data = json.loads(request.body)
    mutations = data.get("mutations", [])

    results = []
    for m in mutations:
        mutation_id = m["mutation_id"]
        sku = m["sku"]
        delta = int(m["delta"])

        # Each scan saves fully or not at all
        with transaction.atomic():
            # Already handled this scan? Skip it so a retry doesn't count twice
            if ProcessedMutation.objects.filter(mutation_id=mutation_id).exists():
                results.append({"mutation_id": mutation_id, "status": "duplicate"})
                continue

            # Lock the item so no other request changes it mid-check
            # item = InventoryItem.objects.filter(sku=sku).first()
            item = InventoryItem.objects.select_for_update().filter(sku=sku).first()

            # Unknown SKU: reject this scan, but keep going with the rest of the batch
            if item is None:
                ConflictLog.objects.create(
                    mutation_id=mutation_id,
                    sku=sku,
                    attempted_delta=delta,
                    reason="Unknown SKU",
                )
                results.append({"mutation_id": mutation_id, "status": "rejected"})
                ProcessedMutation.objects.create(mutation_id=mutation_id)
                continue

            new_quantity = item.quantity + delta

            if new_quantity < 0:
                # Not enough stock: log it for a manager instead of going negative
                ConflictLog.objects.create(
                    mutation_id=mutation_id,
                    sku=sku,
                    attempted_delta=delta,
                    reason="Insufficient stock",
                )
                results.append({"mutation_id": mutation_id, "status": "conflict"})
            else:
                item.quantity = new_quantity
                item.save()  # save() also assigns the next warehouse-wide version
                results.append({
                    "mutation_id": mutation_id,
                    "status": "applied",
                    "version": item.version,
                })

            # Record the ID either way, so a retry gets "duplicate"
            ProcessedMutation.objects.create(mutation_id=mutation_id)

    return JsonResponse({"results": results})


def index(request):
    return render(request, "sync_engine/index.html")
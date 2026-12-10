from django.db import models, transaction


# One row that counts every change in the whole warehouse.
class SyncCounter(models.Model):
    value = models.PositiveBigIntegerField(default=0)

    @classmethod
    def next_value(cls):
        # Lock the counter row so two requests can't get the same number
        counter, _ = cls.objects.select_for_update().get_or_create(pk=1)
        counter.value += 1
        counter.save()
        return counter.value


# To put inventory in and inventory out
class InventoryItem(models.Model):
    sku = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=50)
    category = models.CharField(max_length=10)
    quantity = models.PositiveIntegerField(default=0)
    version = models.PositiveBigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        # Every save gets the next warehouse-wide number.
        # This covers the push view, the admin, and tests.
        with transaction.atomic():
            self.version = SyncCounter.next_value()
            super().save(*args, **kwargs)


# Idempotency Shield: Tracks processed mutation
# UUIDs to prevent duplicate retries from
# double-counting stock.
# Tracks record of scanning item twice
# whether in or out on the same item.
# Handles accidental quantity count or deduction.
class ProcessedMutation(models.Model):
    mutation_id = models.UUIDField(unique=True)
    applied_at = models.DateTimeField(auto_now_add=True)


# Audit Trail: Logs rejected outbound scans when
# concurrent offline edits exceed available stock.
# Tracks conflict when scanning out.
# If both people scans out on the same product
# at the same time
class ConflictLog(models.Model):
    mutation_id = models.UUIDField()
    sku = models.CharField(max_length=50)
    attempted_delta = models.IntegerField()
    reason = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)
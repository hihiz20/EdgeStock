from django.contrib import admin
from .models import InventoryItem, ProcessedMutation, ConflictLog


@admin.register(InventoryItem)
class InventoryItemAdmin(admin.ModelAdmin):
    list_display = ("sku", "name", "category", "quantity", "version")
    readonly_fields = ("version",)


admin.site.register(ProcessedMutation)
admin.site.register(ConflictLog)
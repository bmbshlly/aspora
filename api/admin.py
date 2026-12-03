from typing import Any

from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError

from api.models import Account, Transaction


class AccountAdminForm(forms.ModelForm):
    pan_card = forms.CharField(
        required=False,
        max_length=10,
        help_text="PAN is stored as a keyed hash; only its final four characters are retained.",
    )

    class Meta:
        model = Account
        fields = [
            "user",
            "kind",
            "name",
            "address",
            "pan_last4",
            "currency",
            "balance",
            "min_balance",
            "status",
            "last_transaction_failed_at",
            "number_of_failed_attempts",
        ]

    def clean(self) -> dict[str, Any] | None:
        cleaned = super().clean()
        if cleaned is None:
            return None
        if cleaned.get("pan_card"):
            try:
                self.instance.set_pan(cleaned["pan_card"])
            except ValidationError as exc:
                self.add_error("pan_card", exc)
        return cleaned


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    form = AccountAdminForm
    list_display = ("account_id", "name", "user", "currency", "balance", "status", "pan_last4")
    readonly_fields = (
        "account_id",
        "pan_hash",
        "created_at",
        "number_of_failed_attempts",
        "last_transaction_failed_at",
    )
    search_fields = ("name", "user__username", "user__email", "pan_last4")


@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = (
        "txn_id",
        "user",
        "account",
        "transaction_type",
        "operation_type",
        "amount",
        "currency",
        "status",
        "created_at",
    )
    readonly_fields = [field.name for field in Transaction._meta.fields]
    list_filter = ("status", "transaction_type", "operation_type", "currency")
    search_fields = ("txn_id", "user__username")

    def has_delete_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request):
        return False

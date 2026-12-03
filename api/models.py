import hashlib
import hmac
import re
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q


class Account(models.Model):
    class Kind(models.TextChoices):
        DEFAULT = "default", "Default"
        SYSTEM = "system", "System"

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        CLOSED = "CLOSED", "Closed"

    account_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="bank_account")
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.DEFAULT)
    name = models.CharField(max_length=120)
    address = models.CharField(max_length=250, blank=True)
    pan_hash = models.CharField(max_length=64, unique=True, null=True, blank=True, editable=False)
    pan_last4 = models.CharField(max_length=4, blank=True)
    currency = models.CharField(max_length=3, default="INR", validators=[RegexValidator(r"^[A-Z]{3}$")])
    balance = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0.00"))
    min_balance = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0.00"))
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    created_at = models.DateTimeField(auto_now_add=True)
    last_transaction_failed_at = models.DateTimeField(null=True, blank=True)
    number_of_failed_attempts = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(balance__gte=0), name="account_balance_nonnegative"),
            models.CheckConstraint(condition=Q(min_balance__gte=0), name="account_min_balance_nonnegative"),
            models.CheckConstraint(
                condition=Q(balance__gte=models.F("min_balance")), name="account_balance_at_minimum"
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.account_id})"

    @staticmethod
    def normalize_pan(value):
        pan = re.sub(r"\s+", "", value or "").upper()
        if not re.fullmatch(r"[A-Z]{5}[0-9]{4}[A-Z]", pan):
            raise ValidationError("PAN must use the format ABCDE1234F.")
        return pan

    def set_pan(self, value):
        pan = self.normalize_pan(value)
        self.pan_hash = hmac.new(settings.SECRET_KEY.encode(), pan.encode("ascii"), hashlib.sha256).hexdigest()
        self.pan_last4 = pan[-4:]

    @property
    def masked_pan(self):
        return f"XXXXXXXX{self.pan_last4}" if self.pan_last4 else None


class Transaction(models.Model):
    class Type(models.TextChoices):
        TRANSFER = "TRANSFER", "Transfer"
        DEPOSIT = "DEPOSIT", "Deposit"
        WITHDRAWAL = "WITHDRAWAL", "Withdrawal"
        CASH_TRANSFER = "CASH_TRANSFER", "Cash transfer"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PROCESSING = "PROCESSING", "Processing"
        SUCCESS = "SUCCESS", "Success"
        FAILED = "FAILED", "Failed"

    class Direction(models.TextChoices):
        DEBIT = "DEBIT", "Debit"
        CREDIT = "CREDIT", "Credit"

    txn_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="bank_transactions")
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="transactions")
    to_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name="incoming_transactions", null=True, blank=True
    )
    related_transaction = models.ForeignKey(
        "self", on_delete=models.PROTECT, related_name="counter_entries", null=True, blank=True
    )
    transaction_type = models.CharField(max_length=6, choices=Direction.choices)
    operation_type = models.CharField(max_length=20, choices=Type.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    currency = models.CharField(max_length=3)
    failure_code = models.CharField(max_length=40, null=True, blank=True)
    idempotency_key = models.CharField(max_length=128, blank=True)
    request_hash = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="txn_amount_positive"),
            models.UniqueConstraint(
                fields=["user", "idempotency_key"], condition=~Q(idempotency_key=""), name="unique_user_idempotency_key"
            ),
        ]

    def __str__(self):
        return f"{self.operation_type} {self.amount} {self.currency} ({self.txn_id})"

import hashlib
import json
import threading
from datetime import timedelta
from decimal import Decimal
from typing import cast

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from redis import Redis
from redis.exceptions import LockError, RedisError

from api.models import Account, Transaction
from config.settings import REDIS_URL

redis_client = Redis.from_url(REDIS_URL, decode_responses=True)


class TransactionError(Exception):
    def __init__(self, code, message, http_status=400):
        self.code = code
        self.message = message
        self.http_status = http_status
        super().__init__(message)


class BankingService:
    @staticmethod
    def request_digest(data):
        return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @classmethod
    def start_transaction(cls, user, data, idempotency_key):
        digest = cls.request_digest(data)
        lock = redis_client.lock(f"tms:debit-lock:{user.pk}", timeout=30, blocking_timeout=5, thread_local=False)
        try:
            acquired = lock.acquire()
        except RedisError as exc:
            raise TransactionError(
                "REDIS_UNAVAILABLE", "Transaction coordination is unavailable; retry shortly.", 503
            ) from exc
        if not acquired:
            raise TransactionError(
                "ACCOUNT_BUSY", "Another transaction is being processed for this account; retry shortly.", 409
            )
        stop_renewal = threading.Event()
        renewer = threading.Thread(target=cls._renew_lock, args=(lock, stop_renewal), daemon=True)
        renewer.start()
        try:
            cls._reconcile_holds(user.pk)
            if idempotency_key:
                cached = cast(str | None, redis_client.get(f"tms:idempotency:{user.pk}:{idempotency_key}"))
                if cached:
                    cached_result = json.loads(cached)
                    if cached_result["request_hash"] != digest:
                        raise TransactionError(
                            "IDEMPOTENCY_KEY_REUSED",
                            "This idempotency key was already used for a different request.",
                            409,
                        )
            txn, replayed = cls._process_transaction(user, data, idempotency_key)
            if idempotency_key:
                redis_client.setex(
                    f"tms:idempotency:{user.pk}:{idempotency_key}",
                    604800,
                    json.dumps({"request_hash": digest, "txn_id": str(txn.pk), "status": txn.status}),
                )
            return txn, replayed
        except RedisError as exc:
            raise TransactionError(
                "REDIS_UNAVAILABLE", "Transaction coordination is unavailable; retry shortly.", 503
            ) from exc
        finally:
            stop_renewal.set()
            renewer.join(timeout=1)
            try:
                lock.release()
            except (LockError, RedisError):
                pass

    @staticmethod
    def _renew_lock(lock, stop_event):
        while not stop_event.wait(10):
            try:
                lock.extend(30, replace_ttl=True)
            except (LockError, RedisError):
                return

    @staticmethod
    def _reconcile_holds(user_id):
        pattern = f"tms:debit-hold:{user_id}:*"
        for key in redis_client.scan_iter(match=pattern):
            txn_id = key.rsplit(":", 1)[-1]
            status = Transaction.objects.filter(pk=txn_id).values_list("status", flat=True).first()
            if status is None or status in (Transaction.Status.SUCCESS, Transaction.Status.FAILED):
                redis_client.delete(key)

    @classmethod
    def _process_transaction(cls, user, data, idempotency_key):
        operation = data["operation_type"]
        amount = Decimal(data["amount"])
        if operation in (Transaction.Type.DEPOSIT, Transaction.Type.CASH_TRANSFER) and not user.is_staff:
            raise TransactionError(
                "OPERATION_NOT_ALLOWED", "Deposits and cash transfers require staff authorization.", 403
            )
        recipient_id = data.get("to_account_id")
        digest = cls.request_digest(data)
        with transaction.atomic():
            if idempotency_key:
                existing = Transaction.objects.filter(user=user, idempotency_key=idempotency_key).first()
                if existing:
                    if existing.request_hash != digest:
                        raise TransactionError(
                            "IDEMPOTENCY_KEY_REUSED",
                            "This idempotency key was already used for a different request.",
                            409,
                        )
                    return existing, True
            account_id = Account.objects.filter(user=user).values_list("account_id", flat=True).first()
            if account_id is None:
                raise TransactionError("ACCOUNT_NOT_FOUND", "No account is linked to this user.", 404)
            lock_ids = [account_id]
            recipient_uuid = None
            if operation == Transaction.Type.TRANSFER:
                try:
                    from uuid import UUID

                    recipient_uuid = UUID(str(recipient_id))
                except (ValueError, TypeError, AttributeError):
                    raise TransactionError(
                        "INVALID_RECIPIENT_ID", "to_account_id must be a valid account UUID."
                    ) from None
                lock_ids.append(recipient_uuid)
            locked_accounts = {
                item.pk: item
                for item in Account.objects.select_for_update().filter(pk__in=lock_ids).order_by("account_id")
            }
            account = locked_accounts.get(account_id)
            if account is None:
                raise TransactionError("ACCOUNT_NOT_FOUND", "No account is linked to this user.", 404)
            if account.status != Account.Status.ACTIVE:
                raise TransactionError("ACCOUNT_CLOSED", "The account is not active.", 403)
            recipient = None
            if operation == Transaction.Type.TRANSFER:
                if not recipient_id:
                    raise TransactionError("RECIPIENT_REQUIRED", "to_account_id is required for a transfer.")
                if recipient_uuid is None:
                    raise TransactionError("INVALID_RECIPIENT_ID", "to_account_id must be a valid account UUID.")
                recipient = locked_accounts.get(recipient_uuid)
                if recipient is None or recipient.status != Account.Status.ACTIVE:
                    raise TransactionError(
                        "RECIPIENT_NOT_FOUND", "The recipient account was not found or is not active.", 404
                    )
                if recipient.pk == account.pk:
                    raise TransactionError("SAME_ACCOUNT", "A transfer must use a different recipient account.")
                if recipient.currency != account.currency:
                    raise TransactionError(
                        "CURRENCY_MISMATCH", "Sender and recipient accounts must use the same currency."
                    )
            elif operation not in (
                Transaction.Type.DEPOSIT,
                Transaction.Type.WITHDRAWAL,
                Transaction.Type.CASH_TRANSFER,
            ):
                raise TransactionError(
                    "INVALID_OPERATION", "operation_type must be TRANSFER, DEPOSIT, WITHDRAWAL, or CASH_TRANSFER."
                )
            direction = (
                Transaction.Direction.CREDIT if operation == Transaction.Type.DEPOSIT else Transaction.Direction.DEBIT
            )
            txn = Transaction.objects.create(
                user=user,
                account=account,
                to_account=recipient,
                transaction_type=direction,
                operation_type=operation,
                status=Transaction.Status.PROCESSING,
                amount=amount,
                currency=account.currency,
                idempotency_key=idempotency_key,
                request_hash=digest,
            )
            hold_key = f"tms:debit-hold:{user.pk}:{txn.pk}"
            if direction == Transaction.Direction.DEBIT:
                hold_values = cast(
                    list[str | None],
                    redis_client.mget(list(redis_client.scan_iter(match=f"tms:debit-hold:{user.pk}:*"))),
                )
                reserved = sum(
                    (Decimal(value) for value in hold_values if value),
                    Decimal("0.00"),
                )
                redis_client.setex(hold_key, 3600, str(amount))
                updated = Account.objects.filter(
                    account_id=account.pk,
                    status=Account.Status.ACTIVE,
                    balance__gte=F("min_balance") + amount + reserved,
                ).update(balance=F("balance") - amount)
                if not updated:
                    cls._record_failure(account, txn, "INSUFFICIENT_FUNDS")
                    redis_client.delete(hold_key)
                    return txn, False
            else:
                Account.objects.filter(account_id=account.pk).update(balance=F("balance") + amount)
            completed_at = timezone.now()
            if recipient is not None:
                Account.objects.filter(account_id=recipient.pk).update(balance=F("balance") + amount)
                credit = Transaction.objects.create(
                    user=recipient.user,
                    account=recipient,
                    to_account=account,
                    related_transaction=txn,
                    transaction_type=Transaction.Direction.CREDIT,
                    operation_type=operation,
                    status=Transaction.Status.SUCCESS,
                    amount=amount,
                    currency=account.currency,
                    failure_code=None,
                    completed_at=completed_at,
                )
                Transaction.objects.filter(pk=credit.pk).update(created_at=txn.created_at)
            Account.objects.filter(account_id=account.pk).update(
                number_of_failed_attempts=0, last_transaction_failed_at=None
            )
            txn.status = Transaction.Status.SUCCESS
            txn.completed_at = completed_at
            txn.save(update_fields=["status", "completed_at"])
            redis_client.delete(hold_key)
            return txn, False

    @staticmethod
    def _record_failure(account, txn, code):
        now = timezone.now()
        count = (
            0
            if account.last_transaction_failed_at and now - account.last_transaction_failed_at > timedelta(minutes=10)
            else account.number_of_failed_attempts
        )
        Account.objects.filter(pk=account.pk).update(
            number_of_failed_attempts=count + 1, last_transaction_failed_at=now
        )
        txn.status = Transaction.Status.FAILED
        txn.failure_code = code
        txn.completed_at = now
        txn.save(update_fields=["status", "failure_code", "completed_at"])

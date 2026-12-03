import base64
import binascii
import json
import re
from decimal import Decimal, InvalidOperation
from typing import cast
from uuid import UUID

from django.contrib.auth import authenticate, get_user_model
from django.db import IntegrityError, transaction
from django.db.models import CharField
from django.http import JsonResponse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from redis import Redis

from api.models import Account, Transaction
from api.services import BankingService, TransactionError
from config.settings import REDIS_URL


class APIView(View):
    http_method_names = ["get", "post", "head", "options"]

    def dispatch(self, request, *args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Basic "):
            return JsonResponse(
                {"success": False, "code": "AUTH_REQUIRED", "message": "Use HTTP Basic authentication."}, status=401
            )
        try:
            username, password = base64.b64decode(auth_header[6:], validate=True).decode().split(":", 1)
        except (ValueError, UnicodeDecodeError, binascii.Error):
            return JsonResponse(
                {"success": False, "code": "INVALID_AUTH", "message": "Invalid Basic authentication header."},
                status=401,
            )
        request.api_user = authenticate(request, username=username, password=password)
        if not request.api_user or not request.api_user.is_active:
            return JsonResponse(
                {"success": False, "code": "INVALID_CREDENTIALS", "message": "Username or password is incorrect."},
                status=401,
            )
        return super().dispatch(request, *args, **kwargs)

    def http_method_not_allowed(self, request, *args, **kwargs):
        return JsonResponse(
            {
                "success": False,
                "code": "METHOD_NOT_ALLOWED",
                "message": "This HTTP method is not supported for this endpoint.",
            },
            status=405,
        )

    @staticmethod
    def error(code, message, status):
        return JsonResponse({"success": False, "code": code, "message": message}, status=status)

    @staticmethod
    def account_for(user):
        try:
            return Account.objects.get(user=user)
        except Account.DoesNotExist:
            return None


@method_decorator(csrf_exempt, name="dispatch")
class AccountProvisionView(APIView):
    http_method_names = ["post", "options"]

    def post(self, request):
        if not request.api_user.is_staff:
            return self.error("STAFF_REQUIRED", "Staff authorization is required to create accounts.", 403)
        try:
            data = json.loads(request.body or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self.error("INVALID_JSON", "Request body must be valid JSON.", 400)
        if not isinstance(data, dict):
            return self.error("INVALID_BODY", "Request body must be a JSON object.", 400)

        username = data.get("username")
        password = data.get("password")
        name = data.get("name")
        address = data.get("address")
        if (
            not isinstance(username, str)
            or not username.strip()
            or not isinstance(password, str)
            or not password.strip()
            or not isinstance(name, str)
            or not name.strip()
            or not isinstance(address, str)
            or not address.strip()
        ):
            return self.error("REQUIRED_FIELDS", "username, password, name, and address are required.", 400)
        username = username.strip()
        name = name.strip()
        address = address.strip()
        User = get_user_model()
        username_field = User._meta.get_field(User.USERNAME_FIELD)
        name_field = Account._meta.get_field("name")
        address_field = Account._meta.get_field("address")
        if not (
            isinstance(username_field, CharField)
            and isinstance(name_field, CharField)
            and isinstance(address_field, CharField)
        ):
            raise TypeError("Account usernames, names, and addresses must use character fields.")
        username_max_length = username_field.max_length
        if username_max_length is not None and len(username) > username_max_length:
            return self.error("INVALID_USERNAME", "username is too long.", 400)
        name_max_length = name_field.max_length
        address_max_length = address_field.max_length
        if (name_max_length is not None and len(name) > name_max_length) or (
            address_max_length is not None and len(address) > address_max_length
        ):
            return self.error("INVALID_ACCOUNT_DETAILS", "name or address is too long.", 400)

        currency = data.get("currency", "INR")
        if not isinstance(currency, str) or not re.fullmatch(r"[A-Za-z]{3}", currency):
            return self.error("INVALID_CURRENCY", "currency must be a three-letter ISO code.", 400)
        currency = currency.upper()
        amounts = {}
        for field in ("balance", "min_balance"):
            value = data.get(field)
            if (
                not isinstance(value, (str, int))
                or isinstance(value, bool)
                or not re.fullmatch(r"(?:0|[1-9]\d{0,15})(?:\.\d{1,2})?", str(value))
            ):
                return self.error(
                    "INVALID_AMOUNT", f"{field} must be a nonnegative decimal with up to 2 decimal places.", 400
                )
            try:
                amounts[field] = Decimal(str(value))
            except InvalidOperation:
                return self.error("INVALID_AMOUNT", f"{field} must be a valid decimal.", 400)
        if amounts["min_balance"] > amounts["balance"]:
            return self.error("MIN_BALANCE_EXCEEDS_BALANCE", "min_balance cannot exceed balance.", 400)

        if User.objects.filter(**{User.USERNAME_FIELD: username}).exists():
            return self.error("USERNAME_EXISTS", "This username is already in use.", 409)
        try:
            with transaction.atomic():
                user = User.objects.create_user(**{User.USERNAME_FIELD: username, "password": password})
                account = Account.objects.create(
                    user=user,
                    name=name,
                    address=address,
                    currency=currency,
                    balance=amounts["balance"],
                    min_balance=amounts["min_balance"],
                    kind=Account.Kind.DEFAULT,
                )
        except IntegrityError:
            return self.error("USERNAME_EXISTS", "This username is already in use.", 409)

        return JsonResponse(
            {
                "success": True,
                "code": "ACCOUNT_CREATED",
                "message": "Account created successfully.",
                "data": {
                    "account_id": str(account.account_id),
                    "username": user.get_username(),
                    "name": account.name,
                    "kind": account.kind,
                    "currency": account.currency,
                    "balance": str(account.balance),
                    "min_balance": str(account.min_balance),
                },
            },
            status=201,
        )


@method_decorator(csrf_exempt, name="dispatch")
class StartTransactionView(APIView):
    http_method_names = ["post", "options"]

    def post(self, request):
        try:
            data = json.loads(request.body or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self.error("INVALID_JSON", "Request body must be valid JSON.", 400)
        if not isinstance(data, dict):
            return self.error("INVALID_BODY", "Request body must be a JSON object.", 400)
        operation = data.get("operation_type")
        amount_text = data.get("amount")
        if operation not in Transaction.Type.values:
            return self.error(
                "INVALID_OPERATION", "operation_type must be TRANSFER, DEPOSIT, WITHDRAWAL, or CASH_TRANSFER.", 400
            )
        if (
            not isinstance(amount_text, (str, int))
            or isinstance(amount_text, bool)
            or not re.fullmatch(r"(?:0|[1-9]\d{0,15})(?:\.\d{1,2})?", str(amount_text))
        ):
            return self.error("INVALID_AMOUNT", "amount must be a positive decimal with up to 2 decimal places.", 400)
        amount = Decimal(str(amount_text))
        if amount <= 0:
            return self.error("INVALID_AMOUNT", "amount must be greater than 0.", 400)
        if operation == Transaction.Type.TRANSFER and not data.get("to_account_id"):
            return self.error("RECIPIENT_REQUIRED", "to_account_id is required for a transfer.", 400)
        if operation == Transaction.Type.TRANSFER:
            try:
                UUID(str(data["to_account_id"]))
            except (ValueError, TypeError, AttributeError):
                return self.error("INVALID_RECIPIENT_ID", "to_account_id must be a valid account UUID.", 400)
        account = self.account_for(request.api_user)
        if not account:
            return self.error("ACCOUNT_NOT_FOUND", "No account is linked to this user.", 404)
        try:
            txn, replayed = BankingService.start_transaction(
                request.api_user,
                {"operation_type": operation, "amount": str(amount), "to_account_id": data.get("to_account_id")},
                request.headers.get("Idempotency-Key", "")[:128],
            )
        except TransactionError as exc:
            return self.error(exc.code, exc.message, exc.http_status)
        if txn.status == Transaction.Status.FAILED:
            balance = Account.objects.get(pk=account.pk).balance
            return JsonResponse(
                {
                    "success": False,
                    "code": "INSUFFICIENT_FUNDS",
                    "message": "Insufficient funds: transaction would breach the account minimum balance.",
                    "data": {"txn_id": str(txn.txn_id), "status": txn.status, "balance": str(balance)},
                },
                status=409,
            )
        return JsonResponse(
            {
                "success": True,
                "code": "TRANSACTION_REPLAYED" if replayed else "TRANSACTION_SUCCESS",
                "message": "Request already processed." if replayed else "Transaction completed successfully.",
                "data": {
                    "txn_id": str(txn.txn_id),
                    "status": txn.status,
                    "operation_type": txn.operation_type,
                    "amount": str(txn.amount),
                    "currency": txn.currency,
                    "balance": str(Account.objects.get(pk=account.pk).balance),
                },
            },
            status=200 if replayed else 201,
        )


class TransactionStatusView(APIView):
    http_method_names = ["get", "options"]

    def get(self, request, txn_id):
        try:
            txn = Transaction.objects.get(txn_id=UUID(txn_id), user=request.api_user)
        except (ValueError, Transaction.DoesNotExist):
            return self.error("TRANSACTION_NOT_FOUND", "Transaction was not found.", 404)
        return JsonResponse(
            {
                "success": True,
                "code": "TRANSACTION_STATUS",
                "message": "Transaction status retrieved.",
                "data": {
                    "txn_id": str(txn.txn_id),
                    "status": txn.status,
                    "operation_type": txn.operation_type,
                    "transaction_type": txn.transaction_type,
                    "amount": str(txn.amount),
                    "currency": txn.currency,
                    "failure_code": txn.failure_code,
                    "created_at": txn.created_at.isoformat(),
                    "completed_at": txn.completed_at.isoformat() if txn.completed_at else None,
                },
            }
        )


class BalanceView(APIView):
    http_method_names = ["get", "options"]

    def get(self, request):
        account = self.account_for(request.api_user)
        if not account:
            return self.error("ACCOUNT_NOT_FOUND", "No account is linked to this user.", 404)
        if account.status != Account.Status.ACTIVE:
            return self.error("ACCOUNT_CLOSED", "The account is not active.", 403)
        return JsonResponse(
            {
                "success": True,
                "code": "BALANCE_RETRIEVED",
                "message": "Account balance retrieved successfully.",
                "data": {
                    "account_id": str(account.account_id),
                    "currency": account.currency,
                    "balance": str(account.balance),
                    "min_balance": str(account.min_balance),
                    "available_balance": str(account.balance - account.min_balance),
                    "status": account.status,
                },
            }
        )


ITEMS_KEY = "aspora:items"
redis_client = Redis.from_url(REDIS_URL, decode_responses=True)


def health(request):
    from redis.exceptions import RedisError

    try:
        redis_client.ping()
        redis_status = "connected"
    except RedisError:
        redis_status = "disconnected"
    return JsonResponse(
        {
            "success": redis_status == "connected",
            "code": "HEALTHY" if redis_status == "connected" else "REDIS_UNAVAILABLE",
            "message": "Service is healthy." if redis_status == "connected" else "Redis is unavailable.",
            "redis": redis_status,
        },
        status=200 if redis_status == "connected" else 503,
    )


def items(request):
    if request.method != "GET":
        return JsonResponse(
            {"success": False, "code": "METHOD_NOT_ALLOWED", "message": "Only GET is supported."}, status=405
        )
    try:
        records = cast(dict[str, str], redis_client.hgetall(ITEMS_KEY))
        return JsonResponse(
            {
                "success": True,
                "code": "ITEMS_RETRIEVED",
                "message": "Items retrieved.",
                "items": [json.loads(value) for value in records.values()],
            }
        )
    except Exception:
        return JsonResponse(
            {"success": False, "code": "REDIS_UNAVAILABLE", "message": "Redis is unavailable."}, status=503
        )


def item_detail(request, item_id):
    if request.method != "GET":
        return JsonResponse(
            {"success": False, "code": "METHOD_NOT_ALLOWED", "message": "Only GET is supported."}, status=405
        )
    try:
        record = cast(str | None, redis_client.hget(ITEMS_KEY, item_id))
    except Exception:
        return JsonResponse(
            {"success": False, "code": "REDIS_UNAVAILABLE", "message": "Redis is unavailable."}, status=503
        )
    if record is None:
        return JsonResponse({"success": False, "code": "ITEM_NOT_FOUND", "message": "Item not found."}, status=404)
    return JsonResponse(json.loads(record))

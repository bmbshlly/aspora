import base64
import json
from decimal import Decimal
from io import StringIO
from typing import TypedDict
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db.models.signals import post_migrate
from django.test import TestCase, override_settings
from django.urls import reverse

from api.models import Account, Transaction


class AuthHeader(TypedDict):
    HTTP_AUTHORIZATION: str


class BankingAPITests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="client", password="client-password")
        self.account = Account.objects.create(user=self.user, name="Client", currency="INR", balance=Decimal("1000.00"))
        self.recipient_user = User.objects.create_user(username="recipient", password="recipient-password")
        self.recipient = Account.objects.create(user=self.recipient_user, name="Recipient", currency="INR")
        token = base64.b64encode(b"client:client-password").decode()
        self.auth: AuthHeader = {"HTTP_AUTHORIZATION": f"Basic {token}"}

    def test_balance_requires_auth_and_returns_decimal_strings(self):
        self.assertEqual(self.client.get(reverse("account-balance")).status_code, 401)
        response = self.client.get(reverse("account-balance"), **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["balance"], "1000.00")

    def test_deposit_and_idempotent_replay(self):
        self.user.is_staff = True
        self.user.save(update_fields=["is_staff"])
        payload = {"operation_type": "DEPOSIT", "amount": "25.50"}
        response = self.client.post(
            reverse("transaction-start"),
            json.dumps(payload),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="deposit-1",
            **self.auth,
        )
        self.assertEqual(response.status_code, 201)
        txn_id = response.json()["data"]["txn_id"]
        replay = self.client.post(
            reverse("transaction-start"),
            json.dumps(payload),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="deposit-1",
            **self.auth,
        )
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json()["data"]["txn_id"], txn_id)
        self.account.refresh_from_db()
        self.assertEqual(self.account.balance, Decimal("1025.50"))
        self.assertEqual(Transaction.objects.count(), 1)

    def test_deposit_requires_staff_authorization(self):
        response = self.client.post(
            reverse("transaction-start"),
            json.dumps({"operation_type": "DEPOSIT", "amount": "1.00"}),
            content_type="application/json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["code"], "OPERATION_NOT_ALLOWED")

    def test_withdrawal_rejects_minimum_balance_breach_and_records_failure(self):
        payload = {"operation_type": "WITHDRAWAL", "amount": "1000.01"}
        response = self.client.post(
            reverse("transaction-start"), json.dumps(payload), content_type="application/json", **self.auth
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["code"], "INSUFFICIENT_FUNDS")
        self.assertEqual(response.json()["data"]["status"], "FAILED")
        self.assertTrue(response.json()["data"]["txn_id"])
        self.account.refresh_from_db()
        self.assertEqual(self.account.balance, Decimal("1000.00"))
        self.assertEqual(self.account.number_of_failed_attempts, 1)
        self.assertEqual(Transaction.objects.get().status, Transaction.Status.FAILED)

    def test_transfer_updates_both_balances_and_status_is_owner_scoped(self):
        payload = {"operation_type": "TRANSFER", "amount": "125.00", "to_account_id": str(self.recipient.pk)}
        idempotency_key = f"transfer-test-{uuid4()}"
        response = self.client.post(
            reverse("transaction-start"),
            json.dumps(payload),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=idempotency_key,
            **self.auth,
        )
        self.assertEqual(response.status_code, 201)
        txn_id = response.json()["data"]["txn_id"]
        replay = self.client.post(
            reverse("transaction-start"),
            json.dumps(payload),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=idempotency_key,
            **self.auth,
        )
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json()["data"]["txn_id"], txn_id)
        status = self.client.get(reverse("transaction-status", args=[txn_id]), **self.auth)
        self.assertEqual(status.json()["data"]["status"], "SUCCESS")
        self.account.refresh_from_db()
        self.recipient.refresh_from_db()
        self.assertEqual(self.account.balance, Decimal("875.00"))
        self.assertEqual(self.recipient.balance, Decimal("125.00"))
        entries = Transaction.objects.filter(operation_type=Transaction.Type.TRANSFER).order_by("transaction_type")
        self.assertEqual(entries.count(), 2)
        debit = entries.get(transaction_type=Transaction.Direction.DEBIT)
        credit = entries.get(transaction_type=Transaction.Direction.CREDIT)
        self.assertEqual(str(debit.txn_id), txn_id)
        self.assertEqual(debit.account, self.account)
        self.assertEqual(credit.account, self.recipient)
        self.assertEqual(credit.to_account, self.account)
        self.assertEqual(credit.related_transaction, debit)
        self.assertEqual(credit.user, self.recipient_user)
        self.assertEqual(credit.amount, debit.amount)
        self.assertEqual(credit.status, debit.status)
        self.assertEqual(credit.completed_at, debit.completed_at)
        self.assertEqual(credit.created_at, debit.created_at)
        self.assertEqual(credit.idempotency_key, "")
        self.assertEqual(entries.count(), 2)

    def test_invalid_amount_is_rejected(self):
        response = self.client.post(
            reverse("transaction-start"),
            json.dumps({"operation_type": "DEPOSIT", "amount": "1.009"}),
            content_type="application/json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["code"], "INVALID_AMOUNT")

    def test_invalid_transfer_recipient_is_rejected(self):
        response = self.client.post(
            reverse("transaction-start"),
            json.dumps({"operation_type": "TRANSFER", "amount": "1.00", "to_account_id": "bad-id"}),
            content_type="application/json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["code"], "INVALID_RECIPIENT_ID")

    def test_staff_can_create_account_with_initial_and_minimum_balance(self):
        User = get_user_model()
        User.objects.create_user(username="staff", password="staff-password", is_staff=True)
        auth: AuthHeader = {"HTTP_AUTHORIZATION": "Basic " + base64.b64encode(b"staff:staff-password").decode()}
        response = self.client.post(
            "/api/accounts/",
            json.dumps(
                {
                    "username": "john",
                    "password": "john-temporary-password",
                    "name": "John",
                    "address": "MG Road, Bengaluru, Karnataka 560001",
                    "balance": "10000.00",
                    "min_balance": "500.00",
                }
            ),
            content_type="application/json",
            **auth,
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["data"]["username"], "john")
        self.assertEqual(response.json()["data"]["balance"], "10000.00")
        account = Account.objects.get(user__username="john")
        self.assertEqual(account.kind, Account.Kind.DEFAULT)
        self.assertEqual(account.min_balance, Decimal("500.00"))

    def test_account_creation_rejects_minimum_above_balance(self):
        User = get_user_model()
        User.objects.create_user(username="staff", password="staff-password", is_staff=True)
        auth: AuthHeader = {"HTTP_AUTHORIZATION": "Basic " + base64.b64encode(b"staff:staff-password").decode()}
        response = self.client.post(
            "/api/accounts/",
            json.dumps(
                {
                    "username": "invalid-user",
                    "password": "temporary-password",
                    "name": "Invalid User",
                    "address": "Bengaluru, Karnataka",
                    "balance": "900.00",
                    "min_balance": "1000.00",
                }
            ),
            content_type="application/json",
            **auth,
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(User.objects.filter(username="invalid-user").exists())

    def test_account_creation_is_staff_only(self):
        response = self.client.post(
            "/api/accounts/",
            json.dumps(
                {
                    "username": "unauthorized-user",
                    "password": "temporary-password",
                    "name": "Unauthorized User",
                    "address": "Bengaluru, Karnataka",
                    "balance": "1000.00",
                    "min_balance": "500.00",
                }
            ),
            content_type="application/json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(get_user_model().objects.filter(username="unauthorized-user").exists())


@override_settings(DEBUG=True)
class BootstrapDemoCommandTests(TestCase):
    def test_bootstrap_creates_two_funded_accounts_without_transactions(self):
        output = StringIO()

        call_command("bootstrap_demo", stdout=output)

        User = get_user_model()
        admin = User.objects.get(username="admin")
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)
        self.assertTrue(admin.check_password("admin"))
        users = User.objects.filter(username__in=("john_demo", "sandy_demo"))
        self.assertEqual(users.count(), 2)
        self.assertTrue(all(user.check_password("demo-pass-123") for user in users))
        accounts = Account.objects.filter(user__in=users)
        self.assertEqual(accounts.count(), 2)
        self.assertEqual(
            dict(accounts.values_list("user__username", "balance")),
            {"john_demo": Decimal("10000.00"), "sandy_demo": Decimal("7500.00")},
        )
        self.assertEqual(Account.objects.count(), 2)
        self.assertEqual(Transaction.objects.count(), 0)
        self.assertIn("no transactions were created", output.getvalue())
        self.assertIn("john_demo:", output.getvalue())
        self.assertIn("sandy_demo:", output.getvalue())
        self.assertIn("admin / admin", output.getvalue())

    def test_post_migrate_seeds_demo_accounts(self):
        Account.objects.all().delete()
        get_user_model().objects.all().delete()

        app_config = apps.get_app_config("api")
        post_migrate.send(sender=app_config, app_config=app_config, apps=apps, using="default")

        self.assertEqual(Account.objects.count(), 2)
        self.assertTrue(get_user_model().objects.get(username="admin").check_password("admin"))

    @override_settings(DEBUG=False)
    def test_bootstrap_is_disabled_when_debug_is_off(self):
        Account.objects.all().delete()
        get_user_model().objects.all().delete()

        with self.assertRaises(CommandError):
            call_command("bootstrap_demo", stdout=StringIO())

        self.assertFalse(get_user_model().objects.filter(username="admin").exists())

    def test_bootstrap_is_idempotent_and_does_not_reset_accounts(self):
        call_command("bootstrap_demo", stdout=StringIO())
        john = Account.objects.get(user__username="john_demo")
        john.balance = Decimal("750.00")
        john.save(update_fields=["balance"])
        admin = get_user_model().objects.get(username="admin")
        admin.set_password("custom-admin-password")
        admin.save(update_fields=["password"])
        txn = Transaction.objects.create(
            user=john.user,
            account=john,
            transaction_type=Transaction.Direction.DEBIT,
            operation_type=Transaction.Type.WITHDRAWAL,
            status=Transaction.Status.SUCCESS,
            amount=Decimal("10.00"),
            currency="INR",
        )

        call_command("bootstrap_demo", stdout=StringIO())

        john.refresh_from_db()
        admin.refresh_from_db()
        self.assertEqual(john.balance, Decimal("750.00"))
        self.assertTrue(admin.check_password("custom-admin-password"))
        self.assertTrue(Transaction.objects.filter(pk=txn.pk).exists())
        self.assertEqual(Transaction.objects.count(), 1)

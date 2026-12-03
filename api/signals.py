from decimal import Decimal
from typing import TypedDict

from django.conf import settings
from django.contrib.auth import get_user_model

from api.models import Account


class DemoAccount(TypedDict):
    username: str
    email: str
    name: str
    address: str
    balance: Decimal


DEMO_ACCOUNTS: tuple[DemoAccount, ...] = (
    {
        "username": "john_demo",
        "email": "john@example.test",
        "name": "John Demo",
        "address": "Bengaluru, Karnataka",
        "balance": Decimal("10000.00"),
    },
    {
        "username": "sandy_demo",
        "email": "sandy@example.test",
        "name": "Sandy Demo",
        "address": "Mumbai, Maharashtra",
        "balance": Decimal("7500.00"),
    },
)
DEMO_PASSWORD = "demo-pass-123"  # nosec B105
ADMIN_PASSWORD = "admin"  # nosec B105


def seed_local_demo_data(sender: object, using: str, **kwargs: object) -> None:
    if not settings.DEBUG:
        return

    User = get_user_model()
    users = User._default_manager.db_manager(using)
    admin, created = users.get_or_create(
        username="admin",
        defaults={"email": "admin@localhost", "is_staff": True, "is_superuser": True, "is_active": True},
    )
    if created:
        admin.set_password(ADMIN_PASSWORD)
        admin.save(using=using, update_fields=["password"])
    else:
        changed_fields = []
        if not admin.is_staff:
            admin.is_staff = True
            changed_fields.append("is_staff")
        if not admin.is_superuser:
            admin.is_superuser = True
            changed_fields.append("is_superuser")
        if not admin.is_active:
            admin.is_active = True
            changed_fields.append("is_active")
        if changed_fields:
            admin.save(using=using, update_fields=changed_fields)

    accounts = Account.objects.using(using)
    for demo in DEMO_ACCOUNTS:
        if accounts.count() >= 2:
            break

        user, created = users.get_or_create(
            username=demo["username"],
            defaults={"email": demo["email"], "is_active": True},
        )
        if created:
            user.set_password(DEMO_PASSWORD)
            user.save(using=using, update_fields=["password"])

        accounts.get_or_create(
            user_id=user.pk,
            defaults={
                "name": demo["name"],
                "address": demo["address"],
                "currency": "INR",
                "balance": demo["balance"],
                "min_balance": Decimal("500.00"),
            },
        )

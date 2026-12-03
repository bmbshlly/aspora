from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from api.models import Account
from api.signals import seed_local_demo_data


class Command(BaseCommand):
    help = "Create local admin and demo users/accounts if they do not exist."

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("bootstrap_demo is available only when DEBUG is enabled.")

        seed_local_demo_data(sender=self, using="default")
        admin = get_user_model().objects.get(username="admin")
        if admin.check_password("admin"):
            self.stdout.write(self.style.SUCCESS("Local admin portal login is ready: admin / admin"))
        else:
            self.stdout.write(self.style.SUCCESS("Admin portal user is ready; its existing password was preserved."))
        self.stdout.write(self.style.SUCCESS("Demo accounts are ready (no transactions were created):"))
        for username in ("john_demo", "sandy_demo"):
            account = Account.objects.filter(user__username=username).first()
            if account is not None:
                self.stdout.write(f"{username}: {account.account_id}")
        self.stdout.write("Local demo password: demo-pass-123")

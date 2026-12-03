import django.db.models.deletion
from django.db import migrations, models


def add_credit_entries(apps, schema_editor):
    Transaction = apps.get_model("api", "Transaction")
    db_alias = schema_editor.connection.alias
    transfers = Transaction.objects.using(db_alias).filter(
        operation_type="TRANSFER",
        transaction_type="DEBIT",
        status="SUCCESS",
        to_account__isnull=False,
    )
    for debit in transfers.iterator():
        recipient = debit.to_account
        credit = Transaction.objects.using(db_alias).filter(
            user_id=recipient.user_id,
            account_id=recipient.pk,
            to_account_id=debit.account_id,
            transaction_type="CREDIT",
            operation_type="TRANSFER",
            status=debit.status,
            amount=debit.amount,
            currency=debit.currency,
            completed_at=debit.completed_at,
            created_at=debit.created_at,
            related_transaction__isnull=True,
        ).first()
        if credit is None:
            credit = Transaction.objects.using(db_alias).create(
                user_id=recipient.user_id,
                account_id=recipient.pk,
                to_account_id=debit.account_id,
                transaction_type="CREDIT",
                operation_type="TRANSFER",
                status=debit.status,
                amount=debit.amount,
                currency=debit.currency,
                completed_at=debit.completed_at,
            )
            Transaction.objects.using(db_alias).filter(pk=credit.pk).update(created_at=debit.created_at)
        Transaction.objects.using(db_alias).filter(pk=credit.pk).update(related_transaction_id=debit.pk)


class Migration(migrations.Migration):
    dependencies = [("api", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="transaction",
            name="related_transaction",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="counter_entries",
                to="api.transaction",
            ),
        ),
        # Keep credit rows on rollback; add_credit_entries reuses them if reapplied.
        migrations.RunPython(add_credit_entries, migrations.RunPython.noop),
    ]

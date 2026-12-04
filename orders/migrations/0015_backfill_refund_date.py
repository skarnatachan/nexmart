from django.db import migrations
from django.db.models import F


def backfill_refund_date(apps, schema_editor):
    RefundRequest = apps.get_model("orders", "RefundRequest")
    RefundRequest.objects.update(refund_date=F("created_at"))


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0014_alter_refundrequest_options"),
    ]

    operations = [
        migrations.RunPython(backfill_refund_date, noop),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("payments", "0010_saved_cards"),
    ]

    operations = [
        migrations.AddField(
            model_name="refund",
            name="resolved_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="refund",
            name="resolved_by_type",
            field=models.CharField(
                blank=True,
                choices=[
                    ("doctor", "Doctor"),
                    ("admin", "Admin user"),
                    ("system", "System"),
                ],
                default="",
                max_length=10,
            ),
        ),
        migrations.AddField(
            model_name="refund",
            name="resolved_by_uuid",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="refund",
            name="resolution_note",
            field=models.CharField(blank=True, default="", max_length=500),
        ),
    ]

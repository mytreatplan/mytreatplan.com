"""A subscription's last day of sale (epic-catalogue story 5.18, mytp-core 0.42.0): one
nullable, read-only column, filled by the snapshot apply.

Nullable, so the previous release can still apply a snapshot while this one is being
deployed (it leaves the column empty: no limit). Every release applies the admin site's
current snapshot again at its first pull (integration.config), which fills the column."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('catalogue', '0010_bank_details_and_gateway_countries'),
    ]

    operations = [
        migrations.AddField(
            model_name='subscription',
            name='sold_until',
            field=models.DateField(null=True),
        ),
    ]

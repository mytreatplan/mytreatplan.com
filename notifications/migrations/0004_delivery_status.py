from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0003_assignment_proposal'),
    ]

    operations = [
        migrations.AddField(
            model_name='message',
            name='provider_id',
            field=models.CharField(blank=True, db_index=True, max_length=64),
        ),
        migrations.AddField(
            model_name='message',
            name='delivery_status',
            field=models.CharField(blank=True, max_length=20),
        ),
    ]

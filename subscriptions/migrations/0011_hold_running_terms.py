# epic-subscriptions 8.14 (user decision 2026-11-30): every running standard paid record
# (Advanced or Premium, not manual, with an end date, not expired) gets the copy of the
# terms its term holds (`HeldTerms`), taken from today's catalogue row of its
# `subscription_id`, only when that row is still of the record's tier and standard: today's
# holders are protected at once from a row removed or changed later. A record whose row is
# already gone or changed gets none (it is priced as before: the group's Basic, logged). A
# term that already has a copy is left as it is. Historical models only; the copy's shape is
# `subscriptions.models.terms_of`'s, written out here so later code changes never change this
# migration. Going back needs nothing (0010 drops the table).
import copy
import uuid

from django.db import migrations
from django.utils import timezone

PAID_TIERS = ('advanced', 'premium')
BATCH_SIZE = 500


def _text(value):
    return None if value is None else str(value)


def terms_of(row):
    return {
        'id': str(row.pk), 'tier': row.tier, 'manual': bool(row.manual), 'code': row.code,
        'texts': copy.deepcopy(row.texts or {}),
        'country_group_id': _text(row.country_group_id),
        'products': (None if row.products is None
                     else [str(product) for product in row.products]),
        'discounts': (None if row.discounts is None
                      else {category: str(percent)
                            for category, percent in row.discounts.items()}),
        'tps_discount_percent': _text(row.tps_discount_percent),
        'tps_in_house_discount_percent': _text(row.tps_in_house_discount_percent),
        'price_currency': row.price_currency or '',
        'monthly_amount': _text(row.monthly_amount),
        'upfront_amount': _text(row.upfront_amount),
        'call_extras': copy.deepcopy(row.call_extras or {}),
        'included_cases': copy.deepcopy(row.included_cases),
        'active': bool(row.active),
    }


def hold_running_terms(apps, schema_editor):
    alias = schema_editor.connection.alias
    record_model = apps.get_model('subscriptions', 'DoctorSubscription')
    held_model = apps.get_model('subscriptions', 'HeldTerms')
    row_model = apps.get_model('catalogue', 'Subscription')
    records = (record_model._base_manager.using(alias)
               .filter(manual=False, tier__in=PAID_TIERS, ends_on__isnull=False,
                       subscription_id__isnull=False)
               .exclude(status='expired').order_by('pk'))
    rows = {row.pk: row for row in row_model._base_manager.using(alias).filter(
        pk__in=set(records.values_list('subscription_id', flat=True)))}
    held = set(held_model._base_manager.using(alias).values_list('record_id', 'started_on'))
    now = timezone.now()
    batch = []
    for record in records.iterator():
        row = rows.get(record.subscription_id)
        if (row is None or row.tier != record.tier or row.manual
                or (record.pk, record.started_on) in held):
            continue
        batch.append(held_model(
            id=uuid.uuid4(), record_id=record.pk, subscription_id=row.pk,
            started_on=record.started_on, ends_on=record.ends_on, terms=terms_of(row),
            created_at=now))
        if len(batch) >= BATCH_SIZE:
            held_model._base_manager.using(alias).bulk_create(batch)
            batch = []
    if batch:
        held_model._base_manager.using(alias).bulk_create(batch)


class Migration(migrations.Migration):

    dependencies = [
        ('catalogue', '0010_bank_details_and_gateway_countries'),
        ('subscriptions', '0010_held_terms'),
    ]

    operations = [
        migrations.RunPython(hold_running_terms, migrations.RunPython.noop),
    ]

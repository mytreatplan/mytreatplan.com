"""The configuration snapshot's `catalogue` section, applied (registered with
integration.config.register_section_applier by catalogue.apps; run inside the snapshot
apply's transaction, so a failure keeps the previous catalogue).

The tables are replaced by the section's rows, inactive ones too: a deactivated product
stays, marked inactive, readable for the orders that refer to it. A snapshot without the
section (an admin site before mytp-core 0.12.0) empties them. What this release does not
know is skipped, as the contract says readers do: a product of an unknown category or a
currency `Money` does not take, a subscription of an unknown tier.

Products in full (epic-catalogue entry 5, mytp-core 0.20.0): a product's public texts per
language, code and validity dates are stored as sent. A snapshot of an admin site before
0.20.0 has none of them and still applies: the product's name is then its English text,
its former category (`tps`, `other`) is read as the new one (`tps_branded`,
`uncategorised`), and a subscription's absent in-house discount is 0.

The release before entry 5 skipped the products of the new categories. Every release
applies the admin site's current snapshot again at its first pull, whatever its version
(integration.config: the state row records which release applied it), so what a previous
release skipped or did not store is stored then.

Add-ons, quantities, calls and costs (epic-catalogue entry 6, mytp-core 0.21.0): the
section's add-ons replace the stored ones (none in a snapshot of an admin site before
0.21.0; one whose fixed amount is in a currency `Money` does not take is skipped), and a
product's size, per-unit quantity range, calls and cost links are stored as sent (absent:
no size, one per line, no calls, no links). The snapshot's `provider_costs` section has
its own applier, `apply_provider_costs`: the provider products and their dated costs
replace the stored ones (a snapshot without the section empties them: no costs; a
provider product in a currency `Money` does not take is skipped). The release before
entry 6 stored none of this; the first pull of the next release does (as above).

Subscriptions in full (epic-catalogue entry 8, mytp-core 0.22.0): the section's
`subscriptions` (the standard ones) and `manual_subscriptions` (none in a snapshot of an
admin site before 0.22.0) are stored in one table, the manual ones marked. A
subscription's code, texts, linked products, discounts per product category, own price
and call extras are stored as sent. A snapshot of an admin site before 0.22.0 has none
of them and still applies: the linked products and the discounts map are then None, so
every product is offered under each subscription and the two TPS discounts apply, as
before. A subscription whose own price is in a currency `Money` does not take is
skipped (never stored as free). The release before entry 8 stored none of this; the
first pull of the next release does (as above): no migration clears the applied
version.

Billing companies and billing rules (epic-catalogue entry 9, mytp-core 0.23.0): the
section's `billing_companies` and `billing_rules` replace the stored ones (none in a
snapshot of an admin site before 0.23.0, or of one where none was typed yet: the resolver
then offers every linked product, in every currency, as before). Every rule is stored as
sent, also one of a category or in a currency this release does not know: it then offers
nothing, which is the safe reading. After the rows are stored, the region's company is
compared with the region profile's (catalogue.billing): a difference is a warning in the
log, never a refusal. The release before entry 9 stored none of this; the first pull of
the next release does (as above).

Vouchers (epic-catalogue entry 10, mytp-core 0.24.0): the snapshot's top-level `vouchers`
list has its own applier, `apply_vouchers`: the vouchers replace the stored ones, inactive
ones too. The admin site sends a portal only its region's; one of another region is
skipped all the same (a warning with the count, never a code). A snapshot without the
list (an admin site before 0.24.0, or a region without vouchers) empties the table. A
voucher of a type or a currency this release does not know is stored as sent, and is not
usable (catalogue.resolver.voucher_state).

Snapshot rules (epic-catalogue entry 11): these appliers write only while
integration.config applies a snapshot (integration.snapshot_tables); called anywhere
else, their first write raises ReadOnlyTable.

Per region (epic-catalogue entry 16, mytp-core 0.25.0): a country group, a billing
company and a product carry the region they belong to. The admin site sends this region
only its own; a record of another region (`region` other than settings.REGION) is skipped
all the same, with what hangs from a skipped group (its subscriptions, of both lists, and
its rules), a rule naming a skipped company, and a skipped product's id in a
subscription's linked products: one warning with the counts, never a name. A record
without a region (an admin site before 0.25.0) is this region's, as before. Whether the
section had a billing rules list, an empty one too (rules exist, none of them this
region's: nothing is offered), is stored in `CatalogueState` (read by
catalogue.resolver.has_billing_rules)."""
import logging

from django.conf import settings

from mytp_core.money import CURRENCIES

from . import billing
from .models import (AddOn, BillingCompany, BillingRule, CatalogueState, CountryGroup,
                     Product, ProviderCost, ProviderProduct, Subscription, Voucher)

logger = logging.getLogger('catalogue.applier')


def _texts(product):
    """The stored texts map of a contract product: its texts as sent, or its name as the
    English text (an admin site before mytp-core 0.20.0)."""
    if product.texts is None:
        return {Product.ENGLISH: {'name': product.name, 'description': ''}}
    return _texts_of(product.texts)


def _category(product):
    return Product.LEGACY_CATEGORIES.get(product.category, product.category)


def _rule_category(rule):
    return Product.LEGACY_CATEGORIES.get(rule.category, rule.category)


def _texts_of(texts):
    return {language: {'name': text.name, 'description': text.description}
            for language, text in texts.items()}


def _links(product):
    return [{'provider_product': str(link.provider_product), 'quantity': link.quantity,
             'monthly': link.monthly} for link in product.cost_links or ()]


def _percent(value):
    return format(value, 'f')


def _subscription(subscription, manual, foreign=frozenset()):
    """The row of a contract subscription, standard or `manual`: what it carries as
    sent, but the ids of `foreign` (products of another region) in its linked products;
    what is absent (an admin site before mytp-core 0.22.0) as None for the linked
    products and the discounts map (every product, the two former discounts), no code,
    no texts, no price, no call extras; the included cases as sent (mytp-core 0.27.0),
    None when absent; the last day of sale as sent (mytp-core 0.42.0), None when absent."""
    price = subscription.price
    return Subscription(
        id=subscription.id, tier=subscription.tier,
        country_group_id=subscription.country_group,
        tps_discount_percent=subscription.tps_discount_percent,
        tps_in_house_discount_percent=subscription.in_house_discount_percent,
        manual=manual, code=subscription.code,
        texts={} if subscription.texts is None else _texts_of(subscription.texts),
        products=(None if subscription.products is None
                  else [str(product) for product in subscription.products
                        if product not in foreign]),
        discounts=(None if subscription.discounts is None
                   else {category: _percent(percent)
                         for category, percent in subscription.discounts.items()}),
        price_currency=price.currency if price else '',
        monthly_amount=price and price.monthly, upfront_amount=price and price.upfront,
        call_extras={
            category: ({'extra_calls': extras.extra_calls} if extras.minutes is None
                       else {'extra_calls': extras.extra_calls, 'minutes': extras.minutes})
            for category, extras in (subscription.call_extras or {}).items()},
        included_cases=(None if subscription.included_cases is None
                        else dict(subscription.included_cases)),
        sold_until=subscription.sold_until,
        active=subscription.active)


def _mine(record):
    """Whether a contract group, company or product is this region's: its region is
    settings.REGION, or it has none (an admin site before mytp-core 0.25.0)."""
    return record.region is None or record.region == settings.REGION


def _of_this_region(section):
    """`section` with only this region's records (`_mine`) and what hangs from them, and
    the counts of what was left out: {what: count}, the zero counts left out."""
    groups = [group for group in section.country_groups if _mine(group)]
    products = [product for product in section.products if _mine(product)]
    companies = [company for company in section.billing_companies or () if _mine(company)]
    kept_groups = {group.id for group in groups}
    kept_companies = {company.id for company in companies}
    subscriptions = {
        name: [subscription for subscription in getattr(section, name) or ()
               if subscription.country_group in kept_groups]
        for name in ('subscriptions', 'manual_subscriptions')}
    rules = [rule for rule in section.billing_rules or ()
             if rule.country_group in kept_groups and rule.company in kept_companies]
    skipped = {
        'country groups': len(section.country_groups) - len(groups),
        'products': len(section.products) - len(products),
        'billing companies': len(section.billing_companies or ()) - len(companies),
        'subscriptions': sum(len(getattr(section, name) or ()) - len(kept)
                             for name, kept in subscriptions.items()),
        'billing rules': len(section.billing_rules or ()) - len(rules)}
    foreign = {product.id for product in section.products if not _mine(product)}
    return (groups, products, companies, subscriptions, rules, foreign,
            {what: count for what, count in skipped.items() if count})


def apply(section):
    """Replace the catalogue with `section` (mytp-core's CatalogueSection, or None).
    Returns the log line's summary: the stored row counts, never the contents."""
    # The rows with a foreign key first.
    BillingRule.objects.all().delete()
    BillingCompany.objects.all().delete()
    Subscription.objects.all().delete()
    Product.objects.all().delete()
    CountryGroup.objects.all().delete()
    AddOn.objects.all().delete()
    CatalogueState.objects.all().delete()
    if section is None:
        return 'no catalogue section'
    groups, products, companies, subscriptions, rules, foreign, skipped = (
        _of_this_region(section))
    if skipped:
        logger.warning('config snapshot: records of another region skipped: %s',
                       ', '.join(f'{count} {what}' for what, count in skipped.items()))
    CatalogueState.objects.create(billing_rules_listed=section.billing_rules is not None)
    CountryGroup.objects.bulk_create(
        CountryGroup(id=group.id, name=group.name, countries=sorted(group.countries),
                     catch_all=group.catch_all, active=group.active)
        for group in groups)
    Product.objects.bulk_create(
        Product(id=product.id, name=product.name, texts=_texts(product), code=product.code,
                category=_category(product), net_amount=product.net_price.amount,
                currency=product.net_price.currency, valid_from=product.valid_from,
                valid_to=product.valid_to, size=product.size or '',
                min_quantity=product.per_unit and product.per_unit.min_quantity,
                max_quantity=product.per_unit and product.per_unit.max_quantity,
                calls=product.calls and product.calls.count,
                call_minutes=product.calls and product.calls.minutes,
                cost_links=_links(product), active=product.active)
        for product in products
        if _category(product) in Product.CATEGORIES
        and product.net_price.currency in CURRENCIES)
    Subscription.objects.bulk_create(
        _subscription(subscription, manual, foreign)
        for manual, kept in ((False, subscriptions['subscriptions']),
                             (True, subscriptions['manual_subscriptions']))
        for subscription in kept
        if subscription.tier in Subscription.TIERS
        and (subscription.price is None or subscription.price.currency in CURRENCIES))
    AddOn.objects.bulk_create(
        AddOn(id=add_on.id, code=add_on.code, texts=_texts_of(add_on.texts),
              amount=add_on.amount and add_on.amount.amount,
              currency=add_on.amount.currency if add_on.amount else '',
              percent=add_on.percent, categories=list(add_on.categories),
              sizes=None if add_on.sizes is None else list(add_on.sizes),
              active=add_on.active)
        for add_on in section.add_ons or ()
        if add_on.amount is None or add_on.amount.currency in CURRENCIES)
    BillingCompany.objects.bulk_create(
        BillingCompany(id=company.id, code=company.code, legal_name=company.legal_name,
                       address=company.address, country=company.country,
                       time_zone=company.time_zone,
                       company_number=company.company_number or '',
                       vat_number=company.vat_number or '',
                       tax_number=company.tax_number or '',
                       bank_account_holder=company.bank_account_holder or '',
                       iban=company.iban or '', bic=company.bic or '',
                       bank_name=company.bank_name or '',
                       sepa_creditor_id=company.sepa_creditor_id or '',
                       active=company.active)
        for company in companies)
    BillingRule.objects.bulk_create(
        BillingRule(id=rule.id, country_group_id=rule.country_group,
                    category=_rule_category(rule), company_id=rule.company,
                    vat_percent=rule.vat_percent,
                    exemption_text=rule.exemption_text or '',
                    reverse_charge_text=rule.reverse_charge_text or '',
                    gateways=list(rule.gateways),
                    gateway_countries={gateway: list(countries) for gateway, countries
                                       in (rule.gateway_countries or {}).items()},
                    currency=rule.currency,
                    available=rule.available, active=rule.active)
        for rule in rules)
    mismatch = billing.profile_mismatch()
    if mismatch:
        logger.warning('config snapshot: %s', mismatch)
    summary = (f'catalogue: {CountryGroup.objects.count()} country groups, '
               f'{Product.objects.count()} products, {Subscription.objects.count()} '
               f'subscriptions, {AddOn.objects.count()} add-ons')
    companies, rules = BillingCompany.objects.count(), BillingRule.objects.count()
    if companies or rules:
        # Only once the admin site sends them: the line of before otherwise.
        summary += f', {companies} billing companies, {rules} billing rules'
    return summary


def apply_provider_costs(section):
    """Replace the provider products and their costs with `section` (mytp-core's
    ProviderCostsSection, or None: an admin site before 0.19.0, so no costs). Returns
    the log line's summary: counts only."""
    ProviderCost.objects.all().delete()
    ProviderProduct.objects.all().delete()
    if section is None:
        return 'no provider costs section'
    known = [product for product in section.products if product.currency in CURRENCIES]
    ProviderProduct.objects.bulk_create(
        ProviderProduct(id=product.id, code=product.code, currency=product.currency,
                        active=product.active)
        for product in known)
    ProviderCost.objects.bulk_create(
        ProviderCost(product_id=product.id, valid_from=cost.valid_from,
                     valid_to=cost.valid_to, face=cost.face, discounted=cost.discounted)
        for product in known for cost in product.costs)
    return (f'provider costs: {ProviderProduct.objects.count()} provider products, '
            f'{ProviderCost.objects.count()} costs')


def apply_vouchers(vouchers):
    """Replace the vouchers with `vouchers` (mytp-core's list of `Voucher`, or None: no
    voucher for this region, or an admin site before 0.24.0). A voucher of another region
    than this deployment's (settings.REGION) is skipped with a warning. Returns the log
    line's summary: counts only."""
    Voucher.objects.all().delete()
    if vouchers is None:
        return 'no vouchers'
    mine = [voucher for voucher in vouchers if voucher.region == settings.REGION]
    skipped = len(vouchers) - len(mine)
    if skipped:
        logger.warning('config snapshot: %s voucher(s) of another region skipped', skipped)
    Voucher.objects.bulk_create(
        Voucher(id=voucher.id, code=voucher.code, type=voucher.type,
                amount=voucher.amount.amount, currency=voucher.amount.currency,
                client=voucher.client, valid_from=voucher.valid_from,
                valid_to=voucher.valid_to, active=voucher.active)
        for voucher in mine)
    return f'vouchers: {Voucher.objects.count()}'

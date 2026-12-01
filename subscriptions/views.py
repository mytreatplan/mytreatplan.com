"""The doctor's upgrade screen (epic-subscriptions entry 2, user decisions 2026-11-14).

- `upgrade` (`/<lang>/upgrade/`): the levels of the doctor's country group with their net
  prices and "+ VAT where applicable", the current level marked, a button on each higher
  level and "Not now" to the welcome page. A doctor on a manual subscription sees its
  name as the current level, the standard levels for information, no buttons and
  "Continue". Signup sends a new doctor here once; any signed-in doctor may come back.
  Nothing on offer (no country group, a group that sells neither Advanced nor Premium, a
  staff account): redirected to the welcome page.
- `upgrade_purchase` (`/<lang>/upgrade/<level>/`, entry 5, user decisions 2026-11-26):
  the purchase page of a level a Basic doctor can upgrade to (any other level is 404).
  GET shows the periods with their net prices and "+ VAT where applicable" (monthly, a
  12-month commitment, only when `service.monthly_possible`; a year upfront) and an
  optional subscription voucher code. POST calls `service.purchase`, which owns the rules
  (periods offered, voucher with the year upfront only, the open order, saving the card
  whenever a gateway of the doctor can, who may buy) and creates the order; the view sends
  the doctor to its checkout; an order a voucher covers in
  full is paid at once and goes to its return page. A refusal (a period not offered, a
  voucher refused, no payment method) shows the page again with the message and the
  typed code, and creates nothing. A doctor with an open subscription order goes to its
  checkout (no second order); a manual record goes back to `upgrade`.
- Mid-term upgrade to Premium (epic-subscriptions 8.8, user decisions 2026-11-29): for an
  Advanced doctor, `upgrade_purchase` of Premium is a confirmation (`service.upgrade_quote`):
  an annual payer sees the amount for the remaining months (+ VAT where applicable) and the
  end date, kept; a monthly payer sees Premium's monthly fee and the next charge date, and
  that nothing is charged now. POST calls `service.upgrade`: the annual payer goes to the
  checkout of the upgrade order, the monthly payer back to `upgrade`, now on Premium. A doctor
  who cannot upgrade now goes back to `upgrade` with the service's reason; a voucher is
  refused.
- Annual renewals (epic-subscriptions 8.6, user decisions 2026-11-27): under "Your current
  level" a doctor on a running annual subscription (`service.renewal_info`) sees the renewal
  date, the saved card's last 4 or "payment link" and a Turn off / Turn on button (a POST to
  `upgrade_auto_renew`, calling `service.set_auto_renew` with the shown version); within the
  last 30 days of the term, "Renew now" opens `upgrade_purchase` for the same level in
  renewal mode: a year upfront only, with the voucher field; POST calls
  `service.renew_now`, which owns the rules (a forged POST outside the window is refused).
- Monthly charges (epic-subscriptions 8.7, user decisions 2026-11-28): a monthly payer sees
  the next charge date, the card and the same Turn off / Turn on button (off: they keep
  paying until the commitment ends, then Basic); no "Renew now".
- Cancellation and downgrade (epic-subscriptions 8.9, user decisions 2026-11-30): cancelling
  is turning automatic renewal off. The screen warns, per period, before (next to the Turn
  off button, and in the confirmation dialog it opens: static/js/dialog.js; without JS the
  button posts at once) and while it is off: the subscription ends on its end date and the
  account moves to Basic. A Premium doctor sees "Switch to Advanced at renewal" on the
  Advanced card (a POST to `upgrade_downgrade`, calling `service.set_downgrade` with the shown
  version), then the renewal block names the next level with an Undo, until the renewal is
  made. "Renew now" renews at the level chosen.

Everything about the subscription comes from `subscriptions.service.upgrade_options`;
the prices are the catalogue's (AD-16), shown with the `money` filter. A level is named
as `subscriptions.levels.level_name` names it (the upgrade reminder shares it).
"""
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.formats import date_format
from django.utils.translation import get_language, gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from catalogue import pricing
from payments import service as payments
from payments.views import refusal_message

from . import service
from .levels import level_name as _name

MONTHLY, UPFRONT = service.MONTHLY, service.UPFRONT
VOUCHER_LENGTH = 40


def _level(level, language):
    """A listed level as the template shows it."""
    return {
        'tier': level.tier,
        'name': _name(level.subscription, level.tier, language),
        'description': level.subscription.description_in(language),
        'free': level.free, 'monthly': level.monthly, 'upfront': level.upfront,
        'current': level.current, 'can_upgrade': level.can_upgrade,
        'can_downgrade': level.can_downgrade,
    }


@login_required
def upgrade(request):
    options = service.upgrade_options(request.user)
    if not options.on_offer:
        return redirect('welcome')
    language = get_language()
    renewal = service.renewal_info(request.user)
    return render(request, 'subscriptions/upgrade.html', {
        'current_name': _name(options.subscription, options.tier, language),
        'manual': options.manual,
        'levels': [_level(level, language) for level in options.levels],
        'renewal': renewal,
        'next_name': (_name(renewal.next_subscription, renewal.renews_as, language)
                      if renewal is not None else ''),
    })


def downgrade_refusal_message(reason):
    """What the doctor reads when the service refuses to switch their next term to a lower
    level, or to undo it (`service.DowngradeRefused.reason`)."""
    messages_by_reason = {
        service.DOWNGRADE_NOT_SOLD: _('This level is not offered for your country now.'),
        service.DOWNGRADE_PAST_DUE: _('Your last monthly payment is overdue. Please pay it '
                                      'before changing your subscription.'),
        service.DOWNGRADE_RENEWAL_PENDING: _('Your renewal is already made: the level of '
                                             'your next term can no longer be changed '
                                             'online. Please contact us.'),
        service.DOWNGRADE_ALREADY: _('You have already chosen this level for your renewal.'),
        service.DOWNGRADE_NOT_CHOSEN: _('There is no change of level to undo.'),
    }
    return messages_by_reason.get(
        reason, _('Your subscription cannot be changed online now. Please contact us.'))


@login_required
@require_http_methods(['POST'])
def upgrade_downgrade(request):
    """Choose Advanced for the next term (`downgrade=on`) or undo it, at the version the
    screen showed; the rules are the service's."""
    on = request.POST.get('downgrade') == 'on'
    try:
        version = int(request.POST.get('version', ''))
    except ValueError:
        version = -1
    try:
        service.set_downgrade(request.user, on, expected_version=version)
    except service.StaleVersion:
        messages.error(request, _('Your subscription changed meanwhile. Please try again.'))
    except service.DowngradeRefused as refused:
        messages.error(request, downgrade_refusal_message(refused.reason))
    except (service.ChangeRefused, service.ManualLocked, service.RecordGone):
        messages.error(request, _('Your subscription cannot be changed online now. Please '
                                  'contact us.'))
    else:
        info = service.renewal_info(request.user)
        name = _name(info.next_subscription, info.renews_as, get_language()) if info else ''
        if on and info is not None:
            messages.success(request, _('From %(date)s, when it renews, your subscription '
                                        'is %(name)s.') % {
                'date': date_format(info.ends_on + timedelta(days=1), 'DATE_FORMAT'),
                'name': name})
        else:
            messages.success(request, _('Your subscription renews as %(name)s.') % {
                'name': name})
    return redirect('upgrade')


@login_required
@require_http_methods(['POST'])
def upgrade_auto_renew(request):
    """Turn auto-renew on (`auto_renew=on`) or off, at the version the screen showed; the
    rules are the service's."""
    on = request.POST.get('auto_renew') == 'on'
    try:
        version = int(request.POST.get('version', ''))
    except ValueError:
        version = -1
    try:
        service.set_auto_renew(request.user, on, expected_version=version)
    except service.StaleVersion:
        messages.error(request, _('Your subscription changed meanwhile. Please try again.'))
    except (service.ChangeRefused, service.RecordGone):
        messages.error(request, _('Automatic renewal cannot be changed now.'))
    else:
        messages.success(request, _('Automatic renewal is on.') if on
                         else _('Automatic renewal is off.'))
    return redirect('upgrade')


def _periods(level, monthly_possible):
    """The periods the doctor may buy `level` for, as the page offers them."""
    periods = []
    if level.monthly is not None and monthly_possible:
        periods.append({'value': MONTHLY, 'price': level.monthly})
    if level.upfront is not None:
        periods.append({'value': UPFRONT, 'price': level.upfront})
    return periods


@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def upgrade_purchase(request, level):
    options = service.upgrade_options(request.user)
    if not options.on_offer:
        return redirect('welcome')
    renewal = service.renewal_info(request.user)
    # Epic-subscriptions 8.9: "Renew now" links to the level of the next term (`renews_as`);
    # the held level's URL opens the same page.
    if renewal is not None and level in (renewal.tier, renewal.renews_as):
        return _renewal(request, renewal)
    if not options.can_switch:
        return redirect('upgrade')
    if options.tier in service.PAID_TIERS:
        return _midterm(request, options, level)
    found = options.level(level)
    if found is None or not found.can_upgrade:
        raise Http404('not a level this doctor can upgrade to')
    pending = service.open_purchase(request.user)
    if pending is not None:
        return redirect('checkout', pk=pending.pk)
    monthly_possible = service.monthly_possible(request.user)
    periods = _periods(found, monthly_possible)
    if request.method == 'POST':
        return _purchase(request, found, periods)
    return _page(request, found, periods)


def _renewal(request, renewal):
    """The purchase page in renewal mode ("Renew now"): the held level, a year upfront
    only, the voucher field. Outside the last 30 days of the term, back to `upgrade`."""
    if not renewal.can_renew_now:
        return redirect('upgrade')
    pending = service.open_purchase(request.user)
    if pending is not None:
        return redirect('checkout', pk=pending.pk)
    language = get_language()
    # Epic-subscriptions 8.9: the level the next term is bought at (Advanced when chosen).
    row, tier = renewal.next_subscription, renewal.renews_as
    level = {'tier': tier, 'name': _name(row, tier, language),
             'description': row.description_in(language) if row is not None else '',
             'renewal': True, 'ends_on': renewal.ends_on}
    periods = [{'value': UPFRONT, 'price': renewal.price}]
    if request.method != 'POST':
        return _page(request, level, periods)
    voucher_code = (request.POST.get('voucher') or '').strip()[:VOUCHER_LENGTH]
    try:
        order = service.renew_now(request.user, voucher_code)
    except pricing.OrderRefused as refused:
        return _page(request, level, periods, refusal_message(refused), voucher_code)
    except payments.NoPaymentMethod:
        return _page(request, level, periods,
                     _('There is no payment method for this order yet.'), voucher_code)
    except payments.OrderError:
        return _page(request, level, periods,
                     _('Something went wrong. Please try again in a moment.'), voucher_code)
    if order.paid_at is not None:
        return redirect('checkout_return', pk=order.pk)
    return redirect('checkout', pk=order.pk)


def _page(request, level, periods, error='', voucher_code='', chosen='', quote=None):
    values = [period['value'] for period in periods]
    if not isinstance(level, dict):
        level = _level(level, get_language())
    return render(request, 'subscriptions/upgrade_purchase.html', {
        'level': level, 'periods': periods,
        'chosen': chosen if chosen in values else (UPFRONT if UPFRONT in values
                                                   else values[0] if values else ''),
        'error': error, 'voucher_code': voucher_code, 'quote': quote,
    })


def upgrade_refusal_message(refused, name):
    """What the doctor reads when the service refuses a mid-term upgrade
    (`service.UpgradeRefused`); `name` is the level's name."""
    if refused.reason == service.UPGRADE_NO_MONTHS_LEFT and refused.on is not None:
        return _('Less than a month of your subscription is left; you can choose %(name)s '
                 'from %(date)s.') % {
            'date': date_format(refused.on, 'DATE_FORMAT'), 'name': name}
    messages_by_reason = {
        service.UPGRADE_NOT_SOLD: _('This level is not offered for your country now.'),
        service.UPGRADE_PAST_DUE: _('Your last monthly payment is overdue. Please pay it '
                                    'before upgrading.'),
        service.UPGRADE_RENEWAL_PENDING: _('Your renewal is not paid yet. Please pay it '
                                           'before upgrading.'),
        service.UPGRADE_MONTH_PENDING: _('A payment of your subscription is still being '
                                         'processed. Please try again later or contact us.'),
        service.UPGRADE_VOUCHER: _('Vouchers do not apply to upgrades.'),
        service.UPGRADE_OPEN_ORDER: _('You have an open subscription order. Please pay or '
                                      'cancel it first.'),
    }
    return messages_by_reason.get(
        refused.reason, _('Your subscription cannot be upgraded online now. Please contact '
                          'us.'))


def _midterm(request, options, level):
    """The confirmation of a mid-term upgrade to Premium (8.8): GET shows the amount and
    the end date (annual) or the fee and the next charge date (monthly); POST asks the
    service to upgrade. The rules are the service's."""
    found = options.level(level)
    if found is None or found.tier != service.PREMIUM or options.tier != service.ADVANCED:
        return redirect('upgrade')
    language = get_language()
    name = _name(found.subscription, found.tier, language)
    pending = service.open_purchase(request.user)
    if pending is not None:
        return redirect('checkout', pk=pending.pk)
    try:
        quote = service.upgrade_quote(request.user)
    except service.UpgradeRefused as refused:
        messages.info(request, upgrade_refusal_message(refused, name))
        return redirect('upgrade')
    page = {'tier': found.tier, 'name': name,
            'description': found.subscription.description_in(language), 'midterm': True}
    if request.method != 'POST':
        return _page(request, page, [], quote=quote)
    voucher_code = (request.POST.get('voucher') or '').strip()[:VOUCHER_LENGTH]
    try:
        order = service.upgrade(request.user, found.subscription, voucher_code)
    except service.UpgradeRefused as refused:
        return _page(request, page, [], upgrade_refusal_message(refused, name), quote=quote)
    except pricing.OrderRefused as refused:
        return _page(request, page, [], refusal_message(refused), quote=quote)
    except payments.NoPaymentMethod:
        return _page(request, page, [], _('There is no payment method for this order yet.'),
                     quote=quote)
    except (payments.OrderError, service.ChangeRefused, service.StaleVersion):
        return _page(request, page, [],
                     _('Something went wrong. Please try again in a moment.'), quote=quote)
    if order is None:  # monthly: Premium now, its fee from the next charge
        messages.success(request, _('Your subscription is now %(name)s.') % {'name': name})
        return redirect('upgrade')
    if order.paid_at is not None:
        return redirect('checkout_return', pk=order.pk)
    return redirect('checkout', pk=order.pk)


def _purchase(request, level, periods):
    """Ask the service to buy `level` for the posted period and voucher code, and send the
    doctor on; a refusal shows the page again with its message, and nothing is created.
    The rules (periods offered, voucher with monthly, the open order, the card) are the
    service's."""
    period = request.POST.get('period', '')
    voucher_code = (request.POST.get('voucher') or '').strip()[:VOUCHER_LENGTH]
    try:
        order = service.purchase(request.user, level.subscription, period, voucher_code)
    except service.UpgradeRefused as refused:  # on a paid level since (a double submit)
        name = _name(level.subscription, level.tier, get_language())
        return _page(request, level, periods, upgrade_refusal_message(refused, name),
                     voucher_code, period)
    except pricing.OrderRefused as refused:
        return _page(request, level, periods, refusal_message(refused), voucher_code,
                     period)
    except payments.NoPaymentMethod:
        return _page(request, level, periods,
                     _('There is no payment method for this order yet.'), voucher_code,
                     period)
    except payments.OrderError:
        return _page(request, level, periods,
                     _('Something went wrong. Please try again in a moment.'),
                     voucher_code, period)
    if order.paid_at is not None:  # a voucher covered it all: paid at once, no gateway
        return redirect('checkout_return', pk=order.pk)
    return redirect('checkout', pk=order.pk)

"""Twilio's SMS delivery status callbacks (epic-case-lifecycle 10.13).

`POST /notifications/twilio/status/<message uuid>/` (public; outside the language prefixes):
Twilio reports the status of a message we sent (`StatusCallback`, `notifications.sms`). The
request's `X-Twilio-Signature` is checked before anything is read or written. The row is
found by the UUID in the URL (so a callback that beats `send()`'s commit waits on the row
lock) and changes only when Twilio's `MessageSid` is its `provider_id`; it keeps the status.
A final `failed` or `undelivered` turns the row `failed` with `twilio <code>` and logs a
warning (Sentry). Logs carry the row's UUID, the status and the error code only (AD-23):
never the mobile, the body, the signature or the token. Bodies are limited to 64 KB (413);
an IP with 20 refusals in 10 minutes gets 429 without the warning."""
import hashlib
import hmac
import logging

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.http import HttpResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from eventlog.service import client_ip

from .models import Message
from .sms import callback_url, signature

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 64 * 1024
FINAL = ('delivered', 'undelivered', 'failed')
FAILURES = ('undelivered', 'failed')
# Refusals per IP before a 429 (no warning), and the window they are counted in (as
# payments.webhooks); the counter is in the cache, keyed by a hash of the IP.
FAILED_LIMIT = 20
FAILED_WINDOW = 600


def _failures_key(ip):
    digest = hmac.new(settings.SECRET_KEY.encode(), ip.encode(), hashlib.sha256).hexdigest()
    return f'notifications:twilio:badsig:{digest[:32]}'


def _count_failure(ip):
    key = _failures_key(ip)
    if cache.add(key, 1, timeout=FAILED_WINDOW):
        return
    try:
        cache.incr(key)
    except ValueError:  # expired between the two calls
        cache.add(key, 1, timeout=FAILED_WINDOW)


def _refuse(ip):
    _count_failure(ip)
    logger.warning('twilio status callback refused')
    return HttpResponse(status=403, content_type='text/plain')


def _valid(request, message_id):
    token = settings.TWILIO_AUTH_TOKEN
    given = request.headers.get('X-Twilio-Signature', '')
    if not token or not given:
        return False
    pairs = [(key, value) for key in request.POST for value in request.POST.getlist(key)]
    expected = signature(token, callback_url(message_id), pairs)
    return hmac.compare_digest(expected.encode(), given.encode('utf-8', 'replace'))


@csrf_exempt
@never_cache
@require_POST
def sms_status(request, message_id):
    ip = client_ip(request)
    if (cache.get(_failures_key(ip)) or 0) >= FAILED_LIMIT:
        return HttpResponse(status=429, content_type='text/plain')
    declared = request.META.get('CONTENT_LENGTH') or '0'
    if (declared.isdigit() and int(declared) > MAX_BODY_BYTES) \
            or len(request.body) > MAX_BODY_BYTES:
        return HttpResponse(status=413, content_type='text/plain')
    if not _valid(request, message_id):
        return _refuse(ip)
    if request.POST.get('AccountSid', '') != settings.TWILIO_ACCOUNT_SID:
        return _refuse(ip)
    ok = HttpResponse(status=200)
    sid = request.POST.get('MessageSid', '') or request.POST.get('SmsSid', '')
    status = (request.POST.get('MessageStatus', '') or request.POST.get('SmsStatus', ''))[:20]
    if not sid or not status:
        return ok
    code = request.POST.get('ErrorCode', '')
    code = code if code.isdigit() and len(code) <= 10 else ''
    with transaction.atomic():
        message = (Message.objects.select_for_update()
                   .filter(pk=message_id, channel=Message.SMS).first())
        if message is None or not sid or message.provider_id != sid:
            return ok
        if message.delivery_status in FINAL:
            return ok
        message.delivery_status = status
        fields = ['delivery_status']
        if status in FAILURES:
            message.state, message.reason = Message.FAILED, f'twilio {code or "none"}'
            fields += ['state', 'reason']
        message.save(update_fields=fields)
    if status in FAILURES:
        logger.warning('sms message %s ended %s: code %s', message.pk, status, code or 'none')
    else:
        logger.info('sms message %s status %s', message.pk, status)
    return ok

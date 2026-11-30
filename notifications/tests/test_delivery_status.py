"""SMS delivery status from Twilio (epic-case-lifecycle 10.13): one test per row of the
plan's matrix. Signatures are computed with a test token; nothing reaches Twilio."""
import logging
import uuid

import pytest
from django.core.checks import run_checks
from django.urls import reverse

from notifications import sms
from notifications.models import Message
from notifications.tests.test_sms_fallback import FakeResponse, twilio_settings
from patients.tests.conftest import *  # noqa: F401,F403

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls')]

ROW = [None]
TOKEN = 'test-auth-token'
SID = 'SM0123456789abcdef'
MOBILE = '+34699111222'


@pytest.fixture(autouse=True)
def twilio(settings):
    from django.core.cache import cache
    cache.clear()
    twilio_settings(settings)
    settings.TWILIO_AUTH_TOKEN = TOKEN
    settings.SITE_URL = 'https://dev.test.invalid'


@pytest.fixture
def row(doctor):
    ROW[0] = Message.objects.create(
        kind=Message.ASSIGNED, channel=Message.SMS, work_order_id=uuid.uuid4(),
        work_order_version=1, recipient=doctor, state=Message.SENT, provider_id=SID)
    return ROW[0]


def post(fields, token=TOKEN, signed=True, row=None, **extra):
    row = row or ROW[0]
    url = sms.callback_url(row.pk)
    headers = {}
    if signed:
        headers['HTTP_X_TWILIO_SIGNATURE'] = sms.signature(token, url, fields)
    headers.update(extra)
    from django.test import Client
    return Client().post(reverse('twilio_sms_status', args=[row.pk]), fields, **headers)


def fields(status, **more):
    return {'MessageSid': SID, 'MessageStatus': status, 'AccountSid': 'ACtest', **more}


def test_signature_matches_twilios_documented_example():
    params = {'CallSid': 'CA1234567890ABCDE', 'Caller': '+12349013030', 'Digits': '1234',
              'From': '+12349013030', 'To': '+18005551212'}
    assert sms.signature('12345', 'https://mycompany.com/myapp.php?foo=1&bar=2',
                         params) == '0/KCTR6DLpKmkAf8muzZqo1nDgQ='


def test_signature_dedups_and_sorts_repeated_values():
    once = sms.signature('t', 'https://x.test/', [('A', '2'), ('A', '1'), ('B', 'z')])
    assert once == sms.signature('t', 'https://x.test/',
                                 [('B', 'z'), ('A', '1'), ('A', '2'), ('A', '2')])
    assert once == sms.signature('t', 'https://x.test/',
                                 [('A', '1'), ('A', '2'), ('B', 'z')])


def test_callback_url_is_site_url_plus_row_route():
    mid = uuid.uuid4()
    assert sms.callback_url(mid) == f'https://dev.test.invalid/notifications/twilio/status/{mid}/'


def test_accepted_send_keeps_the_sid_and_asks_for_the_callback(settings, monkeypatch):
    import urllib.parse
    mid = uuid.uuid4()
    seen = []
    monkeypatch.setattr('urllib.request.urlopen',
                        lambda request, timeout: seen.append(request) or FakeResponse())
    assert sms.get_sender().send(MOBILE, 'hi', reference=str(mid)) == 'SMabc123'
    assert urllib.parse.parse_qs(seen[0].data.decode())['StatusCallback'] == [
        f'https://dev.test.invalid/notifications/twilio/status/{mid}/']
    settings.TWILIO_AUTH_TOKEN = ''
    sms.get_sender().send(MOBILE, 'hi', reference=str(mid))
    assert 'StatusCallback' not in urllib.parse.parse_qs(seen[1].data.decode())


def test_accepted_send_without_a_sid(monkeypatch, caplog):
    class NoSid(FakeResponse):
        body = b'not json'
    monkeypatch.setattr('urllib.request.urlopen', lambda request, timeout: NoSid())
    with caplog.at_level(logging.WARNING):
        assert sms.get_sender().send(MOBILE, 'hi', reference=str(uuid.uuid4())) == ''
    assert 'without a message SID' in caplog.text and MOBILE not in caplog.text


def test_service_stores_the_sid(doctor, settings, monkeypatch):
    from notifications import service
    settings.SMS_SENDER = sms.FAKE_SENDER
    doctor.phone = MOBILE
    doctor.save()
    monkeypatch.setattr(sms.FakeSmsSender, 'send', lambda self, to, body, reference='': SID)
    message = Message.objects.create(
        kind=Message.ASSIGNED, channel=Message.SMS, work_order_id=uuid.uuid4(),
        work_order_version=1, recipient=doctor)
    monkeypatch.setattr(service, 'render_sms', lambda m, w: 'text')
    monkeypatch.setattr(service.WorkOrder.objects, 'select_related',
                        lambda *a: type('Q', (), {'get': lambda self, **k: None})())
    assert service._send_sms(message) == 'sent'
    message.refresh_from_db()
    assert (message.state, message.provider_id) == ('sent', SID)


def test_delivered(row):
    assert post(fields('delivered')).status_code == 200
    row.refresh_from_db()
    assert (row.delivery_status, row.state, row.reason) == ('delivered', 'sent', '')


@pytest.mark.parametrize('status', ['failed', 'undelivered'])
def test_failed_later(row, status, caplog):
    with caplog.at_level(logging.INFO):
        response = post(fields(status, ErrorCode='21703', To=MOBILE))
    assert response.status_code == 200 and response.content == b''
    row.refresh_from_db()
    assert (row.delivery_status, row.state, row.reason) == (status, 'failed', 'twilio 21703')
    assert str(row.pk) in caplog.text and '21703' in caplog.text
    assert MOBILE not in caplog.text and TOKEN not in caplog.text


def test_late_non_final_changes_nothing(row):
    post(fields('delivered'))
    assert post(fields('sent')).status_code == 200
    row.refresh_from_db()
    assert (row.delivery_status, row.state) == ('delivered', 'sent')


def test_non_final_is_kept(row):
    post(fields('queued'))
    row.refresh_from_db()
    assert (row.delivery_status, row.state) == ('queued', 'sent')


def test_bad_signatures(row, caplog):
    for response in (post(fields('failed', ErrorCode='1'), signed=False),
                     post(fields('failed', ErrorCode='1'), token='other'),
                     post(fields('failed', ErrorCode='1'), HTTP_X_TWILIO_SIGNATURE='')):
        assert response.status_code == 403
    foreign = {**fields('failed'), 'AccountSid': 'ACother'}
    with caplog.at_level(logging.WARNING):
        assert post(foreign).status_code == 403
    row.refresh_from_db()
    assert (row.delivery_status, row.state) == ('', 'sent')
    assert TOKEN not in caplog.text and 'ACother' not in caplog.text


def test_no_token_refuses_everything(row, settings):
    settings.TWILIO_AUTH_TOKEN = ''
    assert post(fields('delivered'), token='').status_code == 403


def test_unknown_sid(row):
    body = {**fields('failed', ErrorCode='1'), 'MessageSid': 'SMunknown'}
    assert post(body).status_code == 200
    row.refresh_from_db()
    assert row.delivery_status == ''


def test_too_large(row):
    response = post({**fields('delivered'), 'Pad': 'x' * 70000})
    assert response.status_code == 413
    row.refresh_from_db()
    assert row.delivery_status == ''


def test_a_different_sid_changes_nothing(row):
    assert post({**fields('failed', ErrorCode='1'), 'MessageSid': 'SMother'}).status_code == 200
    row.refresh_from_db()
    assert (row.delivery_status, row.state) == ('', 'sent')


def test_refusals_are_limited_per_ip(row, caplog):
    from notifications import callbacks
    for _ in range(callbacks.FAILED_LIMIT):
        assert post(fields('failed'), signed=False).status_code == 403
    with caplog.at_level(logging.WARNING):
        caplog.clear()
        assert post(fields('failed'), signed=False).status_code == 429
        assert post(fields('delivered')).status_code == 429
    assert 'refused' not in caplog.text


def test_only_post(row):
    from django.test import Client
    assert Client().get(reverse('twilio_sms_status', args=[row.pk])).status_code == 405


def test_check_names_the_auth_token(settings):
    assert not [e for e in run_checks() if e.id == 'notifications.E001']
    settings.TWILIO_AUTH_TOKEN = ''
    errors = [e for e in run_checks() if e.id == 'notifications.E001']
    assert errors and 'TWILIO_AUTH_TOKEN' in errors[0].msg

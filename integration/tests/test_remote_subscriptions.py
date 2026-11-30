"""A doctor's manual subscription on the admin site (epic-subscriptions 8.10; mytp_core 0.40.0,
resource `subscription`, area `clients`): the signed read and the assign / end writes keyed by the
doctor's `uid`, one service call, versioned (the subscription record's own version), idempotent,
with every refusal of the plan's matrix, its access log rows, and no doctor data in a log line
(AD-23). The admin site is played by its signing key (a fixed, non-secret test seed); no test
reaches the network."""
import logging
import uuid
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from catalogue import resolver
from integration.models import OutboxEvent, RemoteAccess, RemoteWrite
from integration.tests.snapshot_rows import ADMIN
from mytp_core import interface
from mytp_core.contracts import RemoteRecord, SubscriptionData
from subscriptions import service
from subscriptions.models import DoctorSubscription, SubscriptionChange
from subscriptions.tests.helpers import ADVANCED, MANUAL, BASIC_IB, doctor, load

pytestmark = [pytest.mark.django_db(transaction=True)]

URL = '/api/v1/remote/subscriptions'
ME = '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c'
OTHER = '0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d'
FIELDS = sorted(['level', 'subscription_id', 'code', 'manual', 'status', 'started_on',
                 'ends_on', 'billing_period', 'auto_renew', 'included_granted',
                 'included_used', 'included_remaining', 'end_now', 'consent'])


@pytest.fixture(autouse=True)
def admin_site(interface_settings):
    interface_settings.INTERFACE_ADMIN_SITE = 'admindev'
    return interface_settings


@pytest.fixture
def client():
    return Client()


@pytest.fixture
def user(admin):
    """A doctor on a paid Advanced (annual, auto-renew on) of Iberia, and the catalogue with
    the manual Ormco."""
    load(admin)
    found = doctor()
    service.change(found, expected_version=1, actor=service.SYSTEM_ACTOR, reason='test',
                   tier='advanced', subscription_id=ADVANCED, billing_period='upfront',
                   auto_renew=True, ends_on=resolver.today() + timedelta(days=200))
    return found


def scope(role='commercial_manager', sub=ME, regions=('ae', 'eu')):
    return {'sub': sub, 'role': role, 'regions': list(regions)}


def _headers(method, url, raw, extra):
    token = interface.sign_request(method, url, raw, audience='dev', issuer='admindev',
                                   signing_key=ADMIN, extra=extra)
    return {'HTTP_AUTHORIZATION': interface.authorization_header(token),
            'REMOTE_ADDR': '203.0.113.9', 'HTTP_USER_AGENT': 'mytp-admindev-test'}


def read(client, user, **kwargs):
    url = f'{URL}?id={user.uid}'
    return client.get(url, **_headers('GET', url, b'', scope(**kwargs)))


def body(user, changes, expected=None, key=None):
    return {'idempotency_key': key or str(uuid.uuid4()),
            'expected_version': (service.record_of(user).version if expected is None
                                 else expected),
            'object_id': str(user.uid), 'changes': changes}


def assign(user, **more):
    return {'subscription_id': MANUAL, 'consent': True, **more}


def post(client, request, **kwargs):
    raw = interface.json_body(request)
    return client.generic('POST', URL, raw, content_type='application/json',
                          **_headers('POST', URL, raw, scope(**kwargs)))


def rows(**filters):
    return list(RemoteAccess.objects.filter(**filters).order_by('at', 'id'))


def record(user):
    return DoctorSubscription.objects.get(doctor=user)


# --- Read -------------------------------------------------------------------------------

@pytest.mark.parametrize('role', ['sysadmin', 'commercial_manager'])
def test_staff_read_the_subscription_of_a_doctor(client, user, role, caplog):
    caplog.set_level(logging.DEBUG)
    response = read(client, user, role=role)
    assert response.status_code == 200 and 'no-store' in response['Cache-Control']
    answer = response.json()
    RemoteRecord.model_validate(answer)
    data = SubscriptionData.model_validate(answer['data'])
    # The id is the doctor's uid; the version the subscription record's own.
    assert answer['object_id'] == str(user.uid) and answer['version'] == record(user).version
    assert answer['fields'] == FIELDS
    assert (data.level, str(data.subscription_id), data.manual, data.status,
            data.billing_period, data.auto_renew) == (
        'advanced', ADVANCED, False, 'active', 'upfront', True)
    assert (data.end_now, data.consent) == (None, None)
    [row] = rows()
    assert (row.resource, row.object_id, row.role, row.outcome) == (
        'subscription', str(user.uid), role, 'granted')
    assert user.email not in response.content.decode() + caplog.text


@pytest.mark.parametrize('role', ['financial_manager', 'commercial_regional_manager',
                                  'clinical_manager', 'clinical_user'])
def test_every_other_role_gets_403_to_read_and_write(client, user, role):
    response = read(client, user, role=role)
    assert response.status_code == 403 and 'data' not in response.json()
    assert {(r.resource, r.outcome, r.reason) for r in rows()} == {
        ('subscription', 'refused', 'role')}
    before = record(user).version
    assert post(client, body(user, assign(user), expected=before), role=role
                ).status_code == 403
    assert record(user).version == before and not record(user).manual


def test_another_region_and_unknown_or_staff_doctors_are_refused(client, user, django_user_model):
    assert read(client, user, regions=('ae',)).status_code == 403
    url = f'{URL}?id={uuid.uuid4()}'
    assert client.get(url, **_headers('GET', url, b'', scope())).status_code == 404
    staff = django_user_model.objects.create_user('staff@example.com', 'pw', is_staff=True)
    assert read(client, staff).status_code == 404
    # No default record: a read names its doctor.
    url = URL
    assert client.get(url, **_headers('GET', url, b'', scope())).status_code == 404


def test_a_doctor_without_a_record_or_erased_is_not_found(client, admin, django_user_model):
    load(admin)
    bare = django_user_model.objects.create_user('bare@example.com', 'pw', country='ES')
    assert read(client, bare).status_code == 404
    kept = doctor('erased@example.com')
    django_user_model.objects.filter(pk=kept.pk).update(erased_at=timezone.now())
    assert read(client, kept).status_code == 404


# --- Assign ---------------------------------------------------------------------------------

def test_assigning_over_a_paid_annual_subscription(client, user):
    version = record(user).version
    events_before = OutboxEvent.objects.count()
    response = post(client, body(user, assign(user)))
    assert response.status_code == 200 and 'no-store' in response['Cache-Control']
    answer = response.json()
    RemoteRecord.model_validate(answer)
    found = record(user)
    assert (found.tier, str(found.subscription_id), found.manual, found.auto_renew,
            found.status, found.billing_period, found.started_on, found.ends_on) == (
        'premium', MANUAL, True, False, 'active', '', resolver.today(), None)
    assert found.version == version + 1 == answer['version']
    assert answer['data']['code'] == 'ORMCO' and answer['data']['manual'] is True
    assert answer['data']['end_now'] is None and answer['data']['consent'] is None
    change = SubscriptionChange.objects.filter(record=found).order_by('-version').first()
    assert (change.reason, change.actor_type, str(change.actor_uuid), change.version) == (
        'manual_assigned', 'admin', ME, found.version)
    # The doctor's client.updated went with it, carrying the new block.
    event = OutboxEvent.objects.order_by('-created_at').first()
    assert OutboxEvent.objects.count() > events_before and event.type == 'client.updated'
    assert [(r.operation, r.outcome, r.access_reason) for r in rows()] == [
        ('write', 'granted', 'write:consent,subscription_id')]


def test_assigning_with_an_end_date(client, user):
    ends = resolver.today() + timedelta(days=60)
    assert post(client, body(user, assign(user, ends_on=ends.isoformat()))
                ).status_code == 200
    assert record(user).ends_on == ends


def test_an_end_date_in_the_past_is_refused_and_changes_nothing(client, user):
    version = record(user).version
    past = (resolver.today() - timedelta(days=1)).isoformat()
    response = post(client, body(user, assign(user, ends_on=past)))
    assert response.status_code == 400
    assert response.json()['error']['code'] == 'invalid_body'
    assert record(user).version == version and not record(user).manual
    assert [(r.outcome, r.reason) for r in rows()][-1] == ('refused', 'invalid_body')
    assert not RemoteWrite.objects.exists()


def test_a_standard_unknown_or_inactive_row_is_refused(client, user, admin):
    version = record(user).version
    for row in (ADVANCED, BASIC_IB, str(uuid.uuid4())):
        response = post(client, body(user, assign(user, subscription_id=row)))
        assert response.status_code == 400, row
    assert record(user).version == version and not record(user).manual
    assert not RemoteWrite.objects.exists()


def test_the_consent_is_required_by_the_contract(client, user):
    for changes in ({'subscription_id': MANUAL}, {'subscription_id': MANUAL, 'consent': False},
                    {'end_now': True}, {}):
        assert post(client, body(user, changes)).status_code == 400, changes
    assert not record(user).manual


def test_a_stale_version_is_409(client, user):
    version = record(user).version
    response = post(client, body(user, assign(user), expected=version + 5))
    assert response.status_code == 409
    assert response.json()['error']['code'] == 'stale_version'
    assert response.json()['current_version'] == version
    assert not record(user).manual and not RemoteWrite.objects.exists()


def test_the_same_key_replays_the_stored_answer_and_applies_once(client, user):
    request = body(user, assign(user))
    first = post(client, request)
    again = post(client, request)
    assert again.status_code == 200 and again.json() == first.json()
    assert record(user).version == first.json()['version']
    assert SubscriptionChange.objects.filter(
        record=record(user), reason='manual_assigned').count() == 1
    assert [r.access_reason for r in rows()] == ['write:consent,subscription_id',
                                                 'replay:consent,subscription_id']
    other = dict(request, expected_version=request['expected_version'] + 1)
    assert post(client, other).status_code == 422


def test_replacing_a_manual_subscription(client, user):
    post(client, body(user, assign(user)))
    first = record(user).version
    response = post(client, body(user, assign(user)))
    assert response.status_code == 200 and record(user).version == first + 1


# --- End now ------------------------------------------------------------------------------

def test_end_now_takes_a_manual_doctor_back_to_basic(client, user):
    post(client, body(user, assign(user)))
    response = post(client, body(user, {'end_now': True, 'consent': True}))
    assert response.status_code == 200
    found = record(user)
    assert (found.tier, found.manual, found.subscription_id, found.ends_on,
            found.billing_period, found.status) == ('basic', False, None, None, '', 'active')
    change = SubscriptionChange.objects.filter(record=found).order_by('-version').first()
    assert (change.reason, str(change.actor_uuid)) == ('manual_ended', ME)
    assert response.json()['data']['level'] == 'basic'


def test_end_now_is_refused_on_a_standard_record(client, user):
    version = record(user).version
    response = post(client, body(user, {'end_now': True, 'consent': True}))
    assert response.status_code == 400
    assert record(user).version == version and record(user).tier == 'advanced'


def test_a_doctors_service_call_is_atomic_with_the_write(client, user, monkeypatch):
    # A failing follow-up rolls the whole write back: no record change, no event, no key.
    version = record(user).version
    events = OutboxEvent.objects.count()

    def broken(record_):
        raise RuntimeError('boom')
    monkeypatch.setattr(service, 'grant_manual_term', broken)
    client.raise_request_exception = False
    response = post(client, body(user, assign(user)))
    assert response.status_code == 500
    assert record(user).version == version and not record(user).manual
    assert OutboxEvent.objects.count() == events and not RemoteWrite.objects.exists()


def test_no_doctor_data_in_the_log(client, user, caplog):
    caplog.set_level(logging.DEBUG)
    post(client, body(user, assign(user)))
    assert user.email not in caplog.text
    assert 'Ormco' not in caplog.text

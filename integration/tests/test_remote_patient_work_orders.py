"""A manual work order created for a patient by staff (epic-clinical-ops 11.8; mytp_core 0.48.0,
resource `patient_work_order`, area `work_orders`): the signed write keyed by the patient's UUID,
one service call, idempotent, with every refusal of the plan's matrix, its access log rows, the
doctor's message (once, after the commit, in their language) and no patient name in a log line,
an answer or a task argument (AD-23). The admin site is played by its signing key (a fixed,
non-secret test seed); no test reaches the network."""
import logging
import uuid

import pytest
from django.core import mail
from django.test import Client
from django_tasks_db.models import DBTaskResult

from accounts.models import Profile
from cart import service as cart
from cart.tests.test_checkout import ready  # noqa: F401  (the Advanced doctor, two patients)
from catalogue.models import Product
from integration.models import OutboxEvent, RemoteAccess, RemoteWrite
from integration.tests.snapshot_rows import ADMIN
from mytp_core import interface
from mytp_core.contracts import PatientWorkOrderData, RemoteRecord
from notifications import tasks
from notifications.models import Message
from patients.models import Patient, WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403  (the doctor, the catalogue)
from cart.tests.test_checkout import load as load_catalogue  # noqa: E402
from patients.tests.conftest import (BRANDED, ICE, IN_HOUSE, ODB_TWO, RETAINERS_3, SPARK_ONE,
                                     VO_ONE, VO_TWIN)

pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.usefixtures('portal_urls', 'admin_site')]

URL = '/api/v1/remote/patient-work-orders'
ME = '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c'
FIELDS = sorted(['work_order_id', 'code', 'product_id'])


@pytest.fixture
def admin_site(interface_settings):
    interface_settings.INTERFACE_ADMIN_SITE = 'admindev'
    return interface_settings


@pytest.fixture
def client():
    return Client()


def scope(role='clinical_manager', sub=ME, regions=('ae', 'eu')):
    return {'sub': sub, 'role': role, 'regions': list(regions)}


def _headers(method, url, raw, extra):
    token = interface.sign_request(method, url, raw, audience='dev', issuer='admindev',
                                   signing_key=ADMIN, extra=extra)
    return {'HTTP_AUTHORIZATION': interface.authorization_header(token),
            'REMOTE_ADDR': '203.0.113.9', 'HTTP_USER_AGENT': 'mytp-admindev-test'}


def body(patient, product=BRANDED['medium'], expected=1, key=None, object_id=None, **more):
    return {'idempotency_key': key or str(uuid.uuid4()), 'expected_version': expected,
            'object_id': object_id or str(patient.pk), 'changes': {'product_id': product, **more}}


def post(client, request, **kwargs):
    raw = interface.json_body(request)
    return client.generic('POST', URL, raw, content_type='application/json',
                          **_headers('POST', URL, raw, scope(**kwargs)))


def rows(**filters):
    return list(RemoteAccess.objects.filter(**filters).order_by('at', 'id'))


def queued():
    return [row.args_kwargs['args'] for row in DBTaskResult.objects.order_by('enqueued_at')
            if row.task_path.endswith('.send_message')]


def send_all():
    return [tasks.send_message.call(*args) for args in queued()]


def case_events():
    return OutboxEvent.objects.filter(type__startswith='work_order.')


def work_orders(patient):
    return list(WorkOrder.objects.filter(patient=patient))


def refused_body(response, text):
    assert response.status_code == 409
    assert response.json()['error'] == {'code': 'refused', 'message': text}
    assert 'no-store' in response['Cache-Control']


# --- Create ---------------------------------------------------------------------------------

@pytest.mark.parametrize('role', ['sysadmin', 'clinical_manager'])
def test_staff_create_a_manual_work_order_for_the_patient(client, ready, patient, role, caplog):
    caplog.set_level(logging.DEBUG)
    response = post(client, body(patient), role=role)
    assert response.status_code == 200 and 'no-store' in response['Cache-Control']
    answer = response.json()
    RemoteRecord.model_validate(answer)
    data = PatientWorkOrderData.model_validate(answer['data'])
    [work_order] = work_orders(patient)
    assert (answer['object_id'], answer['version'], answer['fields']) == (
        str(patient.pk), 1, FIELDS)
    assert (str(data.work_order_id), data.code) == (str(work_order.pk), 'TPS-BR-MEDIUM')
    assert data.product_id is None
    assert (work_order.stage, work_order.order_id, work_order.order_line_id) == (
        'pending_payment', None, None)
    assert (work_order.actor_type, str(work_order.actor_uuid)) == ('admin', ME)
    assert str(work_order.product_id) == BRANDED['medium']
    [row] = rows()
    assert (row.resource, row.object_id, row.role, row.outcome, row.access_reason) == (
        'patient_work_order', str(patient.pk), role, 'granted', 'write:product_id')
    # No price, order or cart line; the event carries the patient code only.
    assert [event.type for event in case_events()] == ['work_order.created']
    for secret in ('Ana', 'Pérez', ready.email):
        assert secret not in caplog.text
        assert secret not in str(answer)


def test_the_doctor_sees_it_and_can_add_it_to_the_cart(client, ready, patient):
    post(client, body(patient))
    [work_order] = work_orders(patient)
    assert [row.pk for row in cart.patients_service.manual_work_orders(ready)] == [
        work_order.pk]
    cart.check_work_order(ready, work_order)
    item = cart.add_work_order(ready, work_order, maker='undecided')
    assert str(item.pk) and item.work_order_id == work_order.pk


@pytest.mark.parametrize('product,category', [
    (BRANDED['short'], 'tps_branded'), (IN_HOUSE['long'], 'tps_in_house'), (ICE, 'initial_case_evaluation'),
    (VO_ONE['medium'], 'virtuaortho_one'), (VO_TWIN['long'], 'virtuaortho_digitaltwin'),
    (ODB_TWO, 'odb'), (SPARK_ONE, 'spark_on_demand')])
def test_every_case_product_the_doctor_is_offered_is_created(client, ready, patient, product,
                                                              category):
    assert post(client, body(patient, product)).status_code == 200
    [work_order] = work_orders(patient)
    assert str(work_order.product_id) == product
    assert Product.objects.get(pk=work_order.product_id).category == category


def test_a_retry_with_the_same_key_creates_one_work_order(client, ready, patient):
    request = body(patient)
    first = post(client, request)
    again = post(client, request)
    assert again.status_code == 200 and again.json() == first.json()
    assert len(work_orders(patient)) == 1
    assert [r.access_reason for r in rows()] == ['write:product_id', 'replay:product_id']
    assert len(queued()) == 1
    # The same key for another body is refused.
    other = dict(request, changes={'product_id': BRANDED['long']})
    assert post(client, other).status_code == 422
    assert len(work_orders(patient)) == 1


def test_a_new_key_creates_another_work_order(client, ready, patient):
    post(client, body(patient))
    post(client, body(patient))
    assert len(work_orders(patient)) == 2


# --- Refusals -------------------------------------------------------------------------------

@pytest.mark.parametrize('role', ['clinical_user', 'commercial_manager', 'financial_manager',
                                  'commercial_regional_manager'])
def test_every_other_role_gets_403(client, ready, patient, role):
    response = post(client, body(patient), role=role)
    assert response.status_code == 403 and 'data' not in response.json()
    assert {(r.resource, r.outcome, r.reason) for r in rows()} == {
        ('patient_work_order', 'refused', 'role')}
    assert not work_orders(patient) and not queued()


def test_another_region_is_refused(client, ready, patient):
    assert post(client, body(patient), regions=('ae',)).status_code == 403
    assert not work_orders(patient)


def test_a_read_is_not_served(client, ready, patient):
    url = f'{URL}?id={patient.pk}'
    assert client.get(url, **_headers('GET', url, b'', scope())).status_code == 405


@pytest.mark.parametrize('changes', [
    {}, {'product_id': None}, {'product_id': 'nope'}, {'product_id': 5}])
def test_a_product_the_contract_refuses_is_400(client, ready, patient, changes):
    request = body(patient)
    request['changes'] = changes
    response = post(client, request)
    assert response.status_code == 400
    assert response.json()['error']['code'] == 'invalid_body'
    assert not work_orders(patient) and not RemoteWrite.objects.exists() and not queued()


@pytest.mark.parametrize('extra', [{'code': 'EU-1'}, {'stage': 'approved'}, {'price': '1.00'}])
def test_a_name_outside_the_writable_ones_is_403(client, ready, patient, extra):
    response = post(client, body(patient, **extra))
    assert response.status_code == 403 and not work_orders(patient)
    assert [(r.outcome, r.reason) for r in rows()] == [('refused', 'field')]


def test_an_unknown_or_erased_patient_is_404(client, ready, patient):
    assert post(client, body(patient, object_id=str(uuid.uuid4()))).status_code == 404
    request = body(patient)
    del request['object_id']
    assert post(client, request).status_code == 404
    Patient.objects.filter(pk=patient.pk).update(status=Patient.ERASED)
    assert post(client, body(patient)).status_code == 404
    assert not WorkOrder.objects.exists() and not queued()
    assert {r.outcome for r in rows()} == {'refused'}


def test_a_version_other_than_one_is_409_stale(client, ready, patient):
    response = post(client, body(patient, expected=2))
    assert response.status_code == 409
    assert response.json()['error']['code'] == 'stale_version'
    assert response.json()['current_version'] == 1
    assert not work_orders(patient) and not queued()


@pytest.mark.parametrize('status', [Patient.INACTIVE, Patient.DELETING])
def test_a_patient_that_is_not_active_is_refused_with_its_message(client, ready, patient,
                                                                   status):
    Patient.objects.filter(pk=patient.pk).update(status=status)
    response = post(client, body(patient))
    refused_body(response, 'The patient is not active, so no work order can be opened for them.')
    assert not work_orders(patient) and not queued()
    assert [(r.outcome, r.reason) for r in rows(outcome='refused')] == [('refused', 'refused')]


def test_an_inactive_or_erased_doctor_is_refused(client, ready, patient, django_user_model):
    django_user_model.objects.filter(pk=ready.pk).update(is_active=False)
    refused_body(post(client, body(patient)),
                 "The doctor's account is not active, so no work order can be opened.")
    assert not work_orders(patient) and not queued()


def test_a_product_the_doctor_is_not_offered_is_refused_with_the_carts_reason(client, ready,
                                                                              patient):
    from subscriptions import service as subscriptions
    record = subscriptions.record_of(ready)
    subscriptions.change(ready, expected_version=record.version,
                         actor=subscriptions.SYSTEM_ACTOR, reason='test', tier='basic',
                         subscription_id=None)  # Basic has no VirtuaOrtho
    response = post(client, body(patient, VO_TWIN['medium']))
    refused_body(response, "This product is not among the services the doctor's subscription "
                           "offers, so the doctor could not buy it.")
    assert not work_orders(patient) and not queued() and not case_events()


def test_retainers_need_a_finished_treatment(client, ready, patient):
    refused_body(post(client, body(patient, RETAINERS_3)),
                 'Retainers are only for a patient whose treatment is finished.')
    assert not work_orders(patient)


def test_a_live_case_does_not_stop_the_create(client, ready, patient):
    """The one live case per patient is checked when the doctor adds it to the cart."""
    from mytp_core import stages
    WorkOrder.objects.create(patient=patient, product_id=BRANDED['short'], code='X',
                             stage=stages.ASSIGNED, actor_type='system')
    assert post(client, body(patient)).status_code == 200


@pytest.mark.parametrize('how', ['unknown', 'inactive', 'expired', 'not_a_case_product'])
def test_a_forged_product_is_400_and_creates_nothing(client, ready, patient, admin, how):
    product = BRANDED['medium']
    if how == 'unknown':
        product = str(uuid.uuid4())
    else:
        def mutate(section):
            row = next(row for row in section['products'] if row['id'] == product)
            row.update({'inactive': {'active': False},
                        'expired': {'valid_to': '2000-01-01'},
                        'not_a_case_product': {'category': 'something_else'}}[how])
        load_catalogue(admin, mutate, version=4)
    response = post(client, body(patient, product))
    assert response.status_code == 400
    assert response.json()['error']['code'] == 'invalid_body'
    assert not work_orders(patient) and not queued() and not RemoteWrite.objects.exists()


def test_a_failure_rolls_everything_back_and_sends_nothing(client, ready, patient,
                                                           monkeypatch):
    from patients import service

    def broken(*args, **kwargs):
        raise RuntimeError('boom')
    monkeypatch.setattr(service, '_record_stage_change', broken)
    client.raise_request_exception = False
    assert post(client, body(patient)).status_code == 500
    assert not work_orders(patient) and not RemoteWrite.objects.exists() and not queued()
    assert not Message.objects.exists()


# --- The doctor's message -------------------------------------------------------------------

def test_the_doctor_is_emailed_once_after_the_create(client, ready, patient):
    post(client, body(patient))
    [work_order] = work_orders(patient)
    [message] = Message.objects.all()
    assert (message.kind, message.channel, message.recipient_id) == (
        'case_pending_payment', 'email', ready.pk)
    assert (message.work_order_id, message.work_order_version) == (work_order.pk, 1)
    # The task argument is the message's UUID only (AD-23).
    assert queued() == [[str(message.pk)]]
    assert send_all() == ['sent']
    [sent] = mail.outbox
    assert sent.to == [ready.email]
    assert patient.code in sent.subject and patient.code in sent.body
    assert 'pending payment' in sent.body and '/en/home/' in sent.body
    for text in (sent.subject, sent.body):
        assert 'Ana' not in text and 'Pérez' not in text
    assert send_all() == [None]  # once per row
    assert len(mail.outbox) == 1


def test_a_retry_sends_one_message(client, ready, patient):
    request = body(patient)
    post(client, request)
    post(client, request)
    assert Message.objects.count() == 1 and len(queued()) == 1


def test_the_email_speaks_the_doctors_language(client, ready, patient):
    Profile.objects.update_or_create(user=ready, defaults={'language': 'es'})
    post(client, body(patient))
    send_all()
    [sent] = mail.outbox
    assert 'Caso pendiente de pago' in sent.subject
    assert 'servicio pendiente de pago' in sent.body


def test_a_refused_create_sends_nothing(client, ready, patient):
    Patient.objects.filter(pk=patient.pk).update(status=Patient.INACTIVE)
    post(client, body(patient))
    assert not Message.objects.exists() and not queued() and not mail.outbox


def test_the_sms_fallback_names_the_code_and_the_stage_only(client, ready, patient):
    from notifications import service as notifications
    post(client, body(patient))
    [message] = Message.objects.all()
    [work_order] = work_orders(patient)
    text = notifications.render_sms(message, work_order)
    assert text.startswith(f'MyTreatPlan: patient {patient.code}, Pending payment. ')
    assert '/en/home/' in text and 'Ana' not in text and 'Pérez' not in text

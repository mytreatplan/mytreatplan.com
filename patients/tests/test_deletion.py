"""Patient deletion after 48 hours (epic-case-lifecycle 10.7, AD-19): the mark
(`patients.service.mark_for_deletion`), the doctor's cancel, the doctor's pages, the hourly job
(`delete_due`, `delete_marked_patients`) and its patient archive, one test (or more) per row
of the plan's matrix that lives in the portal. The staff mark over the signed remote write is
tested in integration/tests/test_remote_patients.py. Times are moved with `now=`; the archive
bucket is the root conftest's in-memory fake and `age` a stand-in."""
import json
import logging
import uuid
from datetime import timedelta
from decimal import Decimal
from io import StringIO

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import CommandError, call_command
from django.test import Client
from django.utils import timezone
from django_tasks_db.models import DBTaskResult

from archive import service as archive_service
from archive.models import PatientArchive
from botocore.exceptions import ClientError
from cart.models import CartItem
from conftest import read_fake_archive
from integration.models import OutboxEvent
from invoices.models import Invoice, InvoiceLine
from mytp_core import jobs, stages
from patients import portrait, service
from patients.models import IceDeduction, Patient, PatientDeletion, StageChange, WorkOrder
from patients.tests.conftest import BRANDED, CLINICAL_OPS, manual_work_order
from payments import service as payments_service
from payments.models import Order, OrderLine
from records.models import CaseRecords
from storage import service as storage_service
from storage.models import StoredObject
from case_files.models import CaseFile
from stl.models import CaseStlFile

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls', 'fake_bucket')]

STAFF = uuid.UUID('6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c')
ORDER_ID = uuid.UUID('9e8d7c6b-5a49-4382-8170-6f5e4d3c2b1a')
MAKER_USER = 'maker-login-name-77'
MAKER_NAME = 'Acme Aligners'


@pytest.fixture(autouse=True)
def deletions_enqueued_at_once(monkeypatch):
    monkeypatch.setattr(storage_service, 'enqueue_on_commit',
                        lambda task, *args: task.enqueue(*args))


@pytest.fixture
def client(doctor):
    browser = Client()
    browser.force_login(doctor)
    return browser


def doctor_of(patient):
    return payments_service.doctor_actor(patient.doctor)


def staff():
    return service.Actor('admin', STAFF)


def closed_case(patient, stage=stages.CLOSED, **kwargs):
    fields = {'order_line_id': uuid.uuid4(), 'order_id': ORDER_ID, 'code': 'TPS-1',
              'product_id': uuid.UUID(BRANDED['medium']), 'version': 3,
              'actor_type': 'system'}
    return WorkOrder.objects.create(patient=patient, stage=stage, **{**fields, **kwargs})


def mark(patient, actor=None, role=''):
    patient.refresh_from_db()
    return service.mark_for_deletion(patient, patient.version,
                                     actor or doctor_of(patient), role=role)


def due_at(patient):
    return PatientDeletion.objects.get(patient_id=patient.pk).due_at


def run(now=None, **kwargs):
    return service.delete_due(now=now, **kwargs)


# --- The mark ---------------------------------------------------------------------------

def test_the_doctor_marks_a_patient_and_its_cart_items_go(doctor, patient):
    closed_case(patient)
    CartItem.objects.create(doctor=doctor, patient=patient, product_id=BRANDED['medium'])
    before = timezone.now()
    marked = mark(patient)
    assert marked.status == Patient.DELETING and marked.version == 2
    assert (marked.actor_type, marked.actor_uuid) == ('doctor', doctor.uid)
    assert not CartItem.objects.filter(patient=patient).exists()
    row = PatientDeletion.objects.get()
    assert (row.patient_id, row.code, row.actor_type, row.actor_uuid, row.actor_role,
            row.previous_status) == (patient.pk, patient.code, 'doctor', doctor.uid, '',
                                     'active')
    assert before <= row.marked_at <= timezone.now()
    assert row.due_at == row.marked_at + timedelta(hours=48)
    assert row.cancelled_at is None and row.deleted_at is None and row.archive_key == ''
    # Nothing is sent or deleted by the mark.
    assert not OutboxEvent.objects.filter(type='work_order.deleted').exists()
    assert WorkOrder.objects.filter(patient=patient).exists()


def test_the_mark_remembers_an_inactive_patient_and_staff_leave_their_role(doctor, patient):
    service.set_active(patient, False, 1, doctor_of(patient))
    marked = mark(patient, staff(), role='clinical_manager')
    assert marked.status == 'deleting' and marked.actor_type == 'admin'
    row = PatientDeletion.objects.get()
    assert (row.previous_status, row.actor_type, row.actor_uuid, row.actor_role) == (
        'inactive', 'admin', STAFF, 'clinical_manager')


@pytest.mark.parametrize('stage', sorted(stages.LIVE_STAGES))
def test_a_live_work_order_blocks_the_mark(patient, stage):
    closed_case(patient, stage=stage)
    with pytest.raises(service.DeletionBlocked):
        mark(patient)
    patient.refresh_from_db()
    assert patient.status == 'active' and patient.version == 1
    assert not PatientDeletion.objects.exists()


def test_a_pending_payment_work_order_blocks_the_mark_with_or_without_an_order(
        doctor, patient):
    with_order = closed_case(patient, stage=stages.PENDING_PAYMENT)
    with pytest.raises(service.DeletionBlocked):
        mark(patient)
    with_order.delete()
    # A manual one (no order, no line) blocks too: blocking_work_order lets it through.
    manual = manual_work_order(doctor, patient)
    assert manual.order_id is None and service.blocking_work_order(patient) is None
    with pytest.raises(service.DeletionBlocked):
        mark(patient)
    patient.refresh_from_db()
    assert patient.status == 'active' and not PatientDeletion.objects.exists()


def test_closed_cancelled_and_approved_work_orders_do_not_block(patient):
    for stage in (stages.CLOSED, stages.CANCELLED, stages.APPROVED):
        closed_case(patient, stage=stage)
    assert mark(patient).status == 'deleting'


def test_a_stale_version_and_another_doctors_patient_are_refused(doctor, other_doctor,
                                                                 patient):
    with pytest.raises(service.StaleVersion) as stale:
        service.mark_for_deletion(patient, 5, doctor_of(patient))
    assert stale.value.current == 1
    with pytest.raises(service.PatientInvalid):
        service.mark_for_deletion(patient, 1, payments_service.doctor_actor(other_doctor))
    with pytest.raises(service.InvalidActor):
        service.mark_for_deletion(patient, 1, service.SYSTEM_ACTOR)
    patient.refresh_from_db()
    assert patient.status == 'active' and not PatientDeletion.objects.exists()


def test_marking_again_changes_nothing(patient):
    first = mark(patient)
    row = PatientDeletion.objects.get()
    again = service.mark_for_deletion(patient, 1, staff(), role='sysadmin')
    assert (again.status, again.version) == ('deleting', first.version)
    assert PatientDeletion.objects.get() == row and PatientDeletion.objects.count() == 1


def test_a_deleting_patient_takes_nothing_new(doctor, patient):
    mark(patient)
    patient.refresh_from_db()
    assert service.patient_of(doctor, patient.code) is None
    with pytest.raises(service.PatientInvalid):
        service.update_comments(patient, 'x', patient.version, doctor_of(patient))
    with pytest.raises(service.PatientInvalid):
        service.set_active(patient, False, patient.version, doctor_of(patient))
    with pytest.raises(service.WorkOrderRefused):
        service.create_manual_work_order(doctor, patient.code, BRANDED['medium'],
                                         actor=CLINICAL_OPS)
    with pytest.raises(portrait.NotAttachable):
        portrait.attach(doctor, patient.code, uuid.uuid4())
    assert not WorkOrder.objects.filter(patient=patient).exists()


def test_a_deleting_patient_cannot_be_put_in_the_cart(doctor, patient):
    from cart import service as cart
    mark(patient)
    with pytest.raises(cart.CartRefused):
        cart.add_tps(doctor, patient, maker='undecided', size='medium')


# --- The doctor cancels -----------------------------------------------------------------

def test_the_doctor_cancels_and_the_earlier_status_is_back(doctor, patient):
    service.set_active(patient, False, 1, doctor_of(patient))
    marked = mark(patient)
    patient.refresh_from_db()
    back = service.cancel_deletion(patient, patient.version, doctor_of(patient))
    assert (back.status, back.version) == ('inactive', marked.version + 1)
    row = PatientDeletion.objects.get()
    assert row.cancelled_at is not None and row.deleted_at is None
    # The file is editable again, and the patient can be marked again.
    back.refresh_from_db()
    service.update_comments(back, 'again', back.version, doctor_of(back))
    mark(patient)
    assert PatientDeletion.objects.count() == 2
    assert PatientDeletion.objects.filter(cancelled_at__isnull=True).count() == 1


def test_staff_cannot_cancel_and_a_stale_or_unmarked_patient_is_refused(patient):
    mark(patient)
    patient.refresh_from_db()
    with pytest.raises(service.InvalidActor):
        service.cancel_deletion(patient, patient.version, staff())
    with pytest.raises(service.StaleVersion):
        service.cancel_deletion(patient, patient.version + 3, doctor_of(patient))
    service.cancel_deletion(patient, patient.version, doctor_of(patient))
    patient.refresh_from_db()
    with pytest.raises(service.DeletionNotCancellable):
        service.cancel_deletion(patient, patient.version, doctor_of(patient))


def test_the_cancel_is_refused_once_the_job_has_archived_the_patient(patient, archive_bucket):
    closed_case(patient)
    mark(patient)
    archive_bucket.head_error = ClientError({'Error': {'Code': '500'}}, 'HeadObject')
    # The put went but the check failed: no row. Now the row exists, the job is under way.
    archive_bucket.head_error = None
    row = PatientDeletion.objects.get()
    archive_service.write_patient(patient, row)
    patient.refresh_from_db()
    with pytest.raises(service.DeletionNotCancellable):
        service.cancel_deletion(patient, patient.version, doctor_of(patient))
    assert Patient.objects.get(pk=patient.pk).status == 'deleting'


# --- The doctor's pages -----------------------------------------------------------------

def post_delete(client, patient, version=None):
    patient.refresh_from_db()
    return client.post(f'/en/patients/{patient.code}/delete/',
                       {'version': patient.version if version is None else version})


def test_the_confirmation_page_and_the_dialog_then_the_mark(client, patient):
    closed_case(patient)
    page = client.get(f'/en/patients/{patient.code}/').content.decode()
    assert 'data-delete-patient' in page and 'id="delete-patient"' in page
    assert 'data-opens-dialog="delete-patient"' in page and 'data-delete-form' in page
    fallback = client.get(f'/en/patients/{patient.code}/delete/')
    assert fallback.status_code == 200
    assert 'Delete this patient?' in fallback.content.decode()
    response = post_delete(client, patient)
    assert response.status_code == 302 and response['Location'] == f'/en/patients/{patient.code}/'
    patient.refresh_from_db()
    assert patient.status == 'deleting'
    page = client.get(f'/en/patients/{patient.code}/').content.decode()
    due = timezone.localtime(due_at(patient))
    assert 'data-deletion-notice' in page and 'Will be deleted on' in page
    assert 'data-cancel-deletion' in page
    assert 'data-delete-patient' not in page
    # Read-only: no comments form, status control or portrait widget; the services stay.
    for gone in ('data-comments-form', 'data-status-form', 'data-portrait-widget'):
        assert gone not in page
    assert 'data-services' in page
    assert due.strftime('%Y') in page


def test_the_file_page_explains_a_blocked_deletion_and_the_post_changes_nothing(
        client, patient):
    closed_case(patient, stage=stages.IN_DEVELOPMENT)
    page = client.get(f'/en/patients/{patient.code}/').content.decode()
    assert 'data-delete-blocked' in page and 'data-delete-patient' not in page
    response = post_delete(client, patient)
    assert response.status_code == 302
    follow = client.get(response['Location']).content.decode()
    assert 'cannot be deleted while it has a case in progress' in follow
    assert Patient.objects.get(pk=patient.pk).status == 'active'
    assert not PatientDeletion.objects.exists()
    # The confirmation page of a blocked patient redirects back with the same reason.
    assert client.get(f'/en/patients/{patient.code}/delete/').status_code == 302


def test_a_stale_post_and_another_doctors_patient(client, other_doctor, patient):
    assert post_delete(client, patient, version=9).status_code == 302
    assert Patient.objects.get(pk=patient.pk).status == 'active'
    other = Client()
    other.force_login(other_doctor)
    assert post_delete(other, patient).status_code == 404
    assert other.get(f'/en/patients/{patient.code}/delete/').status_code == 404
    assert Patient.objects.get(pk=patient.pk).status == 'active'


def test_the_list_and_the_wizard_chooser_show_a_deleting_patient(client, patient):
    mark(patient)
    page = client.get('/en/patients/').content.decode()
    assert 'data-deleting' in page and 'Being deleted' in page
    assert 'Will be deleted on' in page
    # The case wizard's chooser lists active patients only.
    assert patient.code not in client.get('/en/start-a-case/').content.decode()


def test_the_cancel_button_gives_the_file_back(client, patient):
    mark(patient)
    patient.refresh_from_db()
    response = client.post(f'/en/patients/{patient.code}/delete/cancel/',
                           {'version': patient.version})
    assert response.status_code == 302
    page = client.get(response['Location']).content.decode()
    assert 'The deletion has been cancelled.' in page and 'data-comments-form' in page
    assert Patient.objects.get(pk=patient.pk).status == 'active'
    assert PatientDeletion.objects.get().cancelled_at is not None
    # Nothing to cancel any more.
    again = client.post(f'/en/patients/{patient.code}/delete/cancel/', {'version': 9})
    assert again.status_code == 302


def test_nothing_else_on_a_deleting_file_can_be_posted(client, patient):
    mark(patient)
    patient.refresh_from_db()
    version = patient.version
    for url, data in ((f'/en/patients/{patient.code}/comments/',
                       {'comments': 'x', 'version': version}),
                      (f'/en/patients/{patient.code}/status/', {'version': version}),
                      (f'/en/patients/{patient.code}/portrait/delete/', {})):
        response = client.post(url, data)
        assert response.status_code in (302, 404), url
    patient.refresh_from_db()
    assert (patient.comments, patient.status, patient.version) == ('', 'deleting', version)
    follow = client.post(f'/en/patients/{patient.code}/comments/',
                         {'comments': 'x', 'version': version}, follow=True)
    assert 'going to be deleted' in follow.content.decode()


def test_the_pages_in_spanish(client, patient):
    mark(patient)
    page = client.get(f'/es/patients/{patient.code}/').content.decode()
    assert 'Se eliminará el' in page and 'Cancelar la eliminación' in page
    assert 'En eliminación' in client.get('/es/patients/').content.decode()


# --- The job ----------------------------------------------------------------------------

def due_case(doctor, patient, *, files=True):
    """A closed case with a records file, an STL file, a portrait, an order and an invoice
    that carry the patient's code and an ICE deduction, then marked and due."""
    wo = closed_case(patient)
    StageChange.objects.create(work_order=wo, move='', from_stage='', to_stage='pending_assignment',
                               version=1, actor_type='system')
    StageChange.objects.create(work_order=wo, move='approve', from_stage='pending_approval',
                               to_stage='approved', version=2, actor_type='doctor',
                               actor_uuid=doctor.uid)
    objects = {}
    if files:
        objects['portrait'] = StoredObject.objects.create(
            purpose=portrait.PURPOSE, uploaded_by=doctor, owner=doctor, size=3,
            state=StoredObject.CLEAN, content_type='image/png', original_name='face-Pérez.png')
        objects['pending'] = StoredObject.objects.create(
            purpose=portrait.PURPOSE, uploaded_by=doctor, owner=doctor, size=3,
            content_type='image/png', original_name='pending-Pérez.png')
        Patient.objects.filter(pk=patient.pk).update(
            portrait=objects['portrait'], portrait_pending=objects['pending'])
        objects['records'] = StoredObject.objects.create(
            purpose='case_records', uploaded_by=doctor, owner=doctor, size=3,
            state=StoredObject.CLEAN, content_type='application/zip',
            original_name='scans-Pérez.zip')
        CaseRecords.objects.create(work_order=wo, stored_object=objects['records'],
                                   actor_type='doctor', actor_uuid=doctor.uid)
        objects['stl'] = StoredObject.objects.create(
            purpose='case_stl', size=5, state=StoredObject.CLEAN, content_type='model/stl',
            original_name='file.stl')
        CaseStlFile.objects.create(work_order=wo, stored_object=objects['stl'], size=5,
                                   content_type='model/stl', attached_at=timezone.now())
        CaseStlFile.objects.create(work_order=wo, size=7, content_type='model/stl')
        objects['case_file'] = StoredObject.objects.create(
            purpose='case_file', size=5, state=StoredObject.CLEAN,
            content_type='application/pdf', original_name='study-Pérez.pdf')
        CaseFile.objects.create(work_order=wo, stored_object=objects['case_file'], size=5,
                                content_type='application/pdf', original_name='study-Pérez.pdf',
                                attached_at=timezone.now())
        CaseFile.objects.create(work_order=wo, size=7, content_type='application/pdf',
                                original_name='half-Pérez.pdf')
    order = Order.objects.create(
        user=doctor, reference='KM-000123', state='paid', kind='service', currency='EUR',
        company_code='ES', company_legal_name='MyTP SL', net_total=Decimal('100.00'),
        discount_total=0, ice_total=0, voucher_taken=0, vat_total=Decimal('21.00'),
        total=Decimal('121.00'), actor_type='system', paid_at=timezone.now(), id=ORDER_ID)
    OrderLine.objects.create(order=order, position=1, code='TPS-1', name='TPS', quantity=1,
                             list_amount=100, discount_percent=0, discount_amount=0, ice=0,
                             voucher_share=0, net=100, vat_percent=21,
                             patient_code=patient.code)
    invoice = Invoice.objects.create(
        number='ES-EU-2026-000001', kind='order', order=order, company_code='ES',
        instance='EU', year=2026, seller_legal_name='MyTP SL', currency='EUR', net_total=100,
        discount_total=0, ice_total=0, voucher_taken=0, vat_total=21, total=121,
        issue_date=timezone.now().date(), time_zone='Europe/Madrid', actor_type='system')
    InvoiceLine.objects.create(invoice=invoice, position=1, code='TPS-1', name='TPS',
                               quantity=1, list_amount=100, discount_amount=0, ice=0,
                               voucher_share=0, net=100, vat_percent=21, tax_category='S',
                               patient_code=patient.code)
    IceDeduction.objects.create(ice_line_id=uuid.uuid4(), order_id=ORDER_ID,
                                order_line_id=uuid.uuid4(), doctor_uid=doctor.uid,
                                patient_code=patient.code, state='consumed', amount=50,
                                currency='EUR')
    mark(patient)
    return wo, objects, order, invoice


def test_the_job_before_48_hours_does_nothing(doctor, patient, archive_bucket):
    due_case(doctor, patient)
    assert run(now=due_at(patient) - timedelta(seconds=1)) == 0
    assert Patient.objects.filter(pk=patient.pk).exists() and not archive_bucket.objects
    assert not DBTaskResult.objects.exists()
    assert not OutboxEvent.objects.filter(type='work_order.deleted').exists()


def test_the_job_after_48_hours_archives_then_deletes_everything(
        doctor, patient, archive_bucket, django_capture_on_commit_callbacks, monkeypatch):
    wo, objects, order, invoice = due_case(doctor, patient)
    second_wo = closed_case(patient, stage=stages.CANCELLED, order_line_id=None, version=4)
    dropped = []
    monkeypatch.setattr('stl.service._delete_key', lambda row: dropped.append(row.pk))
    dropped_files = []
    monkeypatch.setattr('case_files.service.delete_key',
                        lambda row: dropped_files.append(row.pk))
    now = due_at(patient) + timedelta(minutes=5)
    pk, code = patient.pk, patient.code

    with django_capture_on_commit_callbacks(execute=True):
        assert run(now=now) == 1

    # The archive object exists, is write-once and verified, and has its row.
    key = f'patients/{pk}.json.age'
    assert list(archive_bucket.objects) == [key]
    put = archive_bucket.objects[key]
    assert put['ObjectLockMode'] == 'COMPLIANCE' and put['ContentType'] == 'application/octet-stream'
    archive = PatientArchive.objects.get(patient_id=pk)
    assert (archive.object_key, archive.size) == (key, len(put['Body']))
    assert archive.retain_until > now + timedelta(days=365 * 24)
    # The patient and its work orders are gone from the live tables.
    assert not Patient.objects.filter(pk=pk).exists()
    assert not WorkOrder.objects.filter(pk__in=[wo.pk, second_wo.pk]).exists()
    assert not StageChange.objects.filter(work_order_id=wo.pk).exists()
    assert not CaseRecords.objects.exists() and not CaseStlFile.objects.exists()
    assert not CaseFile.objects.exists()
    # The trace keeps the id, the actor and the times.
    trace = PatientDeletion.objects.get()
    assert (trace.patient_id, trace.code, trace.actor_type, trace.actor_uuid) == (
        pk, code, 'doctor', doctor.uid)
    assert trace.deleted_at == now and trace.archive_key == key and trace.cancelled_at is None
    assert trace.marked_at and trace.due_at
    # Orders, invoices, ICE deductions keep the code.
    assert Order.objects.get(pk=order.pk).lines.get().patient_code == code
    assert Invoice.objects.get(pk=invoice.pk).lines.get().patient_code == code
    assert IceDeduction.objects.get().patient_code == code
    # One work_order.deleted per work order, at its next version, with no patient data.
    events = {e.aggregate_id: e for e in OutboxEvent.objects.filter(type='work_order.deleted')}
    assert set(events) == {wo.pk, second_wo.pk}
    assert events[wo.pk].aggregate_version == 4 and events[second_wo.pk].aggregate_version == 5
    stamp = now.astimezone(timezone.UTC).strftime('%Y-%m-%dT%H:%M:%S')
    for work_order_id, event in events.items():
        assert set(event.payload) == {'work_order_id', 'at'}
        assert event.payload['work_order_id'] == str(work_order_id)
        assert event.payload['at'].startswith(stamp) and event.payload['at'].endswith('Z')
        assert event.region
    # Every file went through storage.service.delete as the system, with the patient's code.
    for name in ('portrait', 'pending', 'records', 'stl', 'case_file'):
        assert StoredObject.objects.get(pk=objects[name].pk).delete_requested_at is not None
    tasks = DBTaskResult.objects.filter(task_path__endswith='delete_object_task')
    assert sorted(t.args_kwargs['args'][0] for t in tasks) == sorted(
        str(o.pk) for o in objects.values())
    for task in tasks:
        assert task.args_kwargs['args'][1:] == ['system', '', 1, code]
    # The STL upload keys are dropped once the transaction commits (both rows).
    assert len(dropped) == 2
    # So are the case files' (both rows).
    assert len(dropped_files) == 2


def test_the_job_twice_does_nothing_more(doctor, patient, archive_bucket):
    due_case(doctor, patient, files=False)
    now = due_at(patient) + timedelta(hours=1)
    assert run(now=now) == 1
    assert run(now=now + timedelta(hours=1)) == 0
    assert archive_bucket.puts == 1
    assert OutboxEvent.objects.filter(type='work_order.deleted').count() == 1
    assert PatientDeletion.objects.get().deleted_at == now


def test_a_patient_with_no_work_order_is_archived_with_none_and_sends_no_event(
        patient, archive_bucket):
    mark(patient)
    assert run(now=due_at(patient)) == 1
    document = read_fake_archive(
        archive_bucket.objects[f'patients/{patient.pk}.json.age']['Body'])
    assert document['patient']['work_orders'] == [] and document['orders'] == []
    assert not OutboxEvent.objects.filter(type='work_order.deleted').exists()
    assert not Patient.objects.filter(pk=patient.pk).exists()


def test_the_archive_holds_the_patient_its_cases_and_the_summaries_and_no_maker_data(
        doctor, patient, archive_bucket):
    from accounts.models import MakerLogin
    Patient.objects.filter(pk=patient.pk).update(reference='REF-9', comments='Latex allergy')
    MakerLogin.objects.create(user=doctor, maker='other', other_name=MAKER_NAME,
                              username=MAKER_USER, password='s3cret-pass',
                              saved_at=timezone.now())
    wo, objects, order, invoice = due_case(doctor, patient)
    run(now=due_at(patient))
    body = archive_bucket.objects[f'patients/{patient.pk}.json.age']['Body']
    document = read_fake_archive(body)
    assert document['schema'] == 1 and document['kind'] == 'patient'
    assert document['doctor_uid'] == str(doctor.uid)
    row = document['patient']
    assert (row['id'], row['code'], row['first_name'], row['surname'], row['reference'],
            row['comments'], row['status']) == (
        str(patient.pk), patient.code, 'Ana', 'Pérez', 'REF-9', 'Latex allergy', 'deleting')
    [archived_wo] = row['work_orders']
    assert archived_wo['id'] == str(wo.pk) and archived_wo['stage'] == 'closed'
    assert [c['to_stage'] for c in archived_wo['stage_changes']] == [
        'pending_assignment', 'approved']
    [archived_order] = document['orders']
    assert archived_order['reference'] == 'KM-000123'
    assert archived_order['lines'][0]['patient_code'] == patient.code
    [summary] = archived_order['invoices']
    assert summary['number'] == invoice.number
    assert summary['lines'][0]['patient_code'] == patient.code
    deletion = document['deletion']
    assert deletion['patient_id'] == str(patient.pk) and deletion['actor_type'] == 'doctor'
    assert deletion['code'] == patient.code and deletion['previous_status'] == 'active'
    # Never the maker login, the file names or image bytes.
    for text in (MAKER_USER, MAKER_NAME, 's3cret-pass', 'face-Pérez', 'scans-Pérez',
                 'file.stl', 'study-Pérez', 'half-Pérez', 'image/png'):
        assert text.encode() not in body and text.encode() not in json.dumps(
            document, ensure_ascii=False).encode()


def test_bucket_down_deletes_nothing_reports_by_patient_id_and_is_retried(
        doctor, patient, archive_bucket, sentry_capture, caplog):
    import sentry_sdk
    wo, objects, *_ = due_case(doctor, patient)
    archive_bucket.put_error = ClientError(
        {'Error': {'Code': 'ServiceUnavailable', 'Message': 'Pérez'},
         'ResponseMetadata': {'HTTPStatusCode': 503}}, 'PutObject')
    caplog.set_level(logging.DEBUG)
    stats = {}
    now = due_at(patient) + timedelta(hours=1)
    assert run(now=now, stats=stats) == 0
    sentry_sdk.flush()
    assert stats == {'skipped': 0, 'failed': 1}
    assert Patient.objects.get(pk=patient.pk).status == 'deleting'
    assert WorkOrder.objects.filter(pk=wo.pk).exists()
    assert not PatientArchive.objects.exists() and not DBTaskResult.objects.exists()
    assert StoredObject.objects.get(pk=objects['portrait'].pk).delete_requested_at is None
    assert not OutboxEvent.objects.filter(type='work_order.deleted').exists()
    messages = [e.get('logentry', {}).get('message') or e.get('message')
                for e in sentry_capture.events]
    assert any(m and m.startswith(f'Patient deletion error for patient {patient.pk}: archive')
               for m in messages)
    text = json.dumps(sentry_capture.events) + caplog.text
    for secret in ('Pérez', 'Ana', patient.code, 'REF'):
        assert secret not in text
    # The next run, with the bucket back, deletes it.
    archive_bucket.put_error = None
    assert run(now=now + timedelta(hours=1)) == 1
    assert not Patient.objects.filter(pk=patient.pk).exists()


def test_a_failed_head_keeps_everything_too(doctor, patient, archive_bucket):
    due_case(doctor, patient, files=False)
    archive_bucket.head_error = ClientError({'Error': {'Code': '500'}}, 'HeadObject')
    stats = {}
    assert run(now=due_at(patient), stats=stats) == 0 and stats['failed'] == 1
    assert Patient.objects.filter(pk=patient.pk).exists()
    assert not PatientArchive.objects.exists()


def test_an_existing_archive_row_from_a_failed_run_is_verified_not_rewritten(
        doctor, patient, archive_bucket):
    due_case(doctor, patient, files=False)
    first = archive_service.write_patient(patient, PatientDeletion.objects.get())
    assert run(now=due_at(patient)) == 1
    assert archive_bucket.puts == 1
    assert PatientDeletion.objects.get().archive_key == first.object_key


def test_a_failed_patient_does_not_stop_the_others(doctor, patient, archive_bucket):
    other = service.create_patient(doctor, first_name='Luis', actor=doctor_of(patient))
    closed_case(patient)
    mark(patient)
    mark(other)
    PatientDeletion.objects.filter(patient_id=patient.pk).update(
        due_at=timezone.now() - timedelta(hours=2))
    PatientDeletion.objects.filter(patient_id=other.pk).update(
        due_at=timezone.now() - timedelta(hours=1))
    real = archive_bucket.put_object

    def put(**kwargs):
        if kwargs['Key'] == f'patients/{patient.pk}.json.age':
            raise ClientError({'Error': {'Code': '503'}}, 'PutObject')
        return real(**kwargs)
    archive_bucket.put_object = put
    stats = {}
    assert run(stats=stats) == 1 and stats['failed'] == 1
    assert Patient.objects.filter(pk=patient.pk).exists()
    assert not Patient.objects.filter(pk=other.pk).exists()


def test_an_unset_archive_setting_refuses_and_deletes_nothing(doctor, patient, settings):
    due_case(doctor, patient, files=False)
    settings.ARCHIVE_AGE_RECIPIENT = ''
    with pytest.raises(ImproperlyConfigured, match='ARCHIVE_AGE_RECIPIENT'):
        run(now=due_at(patient))
    with pytest.raises(CommandError, match='deletion refused'):
        call_command('delete_marked_patients', stdout=StringIO())
    assert Patient.objects.filter(pk=patient.pk).exists()
    assert not PatientArchive.objects.exists()


def test_a_patient_that_fails_the_check_again_is_skipped_keeps_its_mark_and_is_logged(
        doctor, patient, archive_bucket, caplog):
    caplog.set_level(logging.DEBUG)
    due_case(doctor, patient, files=False)
    closed_case(patient, stage=stages.PENDING_PAYMENT, order_id=None, order_line_id=None)
    stats = {}
    assert run(now=due_at(patient), stats=stats) == 0
    assert stats == {'skipped': 1, 'failed': 0}
    assert Patient.objects.get(pk=patient.pk).status == 'deleting'
    assert PatientDeletion.objects.get().deleted_at is None and not archive_bucket.objects
    assert f'patient {patient.pk}: deletion skipped' in caplog.text
    assert 'Pérez' not in caplog.text and patient.code not in caplog.text


def test_a_cancelled_mark_is_never_deleted(doctor, patient, archive_bucket):
    closed_case(patient)
    mark(patient)
    patient.refresh_from_db()
    service.cancel_deletion(patient, patient.version, doctor_of(patient))
    assert run(now=timezone.now() + timedelta(days=30)) == 0
    assert Patient.objects.filter(pk=patient.pk).exists() and not archive_bucket.objects


def test_an_erased_accounts_patients_are_left_to_the_purge(doctor, patient, archive_bucket,
                                                           settings):
    settings.ACCOUNT_ERASURE_RETENTION_DAYS = 30
    from accounts.erasure import erase_user
    from django.contrib.auth import get_user_model
    staff_user = get_user_model().objects.create_superuser('staff@example.net', 'x-y-z-1234567')
    due_case(doctor, patient, files=False)
    erase_user(doctor, by=staff_user)
    assert Patient.objects.get(pk=patient.pk).status == 'erased'
    assert run(now=due_at(patient) + timedelta(days=30)) == 0
    assert Patient.objects.filter(pk=patient.pk).exists() and not archive_bucket.objects
    assert PatientDeletion.objects.get().deleted_at is None


def test_the_command_prints_counts_only_and_the_hourly_job_is_in_jobs_conf(
        doctor, patient):
    due_case(doctor, patient, files=False)
    PatientDeletion.objects.update(due_at=timezone.now() - timedelta(minutes=1))
    out = StringIO()
    call_command('delete_marked_patients', stdout=out)
    assert out.getvalue().strip() == 'delete_marked_patients: 1 patients deleted'
    assert patient.code not in out.getvalue() and 'Pérez' not in out.getvalue()
    from pathlib import Path
    deploy = Path(__file__).resolve().parents[2] / 'deploy'
    job = jobs.load_jobs(deploy / 'jobs.conf')['deletepatients']
    assert (job.command, job.args, job.schedule, job.sites) == (
        'delete_marked_patients', (), '*-*-* *:40:00 UTC', ())
    assert job.crontab == '40 * * * *'


def test_no_patient_name_reaches_the_logs_of_a_mark_and_a_deletion(
        doctor, patient, caplog, archive_bucket):
    caplog.set_level(logging.DEBUG)
    closed_case(patient)
    mark(patient)
    run(now=due_at(patient))
    for secret in ('Pérez', 'Ana', 'Ana Pérez'):
        assert secret not in caplog.text
    assert str(patient.pk) in caplog.text


def test_expired_patient_archive_rows_are_deleted(patient):
    PatientArchive.objects.create(patient_id=uuid.uuid4(), object_key='patients/x.json.age',
                                  sha256='0' * 64, size=1,
                                  retain_until=timezone.now() - timedelta(days=1))
    kept = PatientArchive.objects.create(
        patient_id=uuid.uuid4(), object_key='patients/y.json.age', sha256='0' * 64, size=1,
        retain_until=timezone.now() + timedelta(days=1))
    assert archive_service.delete_expired() == 1
    assert list(PatientArchive.objects.all()) == [kept]


def test_the_account_archive_format_is_untouched(doctor, patient):
    document = archive_service.build(doctor)
    assert document['schema'] == 1 and 'kind' not in document
    assert set(document) == {'schema', 'archived_at', 'account', 'consents',
                             'fiscal_entities', 'shipping_addresses', 'patients', 'orders',
                             'deletion_traces'}


# --- Review fixes F1 to F5 ---------------------------------------------------------------

def make_order(doctor, patient, state='checkout', reference='KM-000777'):
    order = Order.objects.create(
        user=doctor, reference=reference, state=state, kind='service', currency='EUR',
        company_code='ES', company_legal_name='MyTP SL', net_total=Decimal('100.00'),
        discount_total=0, ice_total=0, voucher_taken=0, vat_total=Decimal('21.00'),
        total=Decimal('121.00'), actor_type='system')
    OrderLine.objects.create(order=order, position=1, code='TPS-1', name='TPS', quantity=1,
                             list_amount=100, discount_percent=0, discount_amount=0, ice=0,
                             voucher_share=0, net=100, vat_percent=21,
                             patient_code=patient.code)
    return order


def test_f1_the_job_claims_the_deletion_so_a_later_cancel_is_refused(
        doctor, patient, archive_bucket):
    closed_case(patient)
    mark(patient)
    archive_bucket.put_error = ClientError({'Error': {'Code': '503'}}, 'PutObject')
    stats = {}
    assert run(now=due_at(patient), stats=stats) == 0 and stats['failed'] == 1
    row = PatientDeletion.objects.get()
    assert row.archive_started_at is not None
    patient.refresh_from_db()
    with pytest.raises(service.DeletionNotCancellable, match='already in progress'):
        service.cancel_deletion(patient, patient.version, doctor_of(patient))
    assert Patient.objects.get(pk=patient.pk).status == 'deleting'
    assert PatientDeletion.objects.get().cancelled_at is None


def test_f1_a_claimed_row_is_finished_by_the_next_run(doctor, patient, archive_bucket):
    closed_case(patient)
    mark(patient)
    archive_bucket.put_error = ClientError({'Error': {'Code': '503'}}, 'PutObject')
    run(now=due_at(patient))
    first = PatientDeletion.objects.get().archive_started_at
    archive_bucket.put_error = None
    assert run(now=due_at(patient) + timedelta(hours=1)) == 1
    row = PatientDeletion.objects.get()
    assert row.deleted_at is not None and row.archive_started_at == first
    assert not Patient.objects.filter(pk=patient.pk).exists()


def test_f1_the_cancel_button_shows_the_refusal(client, patient, archive_bucket):
    mark(patient)
    PatientDeletion.objects.update(archive_started_at=timezone.now())
    patient.refresh_from_db()
    response = client.post(f'/en/patients/{patient.code}/delete/cancel/',
                           {'version': patient.version}, follow=True)
    assert 'can no longer be cancelled' in response.content.decode()
    assert Patient.objects.get(pk=patient.pk).status == 'deleting'


@pytest.mark.parametrize('state', ['checkout', 'pending_payment'])
def test_f2_an_open_order_line_blocks_the_mark(doctor, patient, state):
    make_order(doctor, patient, state)
    with pytest.raises(service.OrderInProgress):
        mark(patient)
    assert isinstance(service.OrderInProgress('x'), service.DeletionBlocked)
    patient.refresh_from_db()
    assert patient.status == 'active' and not PatientDeletion.objects.exists()


@pytest.mark.parametrize('state', ['cancelled', 'expired', 'paid'])
def test_f2_the_mark_is_allowed_once_the_order_is_no_longer_open(doctor, patient, state):
    order = make_order(doctor, patient, 'checkout')
    Order.objects.filter(pk=order.pk).update(state=state)
    assert mark(patient).status == 'deleting'


def test_f2_another_doctors_or_patients_open_order_does_not_block(doctor, patient):
    other = service.create_patient(doctor, first_name='Luis', actor=doctor_of(patient))
    make_order(doctor, other, 'checkout')
    assert mark(patient).status == 'deleting'


def test_f2_the_page_and_the_post_explain_an_order_in_progress(client, doctor, patient):
    make_order(doctor, patient, 'checkout')
    page = client.get(f'/en/patients/{patient.code}/').content.decode()
    assert 'data-delete-blocked' in page and 'order in progress' in page
    response = post_delete(client, patient)
    follow = client.get(response['Location']).content.decode()
    assert 'has an order in progress' in follow
    assert Patient.objects.get(pk=patient.pk).status == 'active'
    es = client.get(f'/es/patients/{patient.code}/').content.decode()
    assert 'pedido en curso' in es


def test_f2_the_transfer_hold_and_the_payment_fail_cleanly_on_a_deleting_patient(
        doctor, patient):
    mark(patient)
    order = make_order(doctor, patient, 'pending_payment')
    with pytest.raises(service.WorkOrderRefused):
        service.hold_work_orders_for_transfer(order)
    with pytest.raises(service.WorkOrderRefused):
        service.create_work_orders_for_order(order)
    assert not WorkOrder.objects.filter(patient=patient).exists()
    assert Patient.objects.get(pk=patient.pk).status == 'deleting'


def test_f2_the_hold_locks_the_patient_row(doctor, patient, monkeypatch):
    seen = []
    real = Patient.objects.select_for_update

    def spy(*args, **kwargs):
        seen.append(1)
        return real(*args, **kwargs)
    monkeypatch.setattr(Patient.objects, 'select_for_update', spy)
    order = make_order(doctor, patient, 'pending_payment')
    service.hold_work_orders_for_transfer(order)
    assert seen and WorkOrder.objects.filter(patient=patient, stage='pending_payment').exists()


def test_f2_the_remote_mark_is_409_with_an_open_order(doctor, patient):
    make_order(doctor, patient, 'pending_payment')
    with pytest.raises(service.OrderInProgress):
        service.mark_for_deletion(patient, 1, staff(), role='sysadmin')


def test_f4_a_deleting_patient_is_read_only_for_the_records_mark(doctor, patient):
    from records import service as records_service
    wo = WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(),
                                  stage=stages.PROCESSING_PRESCRIPTION, actor_type='system',
                                  version=2)
    obj = StoredObject.objects.create(purpose='case_records', uploaded_by=doctor, owner=doctor,
                                      size=3, state=StoredObject.CLEAN)
    CaseRecords.objects.create(work_order=wo, stored_object=obj, actor_type='doctor',
                               actor_uuid=doctor.uid)
    StageChange.objects.create(work_order=wo, move=records_service.MOVE,
                               from_stage='pending_registers_upload',
                               to_stage='processing_prescription', version=2,
                               actor_type='doctor', actor_uuid=doctor.uid)
    Patient.objects.filter(pk=patient.pk).update(status='deleting')
    with pytest.raises(records_service.NotMarkable):
        records_service.mark_uploaded(wo, 2, staff(), role='sysadmin')
    assert CaseRecords.objects.get().marked_at is None
    Patient.objects.filter(pk=patient.pk).update(status='active')
    assert records_service.mark_uploaded(wo, 2, staff(), role='sysadmin')


def test_f4_a_deleting_patient_is_read_only_for_the_stl_removal(doctor, patient):
    from stl import service as stl_service
    from patients.tests.conftest import IN_HOUSE
    wo = WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(),
                                  stage=stages.APPROVED, actor_type='system', version=2,
                                  product_id=uuid.UUID(IN_HOUSE['medium']))
    obj = StoredObject.objects.create(purpose='case_stl', size=5, state=StoredObject.CLEAN)
    row = CaseStlFile.objects.create(work_order=wo, stored_object=obj, size=5,
                                     content_type='model/stl', attached_at=timezone.now())
    Patient.objects.filter(pk=patient.pk).update(status='deleting')
    with pytest.raises(stl_service.NotAllowed):
        stl_service.remove(wo, 2, staff(), 'sysadmin', row.pk)
    assert CaseStlFile.objects.get().removed_at is None
    Patient.objects.filter(pk=patient.pk).update(status='active')
    stl_service.remove(wo, 2, staff(), 'sysadmin', row.pk)
    assert CaseStlFile.objects.get().removed_at is not None


def test_f5_an_exception_for_one_patient_does_not_stop_the_others(
        doctor, patient, archive_bucket, monkeypatch, sentry_capture):
    import sentry_sdk
    other = service.create_patient(doctor, first_name='Luis', actor=doctor_of(patient))
    for p in (patient, other):
        closed_case(p, order_line_id=uuid.uuid4())
        mark(p)
    PatientDeletion.objects.filter(patient_id=patient.pk).update(
        due_at=timezone.now() - timedelta(hours=2))
    PatientDeletion.objects.filter(patient_id=other.pk).update(
        due_at=timezone.now() - timedelta(hours=1))
    real = service._remove_patient

    def boom(locked, deletion, archive, now):
        if locked.pk == patient.pk:
            raise RuntimeError('Pérez broke it')
        return real(locked, deletion, archive, now)
    monkeypatch.setattr(service, '_remove_patient', boom)
    out = StringIO()
    call_command('delete_marked_patients', stdout=out)
    sentry_sdk.flush()
    assert 'delete_marked_patients: 1 patients deleted' in out.getvalue()
    assert '1 patient(s) kept' in out.getvalue()
    # The failed patient is whole (its transaction rolled back); the other is gone.
    assert Patient.objects.get(pk=patient.pk).status == 'deleting'
    assert WorkOrder.objects.filter(patient=patient).exists()
    assert PatientDeletion.objects.get(patient_id=patient.pk).deleted_at is None
    assert not Patient.objects.filter(pk=other.pk).exists()
    messages = [e.get('logentry', {}).get('message') or e.get('message')
                for e in sentry_capture.events]
    assert any(m and m.startswith(f'Patient deletion error for patient {patient.pk}: delete')
               for m in messages)
    assert 'Pérez' not in json.dumps(sentry_capture.events) + out.getvalue()
    # The next run, once it works, deletes it too (the archive row is reused).
    monkeypatch.setattr(service, '_remove_patient', real)
    assert run() == 1
    assert not Patient.objects.filter(pk=patient.pk).exists()


def test_a_deleting_patient_is_read_only_for_the_case_file_removal(doctor, patient):
    from case_files import service as files_service
    wo = WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(),
                                  stage=stages.APPROVED, actor_type='system', version=2)
    obj = StoredObject.objects.create(purpose='case_file', size=5, state=StoredObject.CLEAN)
    row = CaseFile.objects.create(work_order=wo, stored_object=obj, size=5,
                                  content_type='application/pdf', attached_at=timezone.now())
    Patient.objects.filter(pk=patient.pk).update(status='deleting')
    with pytest.raises(files_service.NotAllowed):
        files_service.remove(wo, 2, staff(), 'sysadmin', row.pk)
    assert CaseFile.objects.get().removed_at is None
    Patient.objects.filter(pk=patient.pk).update(status='active')
    files_service.remove(wo, 2, staff(), 'sysadmin', row.pk)
    assert CaseFile.objects.get().removed_at is not None

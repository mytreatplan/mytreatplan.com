"""The doctor's side of the STL files (epic-case-lifecycle 10.9, L8): the section appears only
for an approved in-house case and lists only clean, not removed files; each download is a
logged 302 to a 5-minute URL; another doctor's or an erased patient's is a 404; no patient or
file name in the page, a URL or a log line (AD-23). The staff side is tested with the remote
resource (integration/tests/test_remote_case_stl.py)."""
import logging
import uuid
from urllib.parse import parse_qs, urlsplit

import pytest
from django.test import Client
from django.utils import timezone

from integration.models import RemoteAccess
from mytp_core import stages
from patients import slots
from patients.models import Patient, WorkOrder
from patients.tests.conftest import IN_HOUSE, VO_ONE
from stl import service
from stl.models import CaseStlFile, CaseStlLink
from storage import purposes, s3
from storage.models import StoredObject

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls', 'fake_bucket')]


@pytest.fixture(autouse=True)
def purpose_registered():
    purposes.unregister(service.PURPOSE)
    service.register()
    yield


def browser(user):
    client = Client()
    client.force_login(user)
    return client


def page_url(patient):
    return f'/en/patients/{patient.code}/'


def download_url(patient, object_id):
    return f'{page_url(patient)}stl/{object_id}/'


def html(response):
    return response.content.decode()


def case(patient, stage=stages.APPROVED, product=IN_HOUSE['medium']):
    return WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(),
                                    product_id=product, stage=stage, actor_type='system')


def stl_file(wo, doctor, state=StoredObject.CLEAN, name='Pérez molars.stl', removed=False):
    obj = StoredObject.objects.create(purpose=service.PURPOSE, owner=doctor, size=2048,
                                      state=state, content_type='model/stl',
                                      original_name=name)
    return CaseStlFile.objects.create(
        id=obj.pk, work_order=wo, stored_object=obj, size=2048, content_type='model/stl',
        attached_at=timezone.now(), removed_at=timezone.now() if removed else None)


def test_nothing_before_approval(doctor, patient):
    wo = case(patient, stages.PENDING_APPROVAL)
    row = stl_file(wo, doctor)
    client = browser(doctor)
    assert 'data-case-stl' not in html(client.get(page_url(patient)))
    assert client.get(download_url(patient, row.pk)).status_code == 404
    assert not RemoteAccess.objects.filter(outcome='granted').exists()


def test_an_approved_case_lists_its_clean_files_and_each_download_is_logged(
        doctor, patient, caplog):
    caplog.set_level(logging.DEBUG)
    wo = case(patient)
    first, second = stl_file(wo, doctor), stl_file(wo, doctor)
    stl_file(wo, doctor, state=StoredObject.QUARANTINE)
    stl_file(wo, doctor, state=StoredObject.REJECTED)
    stl_file(wo, doctor, removed=True)
    gone = stl_file(wo, doctor)
    StoredObject.objects.filter(pk=gone.pk).update(delete_requested_at=timezone.now())
    client = browser(doctor)
    page = html(client.get(page_url(patient)))
    assert page.count('data-stl-file') == 2 and 'Download STL file 1' in page
    assert 'Download STL file 2' in page and 'Download STL file 3' not in page
    assert download_url(patient, first.pk) in page and download_url(patient, second.pk) in page
    assert 'molars' not in page
    response = client.get(download_url(patient, first.pk))
    assert response.status_code == 302
    target = urlsplit(response['Location'])
    query = parse_qs(target.query)
    assert target.path == f'/clean/{first.pk}' and query['X-Amz-Expires'] == ['300']
    assert query['response-content-disposition'] == [
        f'attachment; filename="{first.pk}.stl"']
    (record,) = RemoteAccess.objects.filter(outcome='granted')
    assert (record.resource, record.object_id, record.purpose, record.access_reason,
            record.actor_type, record.actor_uuid) == (
        'stored_object', str(first.pk), 'case_stl', 'stl_download', 'doctor', doctor.uid)
    # AD-23: no file name anywhere but the encrypted field, no patient name in logs.
    for secret in ('molars', 'Ana', 'Pérez'):
        assert secret not in caplog.text and secret not in response['Location']
    # The files not offered are a 404.
    for hidden in StoredObject.objects.exclude(state=StoredObject.CLEAN):
        assert client.get(download_url(patient, hidden.pk)).status_code == 404
    for row in CaseStlFile.objects.filter(removed_at__isnull=False):
        assert client.get(download_url(patient, row.pk)).status_code == 404
    assert client.get(download_url(patient, gone.pk)).status_code == 404


def test_another_doctor_and_an_erased_patient_get_a_404_and_no_url(
        doctor, other_doctor, patient, monkeypatch):
    wo = case(patient)
    row = stl_file(wo, doctor)
    monkeypatch.setattr(s3, 'presign_download',
                        lambda *a, **k: pytest.fail('no URL may be made'))
    assert browser(other_doctor).get(download_url(patient, row.pk)).status_code == 404
    # Their own patient's code with another doctor's file.
    mine = Patient.objects.create(doctor=other_doctor, first_name='B', surname='C')
    assert browser(other_doctor).get(download_url(mine, row.pk)).status_code == 404
    Patient.objects.filter(pk=patient.pk).update(status=Patient.ERASED)
    assert browser(doctor).get(download_url(patient, row.pk)).status_code == 404
    assert not RemoteAccess.objects.filter(outcome='granted').exists()


def test_a_download_needs_a_login(doctor, patient):
    row = stl_file(case(patient), doctor)
    response = Client().get(download_url(patient, row.pk))
    assert response.status_code == 302 and response['Location'].startswith('/en/login/')


def test_no_url_without_the_access_record(doctor, patient, monkeypatch):
    row = stl_file(case(patient), doctor)
    from integration import access_log
    monkeypatch.setattr(access_log, 'record_granted', lambda **kw: (_ for _ in ()).throw(
        access_log.AccessLogUnavailable('down')))
    monkeypatch.setattr(s3, 'presign_download',
                        lambda *a, **k: pytest.fail('no URL may be made'))
    assert browser(doctor).get(download_url(patient, row.pk)).status_code == 503


def test_a_virtuaortho_case_has_no_stl_section_or_download(doctor, patient):
    row = stl_file(case(patient, product=VO_ONE['medium']), doctor)
    client = browser(doctor)
    assert 'data-case-stl' not in html(client.get(page_url(patient)))
    assert client.get(download_url(patient, row.pk)).status_code == 404


def test_the_section_is_in_the_case_actions_slot_and_the_purpose_is_download_only(
        doctor, patient):
    assert 'case_stl' in slots._registry[slots.CASE_ACTIONS]
    purpose = purposes.get('case_stl')
    assert purpose.max_size == 1024 ** 3 and purpose.unclaimed_after is not None
    assert not purposes.may_upload(purpose, doctor)


def test_approving_the_case_makes_the_files_appear(advanced, patient):
    wo = case(patient, stages.PENDING_APPROVAL)
    row = stl_file(wo, advanced)
    client = browser(advanced)
    assert 'data-case-stl' not in html(client.get(page_url(patient)))
    assert client.get(download_url(patient, row.pk)).status_code == 404
    wo.refresh_from_db()
    response = client.post(f'{page_url(patient)}approve/', {'version': wo.version})
    assert response.status_code == 302
    wo.refresh_from_db()
    assert wo.stage == stages.APPROVED
    page = html(client.get(page_url(patient)))
    assert 'data-case-stl' in page and download_url(patient, row.pk) in page
    assert client.get(download_url(patient, row.pk)).status_code == 302


# --- The third-party link (epic-clinical-ops 11.4) -------------------------------------

LINK = 'https://share.example/stl/abc?x=1&y=2'


def test_the_link_shows_beside_the_files_once_approved_and_an_empty_one_shows_nothing(
        doctor, patient):
    wo = case(patient)
    stl_file(wo, doctor)
    client = browser(doctor)
    assert 'data-stl-link' not in html(client.get(page_url(patient)))
    CaseStlLink.objects.create(work_order=wo, url=LINK)
    page = html(client.get(page_url(patient)))
    assert 'data-stl-file' in page and 'data-stl-link' in page
    assert 'href="https://share.example/stl/abc?x=1&amp;y=2"' in page
    assert 'rel="noopener noreferrer"' in page
    CaseStlLink.objects.all().delete()
    assert 'data-stl-link' not in html(client.get(page_url(patient)))


def test_a_link_without_clean_files_still_shows_on_an_approved_case(doctor, patient):
    wo = case(patient)
    CaseStlLink.objects.create(work_order=wo, url=LINK)
    page = html(browser(doctor).get(page_url(patient)))
    assert 'data-stl-link' in page and 'data-stl-file' not in page


def test_the_link_is_not_shown_before_approval_or_to_another_doctor(
        doctor, other_doctor, patient):
    wo = case(patient, stages.PENDING_APPROVAL)
    CaseStlLink.objects.create(work_order=wo, url=LINK)
    assert 'share.example' not in html(browser(doctor).get(page_url(patient)))
    WorkOrder.objects.filter(pk=wo.pk).update(stage=stages.APPROVED)
    assert browser(other_doctor).get(page_url(patient)).status_code == 404


def test_a_virtuaortho_case_shows_no_link(doctor, patient):
    wo = case(patient, product=VO_ONE['medium'])
    CaseStlLink.objects.create(work_order=wo, url=LINK)
    assert 'share.example' not in html(browser(doctor).get(page_url(patient)))

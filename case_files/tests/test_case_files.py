"""The doctor's side of the case files (epic-clinical-ops 11.14): the section lists the clean,
not removed files of each work order of the patient, under their original names; each download
is a logged 302 to a 5-minute URL saved under the original name; another doctor's or an erased
patient's is a 404; no patient name or file name in a URL or a log line (AD-23). The staff
side is tested with the remote resource (integration/tests/test_remote_case_files.py)."""
import logging
import uuid
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from django.test import Client
from django.utils import timezone

from case_files import service
from case_files.models import CaseFile
from integration.models import RemoteAccess
from mytp_core import stages
from patients import slots
from patients.models import Patient, WorkOrder
from patients.tests.conftest import IN_HOUSE, VO_ONE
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
    return f'{page_url(patient)}files/{object_id}/'


def html(response):
    return response.content.decode()


def case(patient, stage=stages.IN_DEVELOPMENT, product=VO_ONE['medium']):
    return WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(),
                                    product_id=product, stage=stage, actor_type='system')


def case_file(wo, doctor, state=StoredObject.CLEAN, name='Pérez study.pdf', removed=False):
    obj = StoredObject.objects.create(purpose=service.PURPOSE, owner=doctor, size=2048,
                                      state=state, content_type='application/pdf',
                                      original_name=name)
    return CaseFile.objects.create(
        id=obj.pk, work_order=wo, stored_object=obj, size=2048, content_type='application/pdf',
        original_name=name, attached_at=timezone.now(),
        removed_at=timezone.now() if removed else None)


@pytest.mark.parametrize('product', [VO_ONE['medium'], IN_HOUSE['medium']])
@pytest.mark.parametrize('stage', [stages.IN_DEVELOPMENT, stages.APPROVED, stages.CLOSED])
def test_clean_files_are_listed_in_any_stage_and_category_and_each_download_is_logged(
        doctor, patient, caplog, product, stage):
    # INFO: botocore's own DEBUG lines carry the presigned URL, which names the file.
    caplog.set_level(logging.INFO)
    wo = case(patient, stage, product)
    first, second = case_file(wo, doctor, name='Pérez study.pdf'), case_file(wo, doctor)
    case_file(wo, doctor, state=StoredObject.QUARANTINE)
    case_file(wo, doctor, state=StoredObject.REJECTED)
    case_file(wo, doctor, removed=True)
    gone = case_file(wo, doctor)
    StoredObject.objects.filter(pk=gone.pk).update(delete_requested_at=timezone.now())
    client = browser(doctor)
    page = html(client.get(page_url(patient)))
    assert page.count('data-case-file-download') == 2 and 'Pérez study.pdf' in page
    assert download_url(patient, first.pk) in page and download_url(patient, second.pk) in page
    response = client.get(download_url(patient, first.pk))
    assert response.status_code == 302
    target = urlsplit(response['Location'])
    query = parse_qs(target.query)
    assert target.path == f'/clean/{first.pk}' and query['X-Amz-Expires'] == ['300']
    # No name in the URL at all (query included), and no filename override: the object's own
    # stored Content-Disposition applies.
    assert 'response-content-disposition' not in query
    for part in ('study', 'rez', 'P%C3', 'pdf%22', 'filename'):
        assert part not in response['Location']
    (record,) = RemoteAccess.objects.filter(outcome='granted')
    assert (record.resource, record.object_id, record.purpose, record.access_reason,
            record.actor_type, record.actor_uuid) == (
        'stored_object', str(first.pk), 'case_file', 'case_file_download', 'doctor',
        doctor.uid)
    # AD-23: no file or patient name in logs or in the URL path.
    for secret in ('study', 'Ana', 'Pérez'):
        assert secret not in caplog.text and secret not in unquote(target.path)
    # The files not offered are a 404.
    for hidden in StoredObject.objects.exclude(state=StoredObject.CLEAN):
        assert client.get(download_url(patient, hidden.pk)).status_code == 404
    for row in CaseFile.objects.filter(removed_at__isnull=False):
        assert client.get(download_url(patient, row.pk)).status_code == 404
    assert client.get(download_url(patient, gone.pk)).status_code == 404


def test_each_work_order_lists_its_own_files(doctor, patient):
    first, second = case(patient, stages.CLOSED), case(patient, product=IN_HOUSE['medium'])
    case_file(first, doctor, name='one.pdf')
    case_file(second, doctor, name='two.zip')
    page = html(browser(doctor).get(page_url(patient)))
    assert page.count('data-case-files-case') == 2
    assert 'one.pdf' in page and 'two.zip' in page


def test_no_files_no_section(doctor, patient):
    case(patient)
    assert 'data-case-files' not in html(browser(doctor).get(page_url(patient)))


def test_another_doctor_and_an_erased_patient_get_a_404_and_no_url(
        doctor, other_doctor, patient, monkeypatch):
    row = case_file(case(patient), doctor)
    monkeypatch.setattr(s3, 'presign_download',
                        lambda *a, **k: pytest.fail('no URL may be made'))
    assert browser(other_doctor).get(download_url(patient, row.pk)).status_code == 404
    mine = Patient.objects.create(doctor=other_doctor, first_name='B', surname='C')
    assert browser(other_doctor).get(download_url(mine, row.pk)).status_code == 404
    Patient.objects.filter(pk=patient.pk).update(status=Patient.ERASED)
    assert browser(doctor).get(download_url(patient, row.pk)).status_code == 404
    assert not RemoteAccess.objects.filter(outcome='granted').exists()


def test_a_download_needs_a_login(doctor, patient):
    row = case_file(case(patient), doctor)
    response = Client().get(download_url(patient, row.pk))
    assert response.status_code == 302 and response['Location'].startswith('/en/login/')


def test_no_url_without_the_access_record(doctor, patient, monkeypatch):
    row = case_file(case(patient), doctor)
    from integration import access_log
    monkeypatch.setattr(access_log, 'record_granted', lambda **kw: (_ for _ in ()).throw(
        access_log.AccessLogUnavailable('down')))
    monkeypatch.setattr(s3, 'presign_download',
                        lambda *a, **k: pytest.fail('no URL may be made'))
    assert browser(doctor).get(download_url(patient, row.pk)).status_code == 503


def test_the_section_is_in_the_case_actions_slot_and_the_purpose_is_download_only(
        doctor, patient):
    assert 'case_files' in slots._registry[slots.CASE_ACTIONS]
    purpose = purposes.get('case_file')
    assert purpose.max_size == 1024 ** 3 and purpose.unclaimed_after is not None
    assert not purposes.may_upload(purpose, doctor)


@pytest.mark.parametrize('name, expected', [
    ('plain name.pdf', 'attachment; filename="plain name.pdf"'),
    ('a"b\\c.pdf', 'attachment; filename="a_b_c.pdf"; filename*=UTF-8\'\'a%22b%5Cc.pdf'),
    ('año.pdf', 'attachment; filename="a_o.pdf"; filename*=UTF-8\'\'a%C3%B1o.pdf')])
def test_the_download_header_is_safe_for_any_name(name, expected):
    assert s3.content_disposition(name) == expected


@pytest.mark.parametrize('raw, cleaned', [
    ('C:\\Users\\me\\study.pdf', 'study.pdf'), ('../../etc/x.zip', 'x.zip'),
    ('a\x00b\x1f\u202e.pdf', 'ab.pdf'), ('  spaced.pdf  ', 'spaced.pdf'), (None, ''),
    ('é' * 300, 'é' * 255)])
def test_clean_name(raw, cleaned):
    assert service.clean_name(raw) == cleaned


def test_the_download_name_is_the_uuid_for_the_other_purposes(doctor):
    from storage import service as storage_service
    obj = StoredObject.objects.create(purpose='case_records', owner=doctor, size=1,
                                      original_name='x.pdf')
    assert storage_service.download_filename(obj) == f'{obj.pk}.pdf'

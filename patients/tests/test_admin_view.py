"""The service functions behind the admin site's patient list and file (epic-clinical-ops
11.6): the admin comment (`update_admin_comment`), the live-case scope of a Clinical User and the
search (`search`: a code prefix or the words of the name, accent- and case-blind, the status
filter, the page). Test values are fixed and non-secret."""
import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from integration.models import OutboxEvent
from mytp_core.contracts import PatientQuery
from patients import service
from patients.models import Patient, WorkOrder

pytestmark = pytest.mark.django_db

STAFF = service.Actor('admin', uuid.UUID('c1c1c1c1-0000-4000-8000-0000000000c1'))
OTHER = uuid.UUID('a5a5a5a5-0000-4000-8000-0000000000a5')


def make(doctor, first, surname, status='active', age=0):
    patient = service.create_patient(doctor, first_name=first, surname=surname,
                                     actor=service.Actor('doctor', doctor.uid))
    Patient.objects.filter(pk=patient.pk).update(
        status=status, created_at=timezone.now() - timedelta(minutes=age))
    return Patient.objects.get(pk=patient.pk)


def case(patient, assignee=STAFF.uuid, stage='in_development'):
    return WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(), stage=stage,
                                    actor_type='system', assignee_uuid=assignee)


# --- The admin comment ------------------------------------------------------------------

def test_the_admin_comment_is_stored_with_its_author_and_time_and_raises_the_version(patient):
    events = OutboxEvent.objects.count()
    saved = service.update_admin_comment(patient, '  call the lab  ', 1, STAFF)
    assert saved.admin_comment == 'call the lab' and saved.version == 2
    assert saved.admin_comment_by_uuid == STAFF.uuid and saved.admin_comment_at is not None
    assert (saved.actor_type, saved.actor_uuid) == ('admin', STAFF.uuid)
    # The doctor's own comments are untouched, and no event is sent.
    assert saved.comments == patient.comments
    assert OutboxEvent.objects.count() == events


def test_the_admin_comment_is_checked_and_versioned(patient):
    with pytest.raises(service.StaleVersion) as stale:
        service.update_admin_comment(patient, 'x', 9, STAFF)
    assert stale.value.current == 1
    with pytest.raises(service.PatientInvalid):
        service.update_admin_comment(patient, 'x' * 4001, 1, STAFF)
    assert service.update_admin_comment(patient, 'é' * 4000, 1, STAFF).version == 2
    assert service.update_admin_comment(patient, '', 2, STAFF).admin_comment == ''
    # Only an admin user writes it.
    with pytest.raises(service.InvalidActor):
        service.update_admin_comment(patient, 'x', 3, service.SYSTEM_ACTOR)
    with pytest.raises(service.InvalidActor):
        service.update_admin_comment(patient, 'x', 3, service.Actor('doctor', uuid.uuid4()))


def test_the_admin_comment_is_stored_encrypted_and_refused_on_a_deleting_or_erased_patient(
        patient):
    from django.db import connection
    service.update_admin_comment(patient, 'secret staff note', 1, STAFF)
    with connection.cursor() as cursor:
        cursor.execute('select admin_comment from patients_patient')
        (stored,) = cursor.fetchone()
    assert 'secret staff note' not in stored
    Patient.objects.filter(pk=patient.pk).update(status='deleting')
    with pytest.raises(service.PatientInvalid):
        service.update_admin_comment(patient, 'x', 2, STAFF)
    Patient.objects.filter(pk=patient.pk).update(status='erased')
    with pytest.raises(service.PatientInvalid):
        service.update_admin_comment(patient, 'x', 2, STAFF)


# --- The scope of a Clinical User ---------------------------------------------------------

def test_only_a_live_case_assigned_to_the_admin_user_puts_a_patient_in_their_scope(doctor):
    mine = make(doctor, 'Ana', 'Uno')
    closed = make(doctor, 'Bea', 'Dos')
    theirs = make(doctor, 'Cris', 'Tres')
    nobody = make(doctor, 'Dora', 'Cuatro')
    case(mine)
    case(closed, stage='closed')
    case(theirs, assignee=OTHER)
    assert list(service.assigned_to(STAFF.uuid)) == [mine]
    assert service.has_live_work_order_assigned_to(mine, STAFF.uuid)
    for patient in (closed, theirs, nobody):
        assert not service.has_live_work_order_assigned_to(patient, STAFF.uuid)


# --- The search ---------------------------------------------------------------------------

def query(**values):
    return PatientQuery(**values)


def test_the_search_filters_by_status_and_never_lists_erased_patients(doctor):
    active = make(doctor, 'Ana', 'Uno', age=1)
    inactive = make(doctor, 'Bea', 'Dos', status='inactive', age=2)
    deleting = make(doctor, 'Cris', 'Tres', status='deleting', age=3)
    make(doctor, 'Dora', 'Cuatro', status='erased', age=4)
    for status, expected in (('active', [active]), ('inactive', [inactive]),
                             ('deleting', [deleting]), ('all', [active, inactive, deleting])):
        found, total, pages = service.search(query(status=status))
        assert found == expected and total == len(expected) and pages == 1


def test_the_search_matches_a_code_prefix_or_every_word_of_the_name(doctor):
    garcia = make(doctor, 'Ana', 'García', age=1)
    lopez = make(doctor, 'Luis', 'López Ramírez', age=2)
    assert service.search(query(q=garcia.code.lower()))[0] == [garcia]
    assert service.search(query(q=garcia.code[:5]))[0] == [
        p for p in (garcia, lopez) if p.code.startswith(garcia.code[:5])]
    # A term without a hyphen is a name word only: `eu` is not every EU patient.
    assert service.search(query(q='eu'))[0] == []
    assert service.search(query(q='EU-'))[0] == [garcia, lopez]
    assert service.search(query(q='GARCIA'))[0] == [garcia]
    assert service.search(query(q='lopez ramirez'))[0] == [lopez]
    assert service.search(query(q='ana ramirez'))[0] == []
    assert service.search(query(q='ramírez'))[0] == [lopez]
    # A word is part of the first name or the surname, not the doctor's reference.
    assert service.search(query(q='nothing'))[0] == []


def test_the_search_is_paged_newest_first_and_counts_the_total(doctor):
    made = [make(doctor, f'N{i:03d}', 'Lista', age=i) for i in range(120)]
    first, total, pages = service.search(query())
    assert first == made[:50] and (total, pages) == (120, 3)
    assert service.search(query(page=3))[0] == made[100:]
    assert service.search(query(page=4)) == ([], 120, 3)
    found, total, pages = service.search(query(q='lista', page=2))
    assert found == made[50:100] and (total, pages) == (120, 3)
    assert service.search(query(q='nobody')) == ([], 0, 0)


def test_the_search_keeps_only_the_patients_assigned_to_the_admin_user(doctor):
    mine = make(doctor, 'Ana', 'Uno', age=1)
    make(doctor, 'Bea', 'Dos', age=2)
    case(mine)
    assert service.search(query(), assignee=STAFF.uuid)[0] == [mine]
    assert service.search(query(q='dos'), assignee=STAFF.uuid)[0] == []
    assert len(service.search(query())[0]) == 2

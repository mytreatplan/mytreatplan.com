"""Case assignment proposal and its 24 h confirmation (epic-case-lifecycle 10.10): one test
per row of the plan's matrix. Remote writes are signed as the admin site (see
test_remote_work_orders); the job is run through the service and the command with `now=`
shifts. No patient name in a test."""
import logging
import uuid
from datetime import timedelta
from io import StringIO
from pathlib import Path

import pytest
from django.core import mail
from django.core.management import call_command
from django.test import Client
from django.utils import timezone
from django_tasks_db.models import DBTaskResult

from integration.models import OutboxEvent
from integration.tests.test_remote_work_orders import (ASSIGNEE, ME, OTHER, admin_site,  # noqa: F401
                                                       client, post, read, rows)
from integration.tests.test_remote_work_orders import body as move_body
from mytp_core import jobs
from notifications import sms
from notifications.models import Message
from notifications.tasks import send_message
from integration.work_orders import build
from patients import service
from patients.models import Patient, PatientDeletion, StageChange, WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls', 'admin_site')]

STAFF = service.Actor('admin', uuid.UUID(ME))


@pytest.fixture
def case(patient):
    return WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(),
                                    stage='pending_assignment', actor_type='system',
                                    code='TPS-1')


@pytest.fixture
def capture(django_capture_on_commit_callbacks):
    def run(fn):
        with django_capture_on_commit_callbacks(execute=True):
            return fn()
    return run


def propose_body(case, assignee=ASSIGNEE, expected=None, key=None):
    return {'idempotency_key': key or str(uuid.uuid4()),
            'expected_version': case.version if expected is None else expected,
            'object_id': str(case.pk), 'changes': {'propose_assignee': assignee}}


def confirm_body(case, expected=None):
    return {'idempotency_key': str(uuid.uuid4()),
            'expected_version': case.version if expected is None else expected,
            'object_id': str(case.pk), 'changes': {'confirm_assignee': True}}


def proposed(case, at=None, assignee=ASSIGNEE):
    """A case holding a proposal (made through the service), `proposed_at` moved to `at`."""
    service.propose_assignee(case, case.version, assignee, STAFF, role='clinical_manager')
    if at is not None:
        WorkOrder.objects.filter(pk=case.pk).update(proposed_at=at)
    case.refresh_from_db()
    return case


def assigned_messages():
    return Message.objects.filter(kind='case_assigned', channel='email')


def stage_events():
    return OutboxEvent.objects.filter(type='work_order.stage_changed').count()


# --- Propose ------------------------------------------------------------------------------

def test_propose_stores_the_proposal_and_changes_no_stage(client, case, doctor, patient):
    response = post(client, propose_body(case))
    assert response.status_code == 200
    answer = response.json()
    assert answer['version'] == 2
    data = answer['data']
    assert data['stage'] == 'pending_assignment' and data['assignee'] is None
    assert data['proposed_assignee'] == ASSIGNEE
    case.refresh_from_db()
    assert str(case.proposed_assignee_uuid) == ASSIGNEE and case.proposed_by_uuid == uuid.UUID(ME)
    assert case.proposed_by_role == 'clinical_manager'
    assert data['firm_after'] == (case.proposed_at + timedelta(hours=24)).strftime(
        '%Y-%m-%dT%H:%M:%SZ')
    assert not StageChange.objects.exists() and not stage_events()
    assert not Message.objects.exists()
    # The doctor still sees "Pending assignment".
    page = doctor_page(doctor, patient)
    assert 'Pending assignment' in page
    assert read(client, case).json()['data']['proposed_assignee'] == ASSIGNEE


def doctor_page(doctor, patient, path=None):
    web = Client()
    web.force_login(doctor)
    return web.get(path or f'/en/patients/{patient.code}/').content.decode()


@pytest.mark.parametrize('stage', ['assigned', 'in_development', 'cancelled'])
def test_propose_late_is_refused_with_409(client, case, stage):
    WorkOrder.objects.filter(pk=case.pk).update(stage=stage)
    case.refresh_from_db()
    response = post(client, propose_body(case))
    assert response.status_code == 409
    case.refresh_from_db()
    assert case.proposed_assignee_uuid is None and case.version == 1


def test_the_second_proposal_is_refused_with_409(client, case):
    proposed(case)
    response = post(client, propose_body(case, assignee=OTHER))
    assert response.status_code == 409
    case.refresh_from_db()
    assert str(case.proposed_assignee_uuid) == ASSIGNEE and case.version == 2


# --- Confirm ------------------------------------------------------------------------------

def test_confirm_assigns_as_the_staff_actor_and_sends_one_email(client, case, capture):
    proposed(case)
    response = capture(lambda: post(client, confirm_body(case)))
    assert response.status_code == 200
    data = response.json()['data']
    assert (data['stage'], data['assignee'], data['move']) == ('assigned', ASSIGNEE, 'assign')
    assert data['proposed_assignee'] is None and data['firm_after'] is None
    case.refresh_from_db()
    assert (case.stage, str(case.assignee_uuid), case.version) == ('assigned', ASSIGNEE, 3)
    assert case.proposed_at is None and case.proposed_by_uuid is None
    assert (case.actor_type, case.actor_uuid) == ('admin', uuid.UUID(ME))
    assert (case.assignment_method, case.assigned_at is not None) == ('confirmed', True)
    (change,) = StageChange.objects.all()
    assert (change.move, change.from_stage, change.to_stage, change.actor_type) == (
        'assign', 'pending_assignment', 'assigned', 'admin')
    assert stage_events() == 1
    (message,) = assigned_messages()
    assert message.work_order_version == 3
    assert send_message.call(str(message.pk)) == 'sent'
    (mail_,) = mail.outbox
    assert 'TPS-1' not in mail_.body and ASSIGNEE not in mail_.body + mail_.subject


def test_confirm_without_a_proposal_is_refused_with_409(client, case):
    response = post(client, confirm_body(case))
    assert response.status_code == 409
    case.refresh_from_db()
    assert case.stage == 'pending_assignment' and case.version == 1
    assert not Message.objects.exists()


# --- The job ------------------------------------------------------------------------------

def test_the_job_before_24_hours_does_nothing(case):
    proposed(case, at=timezone.now() - timedelta(hours=23))
    assert service.confirm_due() == 0
    case.refresh_from_db()
    assert case.stage == 'pending_assignment' and case.proposed_assignee_uuid is not None
    assert not Message.objects.exists()


def test_the_job_after_24_hours_assigns_as_the_system_and_sends_one_email(
        case, patient, doctor, capture):
    proposed(case, at=timezone.now() - timedelta(hours=24, minutes=1))
    assert capture(service.confirm_due) == 1
    case.refresh_from_db()
    assert (case.stage, str(case.assignee_uuid), case.version) == ('assigned', ASSIGNEE, 3)
    assert case.proposed_assignee_uuid is None and case.proposed_at is None
    assert (case.actor_type, case.actor_uuid) == ('system', None)
    assert (case.assignment_method, case.assigned_at is not None) == ('automatic', True)
    (change,) = StageChange.objects.all()
    assert (change.move, change.actor_type, change.to_stage) == ('assign', 'system', 'assigned')
    assert stage_events() == 1
    (message,) = assigned_messages()
    send_message.call(str(message.pk))
    assert len(mail.outbox) == 1 and patient.code in mail.outbox[0].subject
    assert 'Assigned' in doctor_page(doctor, patient)
    # A rerun does nothing more.
    assert capture(service.confirm_due) == 0
    assert StageChange.objects.count() == 1 and assigned_messages().count() == 1


def test_the_job_skips_a_cancelled_case(case):
    proposed(case, at=timezone.now() - timedelta(hours=30))
    WorkOrder.objects.filter(pk=case.pk).update(stage='cancelled')
    stats = {}
    assert service.confirm_due(stats=stats) == 0
    case.refresh_from_db()
    assert case.stage == 'cancelled' and case.assignee_uuid is None
    assert not StageChange.objects.exists() and not Message.objects.exists()
    assert build(case)['proposed_assignee'] is None and build(case)['firm_after'] is None


def test_the_job_skips_the_case_of_a_deleting_patient(case, patient, caplog):
    proposed(case, at=timezone.now() - timedelta(hours=30))
    WorkOrder.objects.filter(pk=case.pk).update(stage='cancelled')
    Patient.objects.filter(pk=patient.pk).update(status=Patient.DELETING)
    assert service.confirm_due() == 0
    case.refresh_from_db()
    assert case.stage == 'cancelled' and case.assignee_uuid is None


def test_one_failing_case_does_not_stop_the_job(case, patient, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    proposed(case, at=timezone.now() - timedelta(hours=30))
    original = service.apply_move

    def boom(*args, **kwargs):
        raise RuntimeError('boom')
    monkeypatch.setattr(service, 'apply_move', boom)
    stats = {}
    assert service.confirm_due(stats=stats) == 0 and stats['failed'] == 1
    monkeypatch.setattr(service, 'apply_move', original)
    case.refresh_from_db()
    assert case.stage == 'pending_assignment'
    assert service.confirm_due() == 1
    assert patient.code not in caplog.text


def test_the_command_and_its_every_15_minutes_job(case):
    proposed(case, at=timezone.now() - timedelta(hours=25))
    out = StringIO()
    call_command('confirm_due_assignments', stdout=out)
    assert out.getvalue().strip() == 'confirm_due_assignments: 1 cases assigned'
    deploy = Path(__file__).resolve().parents[2] / 'deploy'
    job = jobs.load_jobs(deploy / 'jobs.conf')['confirmassignments']
    assert (job.command, job.args, job.schedule, job.sites) == (
        'confirm_due_assignments', (), '*-*-* *:05/15:00 UTC', ())
    assert job.crontab == '5-59/15 * * * *'


# --- Change (manual assign) -----------------------------------------------------------------

def test_a_manual_assign_clears_the_proposal_and_sends_one_email(client, case, capture):
    proposed(case)
    response = capture(lambda: post(client, move_body(case, 'assign', OTHER)))
    assert response.status_code == 200
    case.refresh_from_db()
    assert (case.stage, str(case.assignee_uuid)) == ('assigned', OTHER)
    assert case.proposed_assignee_uuid is None and case.proposed_at is None
    assert assigned_messages().count() == 1
    assert service.confirm_due(now=timezone.now() + timedelta(days=2)) == 0


# --- Role, replay, stale --------------------------------------------------------------------

@pytest.mark.parametrize('make', [propose_body, confirm_body])
def test_a_clinical_user_cannot_propose_or_confirm(client, case, make):
    proposed(case)
    request = make(case)
    request['expected_version'] = case.version
    response = post(client, request, role='clinical_user')
    assert response.status_code == 403
    assert {(r.outcome, r.reason) for r in rows()} == {('refused', 'field')}
    case.refresh_from_db()
    assert case.stage == 'pending_assignment' and case.version == 2


def test_the_same_key_replays_the_stored_answer_and_a_stale_version_is_refused(client, case):
    request = propose_body(case)
    first = post(client, request)
    again = post(client, request)
    assert again.status_code == 200 and again.json() == first.json()
    case.refresh_from_db()
    assert case.version == 2
    stale = post(client, propose_body(case, assignee=OTHER, expected=1))
    assert stale.status_code == 409
    assert stale.json()['error']['code'] == 'stale_version'
    assert stale.json()['current_version'] == 2


def test_two_changes_in_one_write_are_an_invalid_body(client, case):
    request = propose_body(case)
    request['changes']['confirm_assignee'] = True
    assert post(client, request).status_code == 400
    case.refresh_from_db()
    assert case.version == 1


# --- Reassign -------------------------------------------------------------------------------

def test_reassign_changes_the_assignee_only(client, case, capture, doctor, patient):
    WorkOrder.objects.filter(pk=case.pk).update(stage='in_development', assignee_uuid=ASSIGNEE)
    case.refresh_from_db()
    before = stage_events()
    page_before = doctor_page(doctor, patient)
    response = capture(lambda: post(client, move_body(case, 'reassign', OTHER)))
    assert response.status_code == 200
    # The doctor's history shows no row for the reassignment (the stage twice).
    assert doctor_page(doctor, patient).count('In development') == page_before.count(
        'In development')
    data = response.json()['data']
    assert (data['stage'], data['assignee'], data['move']) == (
        'in_development', OTHER, 'reassign')
    case.refresh_from_db()
    assert (case.stage, str(case.assignee_uuid), case.version) == ('in_development', OTHER, 2)
    (change,) = StageChange.objects.all()
    assert (change.move, change.from_stage, change.to_stage, change.version) == (
        'reassign', 'in_development', 'in_development', 2)
    assert stage_events() == before + 1
    assert not Message.objects.exists()


@pytest.mark.parametrize('stage', ['pending_assignment', 'pending_payment', 'cancelled',
                                   'closed', 'approved'])
def test_reassign_before_assigned_or_on_a_final_stage_is_refused_with_409(client, case,
                                                                         stage):
    WorkOrder.objects.filter(pk=case.pk).update(stage=stage)
    case.refresh_from_db()
    response = post(client, move_body(case, 'reassign', OTHER))
    assert response.status_code == 409
    case.refresh_from_db()
    assert case.version == 1 and case.assignee_uuid is None and not StageChange.objects.exists()


def test_a_clinical_user_cannot_reassign_even_their_own_case(client, case):
    WorkOrder.objects.filter(pk=case.pk).update(stage='in_development', assignee_uuid=ME)
    case.refresh_from_db()
    response = post(client, move_body(case, 'reassign', OTHER), role='clinical_user')
    assert response.status_code == 403
    case.refresh_from_db()
    assert str(case.assignee_uuid) == ME and case.version == 1
    # The service layer's own guard, behind the access decision.
    from integration import work_orders
    with pytest.raises(Exception):
        work_orders.update(case.pk, 1, {'move': 'reassign', 'assignee': OTHER},
                           actor=STAFF, role='clinical_user')
    case.refresh_from_db()
    assert case.version == 1


# --- Email fails ----------------------------------------------------------------------------

def test_a_refused_email_falls_back_to_one_sms(client, case, doctor, capture, monkeypatch):
    doctor.phone = '+34699111222'
    doctor.save()
    sent = []
    monkeypatch.setattr(sms.FakeSmsSender, 'send',
                        lambda self, to, body, reference='': sent.append((to, body)))

    def raises(self, fail_silently=False):
        raise OSError('mailbox refused')
    monkeypatch.setattr('django.core.mail.EmailMessage.send', raises)
    proposed(case)
    capture(lambda: post(client, confirm_body(case)))
    (email,) = assigned_messages()
    capture(lambda: send_message.call(str(email.pk)))
    email.refresh_from_db()
    assert email.state == 'failed'
    row = Message.objects.get(channel='sms')
    assert row.kind == 'case_assigned' and row.work_order_version == email.work_order_version
    capture(lambda: send_message.call(str(row.pk)))
    assert len(sent) == 1 and sent[0][0] == '+34699111222'
    assert 'ana@' not in sent[0][1]


# --- No assignee on a doctor page -----------------------------------------------------------

def test_no_doctor_page_shows_the_proposed_or_firm_assignee(client, case, doctor, patient):
    proposed(case)
    pages = [doctor_page(doctor, patient, path) for path in (
        f'/en/patients/{patient.code}/', '/en/patients/', '/en/', f'/es/patients/{patient.code}/')]
    case_after = confirm_and_pages(client, case, doctor, patient)
    for page in pages + case_after:
        assert ASSIGNEE not in page and OTHER not in page
    case.refresh_from_db()
    assert case.stage == 'assigned'


def confirm_and_pages(client, case, doctor, patient):
    case.refresh_from_db()
    assert post(client, confirm_body(case)).status_code == 200
    return [doctor_page(doctor, patient, path) for path in (
        f'/en/patients/{patient.code}/', '/en/patients/', '/en/')]


# --- A proposal never outlives pending_assignment -------------------------------------------

def test_a_case_cancelled_through_the_service_loses_its_proposal(case):
    proposed(case)
    service.move_work_order(case, 'cancelled', case.version, service.SYSTEM_ACTOR)
    case.refresh_from_db()
    assert case.proposed_assignee_uuid is None and case.proposed_at is None
    assert case.proposed_by_uuid is None and case.proposed_by_role == ''
    data = build(case)
    assert data['proposed_assignee'] is None and data['firm_after'] is None


def test_a_live_ice_closed_by_a_new_order_loses_its_proposal(case, patient, catalogue_loaded):
    WorkOrder.objects.filter(pk=case.pk).update(product_id=ICE)
    case.refresh_from_db()
    proposed(case)
    service._close_live_ice(patient)
    case.refresh_from_db()
    assert case.stage == 'closed' and case.proposed_assignee_uuid is None


def test_a_stale_proposal_on_a_later_stage_is_never_read(case):
    proposed(case)
    WorkOrder.objects.filter(pk=case.pk).update(stage='cancelled')
    case.refresh_from_db()
    assert case.proposed_assignee_uuid is not None
    data = build(case)
    assert data['proposed_assignee'] is None and data['firm_after'] is None


# --- A null sibling key is never a second kind ----------------------------------------------

@pytest.mark.parametrize('extra', ['confirm_assignee', 'propose_assignee'])
def test_a_move_with_a_null_sibling_key_is_an_invalid_body(client, case, extra):
    proposed(case)
    request = move_body(case, 'assign', OTHER)
    request['expected_version'] = case.version
    request['changes'][extra] = None
    assert post(client, request).status_code == 400
    case.refresh_from_db()
    assert case.stage == 'pending_assignment' and str(case.proposed_assignee_uuid) == ASSIGNEE
    assert case.assignee_uuid is None and not StageChange.objects.exists()


def test_the_update_adapter_dispatches_on_values_not_keys(case):
    from integration import work_orders
    proposed(case)
    work_orders.update(case.pk, case.version,
                       {'move': 'assign', 'assignee': OTHER, 'confirm_assignee': None},
                       actor=STAFF, role='clinical_manager')
    case.refresh_from_db()
    assert str(case.assignee_uuid) == OTHER

"""Named stage moves (epic-case-lifecycle 10.1): `patients.service.apply_move` (the actor
checks, the version, the assignee), the history row of every stage change (moves and the
existing creation, payment, cancel and ICE-close paths), and the receivers per move."""
import uuid
from datetime import datetime

import pytest

from integration.models import OutboxEvent
from mytp_core import stages
from patients import moves as receivers
from patients import service
from patients.models import StageChange, WorkOrder
from integration.tests.snapshot_rows import RETAINERS
from patients.tests.conftest import BRANDED, CLINICAL_OPS, IN_HOUSE, manual_work_order

pytestmark = pytest.mark.django_db

SYSTEM = service.Actor('system')
STAFF = service.Actor('admin', uuid.UUID('c1c1c1c1-0000-4000-8000-0000000000c1'))
ASSIGNEE = uuid.UUID('a5a5a5a5-0000-4000-8000-0000000000a5')


def work_order(patient, stage='pending_assignment'):
    return WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(), stage=stage,
                                    actor_type='system')


def doctor_actor(user):
    return service.Actor('doctor', user.uid)


def history(wo):
    return list(StageChange.objects.filter(work_order=wo).values_list(
        'move', 'from_stage', 'to_stage', 'version'))


def stage_events():
    return OutboxEvent.objects.filter(type='work_order.stage_changed').count()


def test_assign_sets_the_assignee_and_writes_one_history_row_and_one_event(patient):
    wo = work_order(patient)
    moved = service.apply_move(wo, 'assign', 1, STAFF, assignee=ASSIGNEE)
    assert (moved.stage, moved.version, moved.assignee_uuid) == ('assigned', 2, ASSIGNEE)
    assert (moved.actor_type, moved.actor_uuid) == ('admin', STAFF.uuid)
    assert history(wo) == [('assign', 'pending_assignment', 'assigned', 2)]
    row = StageChange.objects.get()
    assert (row.actor_type, row.actor_uuid) == ('admin', STAFF.uuid)
    assert stage_events() == 1


def test_a_chain_of_staff_moves(patient):
    wo = work_order(patient)
    service.apply_move(wo, 'assign', 1, STAFF, assignee=ASSIGNEE)
    service.apply_move(wo, 'request_appointment', 2, STAFF)
    service.apply_move(wo, 'start_development', 3, STAFF)
    service.apply_move(wo, 'send_for_review', 4, STAFF)
    service.apply_move(wo, 'send_for_approval', 5, STAFF)
    done = service.apply_move(wo, 'request_changes', 6, STAFF)
    assert (done.stage, done.version) == ('in_development', 7)
    assert [h[0] for h in history(wo)] == [
        'assign', 'request_appointment', 'start_development', 'send_for_review',
        'send_for_approval', 'request_changes']
    assert stage_events() == 6


def test_the_doctor_moves_need_the_owner(doctor, other_doctor, patient):
    wo = work_order(patient, stages.PENDING_REGISTERS_UPLOAD)
    with pytest.raises(service.MoveRefused):
        service.apply_move(wo, 'records_complete', 1, doctor_actor(other_doctor))
    with pytest.raises(service.MoveRefused):
        service.apply_move(wo, 'records_complete', 1, STAFF)
    moved = service.apply_move(wo, 'records_complete', 1, doctor_actor(doctor))
    assert moved.stage == 'processing_prescription'
    assert (moved.actor_type, moved.actor_uuid) == ('doctor', doctor.uid)
    WorkOrder.objects.filter(pk=wo.pk).update(stage='pending_approval', version=3)
    assert service.apply_move(wo, 'approve', 3, doctor_actor(doctor)).stage == 'approved'


def test_a_staff_move_by_a_doctor_is_refused(doctor, patient):
    wo = work_order(patient)
    with pytest.raises(service.MoveRefused):
        service.apply_move(wo, 'assign', 1, doctor_actor(doctor), assignee=ASSIGNEE)
    with pytest.raises(service.MoveRefused):
        service.apply_move(wo, 'assign', 1, SYSTEM, assignee=ASSIGNEE)


@pytest.mark.parametrize('move, stage', [
    ('request_records', 'pending_assignment'), ('assign', 'assigned'),
    ('approve', 'in_development'), ('nonsense', 'assigned'), ('cancel', 'assigned')])
def test_a_move_not_allowed_from_the_stage_changes_nothing(patient, move, stage):
    wo = work_order(patient, stage)
    with pytest.raises(service.MoveRefused):
        service.apply_move(wo, move, 1, STAFF, assignee=ASSIGNEE if move == 'assign' else None)
    wo.refresh_from_db()
    assert (wo.stage, wo.version, wo.assignee_uuid) == (stage, 1, None)
    assert not StageChange.objects.exists() and not stage_events()


def test_assign_needs_an_assignee_and_the_others_refuse_one(patient):
    wo = work_order(patient)
    with pytest.raises(service.MoveRefused):
        service.apply_move(wo, 'assign', 1, STAFF)
    wo.refresh_from_db()
    assert wo.stage == 'pending_assignment' and wo.assignee_uuid is None
    WorkOrder.objects.filter(pk=wo.pk).update(stage='in_development')
    with pytest.raises(service.MoveRefused):
        service.apply_move(wo, 'send_for_review', 1, STAFF, assignee=ASSIGNEE)
    wo.refresh_from_db()
    assert wo.stage == 'in_development' and wo.assignee_uuid is None


def test_a_non_uuid_assignee_is_refused_and_changes_nothing(patient):
    wo = work_order(patient)
    with pytest.raises(service.MoveRefused):
        service.apply_move(wo, 'assign', 1, STAFF, assignee='not-a-uuid')
    wo.refresh_from_db()
    assert wo.stage == 'pending_assignment' and not StageChange.objects.exists()


def test_the_history_rows_are_append_only(patient):
    from payments.models import AppendOnly
    wo = work_order(patient)
    service.apply_move(wo, 'assign', 1, STAFF, assignee=ASSIGNEE)
    row = StageChange.objects.get()
    row.move = 'x'
    with pytest.raises(AppendOnly):
        row.save()
    with pytest.raises(AppendOnly):
        row.delete()
    with pytest.raises(AppendOnly):
        StageChange.objects.update(move='x')
    with pytest.raises(AppendOnly):
        StageChange.objects.all().delete()


def test_a_stale_version_changes_nothing(patient):
    wo = work_order(patient)
    with pytest.raises(service.StaleVersion) as caught:
        service.apply_move(wo, 'assign', 5, STAFF, assignee=ASSIGNEE)
    assert caught.value.current == 1
    assert not StageChange.objects.exists() and not stage_events()


def test_receivers_fire_per_move_inside_the_move_and_a_failure_rolls_it_back(patient):
    seen = []
    receivers.register('assign', 'seen', lambda wo: seen.append((wo.stage, wo.version)))
    receivers.register('request_records', 'boom', lambda wo: 1 / 0)
    try:
        wo = work_order(patient)
        service.apply_move(wo, 'assign', 1, STAFF, assignee=ASSIGNEE)
        assert seen == [('assigned', 2)]
        with pytest.raises(ZeroDivisionError):
            service.apply_move(wo, 'request_records', 2, STAFF)
        wo.refresh_from_db()
        assert wo.stage == 'assigned' and len(history(wo)) == 1
    finally:
        receivers.unregister('assign', 'seen')
        receivers.unregister('request_records', 'boom')


def test_a_stage_change_that_is_not_a_move_fires_nothing(patient):
    seen = []
    receivers.register('assign', 'seen', seen.append)
    try:
        wo = work_order(patient)
        service.move_work_order(wo, 'cancelled', 1, SYSTEM)
    finally:
        receivers.unregister('assign', 'seen')
    assert seen == []


def test_the_registry_checks_names_and_moves():
    with pytest.raises(ValueError):
        receivers.register('cancel', 'x', print)
    with pytest.raises(ValueError):
        receivers.register('assign', 'Bad Name', print)
    with pytest.raises(ValueError):
        receivers.register('assign', 'x', 'not callable')
    receivers.register('assign', 'once', print)
    try:
        with pytest.raises(ValueError):
            receivers.register('assign', 'once', print)
    finally:
        receivers.unregister('assign', 'once')


# --- History rows of the existing paths --------------------------------------------------

def test_creation_and_other_changes_write_a_row_with_an_empty_move(doctor, patient,
                                                                   catalogue_loaded):
    wo = manual_work_order(doctor, patient)
    assert history(wo) == [('', '', 'pending_payment', 1)]
    row = StageChange.objects.get()
    assert (row.actor_type, row.actor_uuid) == ('admin', CLINICAL_OPS.uuid)
    service.move_work_order(wo, 'cancelled', 1, SYSTEM)
    assert history(wo) == [('', '', 'pending_payment', 1), ('', 'pending_payment',
                                                            'cancelled', 2)]
    assert StageChange.objects.filter(work_order=wo).count() == 2


def test_the_history_goes_with_its_work_order(patient):
    wo = work_order(patient)
    service.apply_move(wo, 'assign', 1, STAFF, assignee=ASSIGNEE)
    WorkOrder.objects.filter(pk=wo.pk).delete()
    assert not StageChange.objects.exists()


# --- Epic-clinical-ops 11.1: assignment method, staff_approve, notes, resync ----------------

def branded(patient, stage='pending_approval', product=None):
    return WorkOrder.objects.create(
        patient=patient, order_line_id=uuid.uuid4(), stage=stage, actor_type='system',
        product_id=product or BRANDED['medium'])


def last_event():
    return OutboxEvent.objects.filter(type='work_order.stage_changed').order_by('-id').first()


def test_assign_and_reassign_record_the_method_and_the_time(patient, catalogue_loaded):
    wo = work_order(patient)
    assert (wo.assignment_method, wo.assigned_at) == ('', None)
    moved = service.apply_move(wo, 'assign', 1, STAFF, assignee=ASSIGNEE)
    assert (moved.assignment_method, moved.assigned_at is not None) == ('direct', True)
    first = moved.assigned_at
    again = service.apply_move(wo, 'reassign', 2, STAFF, assignee=uuid.uuid4())
    assert again.assignment_method == 'reassigned' and again.assigned_at >= first
    assert again.assignee_uuid != ASSIGNEE
    # A move that assigns no one leaves them.
    stay = service.apply_move(wo, 'request_appointment', 3, STAFF)
    assert (stay.assignment_method, stay.assigned_at) == ('reassigned', again.assigned_at)


def test_the_event_carries_the_assignee_the_patient_code_and_the_doctor(patient, doctor):
    wo = work_order(patient)
    service.apply_move(wo, 'assign', 1, STAFF, assignee=ASSIGNEE)
    payload = last_event().payload
    assert payload['assignee'] == str(ASSIGNEE) and payload['patient_code'] == patient.code
    assert payload['client_uid'] == str(doctor.uid)
    assert 'Ana' not in str(payload)


def test_staff_approve_approves_a_tps_branded_case_and_sends_no_message(patient,
                                                                         catalogue_loaded):
    from notifications.models import Message
    wo = branded(patient)
    done = service.apply_move(wo, 'staff_approve', 1, STAFF)
    assert (done.stage, done.version) == ('approved', 2)
    assert history(wo) == [('staff_approve', 'pending_approval', 'approved', 2)]
    assert last_event().payload['stage'] == 'approved'
    assert not Message.objects.exists()


def test_staff_approve_is_refused_for_another_category_and_changes_nothing(patient,
                                                                            catalogue_loaded):
    for product in (IN_HOUSE['medium'], None):
        wo = branded(patient, product=product)
        if product is None:
            WorkOrder.objects.filter(pk=wo.pk).update(product_id=None)
            wo.refresh_from_db()
        before = stage_events()
        with pytest.raises(service.MoveRefused):
            service.apply_move(wo, 'staff_approve', 1, STAFF)
        wo.refresh_from_db()
        assert (wo.stage, wo.version) == ('pending_approval', 1)
        assert stage_events() == before and not history(wo)
        WorkOrder.objects.filter(pk=wo.pk).update(stage='cancelled')


def test_the_doctors_approve_is_unchanged_by_the_category_table(doctor, patient,
                                                                  catalogue_loaded):
    wo = branded(patient, product=IN_HOUSE['medium'])
    done = service.apply_move(wo, 'approve', 1, doctor_actor(doctor))
    assert done.stage == 'approved'


@pytest.mark.parametrize('field', ['comment', 'planning_notes'])
def test_a_note_is_stored_with_its_author_and_time_and_raises_the_version(patient, field):
    wo = work_order(patient)
    events_before = OutboxEvent.objects.count()
    saved = service.update_note(wo, field, '  call the maker  ', 1, STAFF)
    assert getattr(saved, field) == 'call the maker'
    assert getattr(saved, f'{field}_by_uuid') == STAFF.uuid
    assert getattr(saved, f'{field}_at') is not None and saved.version == 2
    other = 'comment' if field == 'planning_notes' else 'planning_notes'
    assert not getattr(saved, other) and getattr(saved, f'{other}_by_uuid') is None
    assert not history(wo) and OutboxEvent.objects.count() == events_before
    with pytest.raises(service.StaleVersion):
        service.update_note(wo, field, 'x', 1, STAFF)
    with pytest.raises(service.PatientInvalid):
        service.update_note(wo, field, 'x' * 4001, 2, STAFF)
    assert service.update_note(wo, field, 'x' * 4000, 2, STAFF).version == 3
    with pytest.raises(service.PatientInvalid):
        service.update_note(wo, 'stage', 'x', 3, STAFF)


def test_a_note_is_stored_encrypted(patient):
    from django.db import connection
    wo = work_order(patient)
    service.update_note(wo, 'planning_notes', 'secret plan', 1, STAFF)
    with connection.cursor() as cursor:
        cursor.execute('select planning_notes from patients_workorder where id = %s',
                       [wo.pk.hex if connection.vendor == 'sqlite' else str(wo.pk)])
        (stored,) = cursor.fetchone()
    assert 'secret plan' not in stored


def test_sync_work_order_bumps_the_version_and_resends_the_current_stage(patient, doctor):
    wo = work_order(patient)
    service.apply_move(wo, 'assign', 1, STAFF, assignee=ASSIGNEE)
    history_before = history(wo)
    assert service.sync_work_order(wo.pk) is True
    wo.refresh_from_db()
    assert wo.version == 3 and history(wo) == history_before
    event = last_event()
    assert event.aggregate_version == 3 and event.payload['stage'] == 'assigned'
    assert event.payload['patient_code'] == patient.code
    assert service.sync_work_order(uuid.uuid4()) is False


def test_sync_dates_the_stage_at_the_last_stage_change_not_at_a_note(patient):
    wo = work_order(patient)
    moved = service.apply_move(wo, 'assign', 1, STAFF, assignee=ASSIGNEE)
    reached = StageChange.objects.get(work_order=wo).at
    service.update_note(wo, 'comment', 'later note', moved.version, STAFF)
    wo.refresh_from_db()
    assert wo.updated_at > reached
    service.sync_work_order(wo.pk)
    stamp = last_event().payload['at']
    assert datetime.fromisoformat(str(stamp).replace('Z', '+00:00')) == reached
    # A work order with no history falls back to its updated_at.
    bare = work_order(patient, stage='cancelled')
    service.sync_work_order(bare.pk)
    assert last_event().aggregate_id == bare.pk


# --- Epic-clinical-ops 11.13: request_retainers ------------------------------------------

def retainers(patient, stage='assigned'):
    return branded(patient, stage=stage, product=RETAINERS)


def test_request_retainers_approves_an_assigned_retainers_case_and_names_the_actor(
        patient, catalogue_loaded):
    from notifications.models import Message
    wo = retainers(patient)
    done = service.apply_move(wo, 'request_retainers', 1, STAFF)
    assert (done.stage, done.version) == ('approved', 2)
    assert (done.actor_type, done.actor_uuid) == ('admin', STAFF.uuid)
    assert history(wo) == [('request_retainers', 'assigned', 'approved', 2)]
    assert StageChange.objects.get(work_order=wo).actor_uuid == STAFF.uuid
    payload = last_event().payload
    assert payload['stage'] == 'approved' and 'Ana' not in str(payload)
    assert not Message.objects.exists()


def test_request_retainers_is_refused_for_another_category_and_changes_nothing(
        patient, catalogue_loaded):
    for product in (IN_HOUSE['medium'], BRANDED['medium'], None):
        wo = branded(patient, stage='assigned', product=product)
        if product is None:
            WorkOrder.objects.filter(pk=wo.pk).update(product_id=None)
            wo.refresh_from_db()
        before = stage_events()
        with pytest.raises(service.MoveRefused):
            service.apply_move(wo, 'request_retainers', 1, STAFF)
        wo.refresh_from_db()
        assert (wo.stage, wo.version) == ('assigned', 1)
        assert stage_events() == before and not history(wo)
        WorkOrder.objects.filter(pk=wo.pk).update(stage='cancelled')


@pytest.mark.parametrize('stage', ['pending_payment', 'pending_assignment',
                                   'pending_registers_upload', 'pending_appointment',
                                   'pending_approval', 'approved'])
def test_request_retainers_is_refused_from_any_other_stage(patient, catalogue_loaded, stage):
    wo = retainers(patient, stage=stage)
    before = stage_events()
    with pytest.raises(service.MoveRefused):
        service.apply_move(wo, 'request_retainers', 1, STAFF)
    wo.refresh_from_db()
    assert (wo.stage, wo.version) == (stage, 1) and stage_events() == before


def test_request_retainers_takes_no_assignee_and_a_doctor_cannot_make_it(
        doctor, patient, catalogue_loaded):
    wo = retainers(patient)
    with pytest.raises(service.MoveRefused):
        service.apply_move(wo, 'request_retainers', 1, STAFF, assignee=ASSIGNEE)
    with pytest.raises(service.MoveRefused):
        service.apply_move(wo, 'request_retainers', 1, doctor_actor(doctor))
    with pytest.raises(service.StaleVersion):
        service.apply_move(wo, 'request_retainers', 9, STAFF)
    wo.refresh_from_db()
    assert (wo.stage, wo.version) == ('assigned', 1)


def test_the_stage_table_opens_assigned_to_approved_only():
    stages.check_transition('assigned', 'approved', 'request_retainers')
    with pytest.raises(stages.InvalidStageTransition):
        stages.check_transition('assigned', 'approved')
    with pytest.raises(stages.InvalidStageTransition):
        stages.check_transition('pending_assignment', 'approved')

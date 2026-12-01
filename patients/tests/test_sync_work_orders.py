"""The command `sync_work_orders` (epic-clinical-ops 11.1): every live work order (or the
ones named) is sent again with the new event fields, one higher version each."""
import uuid
from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from integration.models import OutboxEvent
from patients.models import StageChange, WorkOrder

pytestmark = pytest.mark.django_db


def make(patient, stage):
    return WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(), stage=stage,
                                    actor_type='system')


def run(*args):
    out, err = StringIO(), StringIO()
    call_command('sync_work_orders', *args, stdout=out, stderr=err)
    return out.getvalue(), err.getvalue()


def sent():
    return list(OutboxEvent.objects.filter(type='work_order.stage_changed').order_by('id'))


def test_all_resends_each_live_work_order_with_a_higher_version(patient, doctor):
    live = make(patient, 'assigned')
    out, _ = run('--all')
    assert '1 work_order.stage_changed sent' in out
    live.refresh_from_db()
    assert live.version == 2
    [event] = sent()
    assert event.aggregate_id == live.pk and event.aggregate_version == 2
    assert event.payload['stage'] == 'assigned'
    assert event.payload['patient_code'] == patient.code
    assert event.payload['client_uid'] == str(doctor.uid)
    assert not StageChange.objects.exists()


def test_all_skips_a_work_order_that_is_not_live(patient):
    make(patient, 'cancelled')
    out, _ = run('--all')
    assert '0 work_order.stage_changed sent' in out and not sent()


def test_named_ids_are_sent_and_an_unknown_one_is_printed_and_skipped(patient):
    known = make(patient, 'pending_assignment')
    unknown = uuid.uuid4()
    out, err = run(str(known.pk), str(unknown), 'not-a-uuid')
    assert '1 work_order.stage_changed sent' in out
    assert str(unknown) in err and 'not-a-uuid' in err
    assert len(sent()) == 1


def test_all_or_ids_not_both_nor_neither():
    with pytest.raises(CommandError):
        run()
    with pytest.raises(CommandError):
        run('--all', str(uuid.uuid4()))

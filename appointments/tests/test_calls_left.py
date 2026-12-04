"""Calls left and the last-call warning (epic-appointments 12.4): `calls_status` / `can_book`
count the work order's `requested` and `confirmed` appointments (past ones included) against
`WorkOrder.calls`; `record` marks a call recorded with none left as over the allowance, once,
under the work order's lock; the patient file shows the calls left; staff read the flag."""
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.test import Client
from django.utils import timezone

from appointments import service as _service
from appointments.models import Appointment
from integration import appointments as staff_read
from mytp_core import stages
from patients.models import WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403  (the doctor, patient, catalogue)
from patients.tests.conftest import IN_HOUSE

service = _service

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls')]

SPECIALIST = '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c'
NOW = timezone.now().replace(microsecond=0)


def case(patient, calls=2, stage=stages.ASSIGNED):
    return WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(),
                                    product_id=IN_HOUSE['medium'], stage=stage,
                                    actor_type='system', assignee_uuid=SPECIALIST, calls=calls)


def row(wo, days=2, state='confirmed'):
    start = NOW + timedelta(days=days)
    return Appointment.objects.create(
        work_order=wo, specialist_uuid=SPECIALIST, start=start,
        end=start + timedelta(minutes=30), specialist_zone='Europe/Madrid',
        doctor_zone='Europe/Madrid', link='', state=state)


def staff_record(wo, days=3):
    actor = SimpleNamespace(type='admin', uuid=uuid.UUID(SPECIALIST))
    return service.record(wo, actor, 'clinical_manager', NOW + timedelta(days=days), 30)


def page(user, patient):
    client = Client()
    client.force_login(user)
    response = client.get(f'/en/patients/{patient.code}/')
    assert response.status_code == 200
    return response.content.decode()


def test_two_calls_none_used(patient):
    status = service.calls_status(case(patient))
    assert (status.calls, status.used, status.left) == (2, 0, 2)
    assert status.can_book and not status.last_call


def test_one_recorded_is_the_last_call(patient):
    wo = case(patient)
    row(wo)
    status = service.calls_status(wo)
    assert (status.used, status.left, status.can_book, status.last_call) == (1, 1, True, True)


def test_two_recorded_one_past_leaves_none(patient):
    wo = case(patient)
    row(wo, days=-5)
    row(wo, days=4)
    status = service.calls_status(wo)
    assert (status.used, status.left, status.can_book, status.last_call) == (2, 0, False, False)
    assert service.can_book(wo) is False


def test_requested_counts_cancelled_and_declined_do_not(patient):
    wo = case(patient, calls=3)
    row(wo, state='requested')
    row(wo, state='confirmed')
    row(wo, state='cancelled')
    row(wo, state='declined')
    assert service.calls_status(wo).left == 1


def test_left_is_never_negative(patient):
    wo = case(patient, calls=1)
    row(wo)
    row(wo, days=3)
    assert service.calls_status(wo).left == 0


def test_no_allowance_has_no_limit(patient):
    wo = case(patient, calls=None)
    row(wo)
    assert service.calls_status(wo) is None
    assert service.can_book(wo) is True


def test_a_cancelled_call_frees_one(patient):
    wo = case(patient)
    row(wo)
    row(wo, days=3, state='cancelled')
    assert service.calls_status(wo).left == 1


def test_a_third_call_recorded_by_staff_is_over_the_allowance(patient):
    wo = case(patient)
    first, second, third = staff_record(wo, 2), staff_record(wo, 3), staff_record(wo, 4)
    assert [first.over_allowance, second.over_allowance, third.over_allowance] == [
        False, False, True]
    assert service.calls_status(wo).left == 0


def test_the_flag_stays_when_an_earlier_call_is_cancelled(patient):
    wo = case(patient, calls=1)
    first, second = staff_record(wo, 2), staff_record(wo, 3)
    assert service.calls_status(wo).left == 0
    actor = SimpleNamespace(type='admin', uuid=uuid.UUID(SPECIALIST))
    service.cancel(wo, actor, 'clinical_manager', first.pk, first.version)
    first.refresh_from_db()
    second.refresh_from_db()
    assert first.state == 'cancelled' and first.over_allowance is False
    assert second.over_allowance is True
    assert service.calls_status(wo).left == 0 and service.calls_status(wo).used == 1


def test_a_work_order_without_allowance_is_never_over(patient):
    wo = case(patient, calls=None)
    assert staff_record(wo).over_allowance is False


def test_staff_read_carries_the_flag(patient):
    wo = case(patient, calls=0)
    appointment = staff_record(wo)
    assert staff_read._item(appointment)['over_allowance'] is True


def test_the_event_payload_has_no_flag(patient):
    wo = case(patient, calls=0)
    assert 'over_allowance' not in service.event_payload(staff_record(wo))


def test_block_shows_calls_left_with_no_rows(doctor, patient):
    case(patient)
    html = page(doctor, patient)
    assert 'data-appointments-calls-left' in html and '2 calls left' in html


def test_block_says_one_call_left_then_no_calls_left(doctor, patient):
    wo = case(patient)
    staff_record(wo)
    assert '1 call left' in page(doctor, patient)
    staff_record(wo, 4)
    html = page(doctor, patient)
    assert 'No calls left' in html and 'data-appointments-calls-left' in html


def test_no_block_without_rows_or_allowance(doctor, patient):
    case(patient, calls=None)
    assert 'data-appointments' not in page(doctor, patient)


def test_rows_without_allowance_show_no_calls_line(doctor, patient):
    wo = case(patient, calls=None)
    row(wo)
    html = page(doctor, patient)
    assert 'data-appointments' in html and 'data-appointments-calls-left' not in html


def test_no_block_outside_the_window_even_with_an_allowance(doctor, patient):
    case(patient, stage=stages.PENDING_ASSIGNMENT)
    assert 'data-appointments' not in page(doctor, patient)


def test_the_spanish_strings(doctor, patient):
    wo = case(patient)
    staff_record(wo)
    client = Client()
    client.force_login(doctor)
    html = client.get(f'/es/patients/{patient.code}/').content.decode()
    assert 'Le queda 1 llamada' in html

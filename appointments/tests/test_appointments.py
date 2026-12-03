"""The doctor's side of the appointments (epic-appointments 12.1): the patient file's slot lists
a case's upcoming calls (soonest first, with the link) then the past ones (latest first, no
link), in the doctor's own zone, only from Assigned through Approved, and never names the
specialist. The staff side is tested with the remote resource
(integration/tests/test_remote_appointments.py)."""
import uuid
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from accounts.models import Profile
from accounts.profile import doctor_zone
from appointments import service
from appointments.models import Appointment
from mytp_core import stages
from patients.models import WorkOrder
from patients.tests.conftest import IN_HOUSE

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls')]

SPECIALIST = '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c'
LINK = 'https://meet.example.com/room/abc'


def browser(user):
    client = Client()
    client.force_login(user)
    return client


def page(user, patient, language='en'):
    response = browser(user).get(f'/{language}/patients/{patient.code}/')
    assert response.status_code == 200
    return response.content.decode()


def case(patient, stage=stages.ASSIGNED):
    return WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(),
                                    product_id=IN_HOUSE['medium'], stage=stage,
                                    actor_type='system', assignee_uuid=SPECIALIST)


def appointment(wo, start, minutes=30, link=LINK, state='confirmed'):
    return Appointment.objects.create(
        work_order=wo, specialist_uuid=SPECIALIST, start=start,
        end=start + timedelta(minutes=minutes), specialist_zone='Europe/Madrid',
        doctor_zone='Europe/Madrid', link=link, state=state)


@pytest.mark.parametrize('stage', sorted(service.WINDOW))
def test_the_block_is_shown_in_every_stage_of_the_window(doctor, patient, stage):
    wo = case(patient, stage)
    appointment(wo, timezone.now() + timedelta(days=2))
    html = page(doctor, patient)
    assert 'data-appointments' in html and LINK in html


@pytest.mark.parametrize('stage', [stages.PENDING_PAYMENT, stages.PENDING_ASSIGNMENT,
                                   stages.CLOSED, stages.CANCELLED])
def test_no_block_outside_the_window(doctor, patient, stage):
    wo = case(patient, stage)
    appointment(wo, timezone.now() + timedelta(days=2))
    html = page(doctor, patient)
    assert 'data-appointments' not in html and LINK not in html


def test_the_window_is_assigned_through_approved():
    assert service.WINDOW == stages.REASSIGN_STAGES | {stages.APPROVED}
    assert stages.ASSIGNED in service.WINDOW and stages.CLOSED not in service.WINDOW


def test_no_block_without_appointments(doctor, patient):
    case(patient)
    assert 'data-appointments' not in page(doctor, patient)


def test_upcoming_soonest_first_with_the_link_then_past_latest_first_without(doctor, patient):
    wo = case(patient)
    now = timezone.now()
    later = appointment(wo, now + timedelta(days=5, hours=1), 45, link=LINK + '/later')
    soon = appointment(wo, now + timedelta(days=1), 30, link=LINK + '/soon')
    old = appointment(wo, now - timedelta(days=10), 20, link=LINK + '/old')
    older = appointment(wo, now - timedelta(days=20), 15, link=LINK + '/older')
    html = page(doctor, patient)
    assert html.index('/soon') < html.index('/later')
    upcoming = html[html.index('data-appointments-upcoming'):html.index('data-appointments-past')]
    past = html[html.index('data-appointments-past'):]
    assert '30 minutes' in upcoming and '45 minutes' in upcoming
    assert '20 minutes' in past and '15 minutes' in past
    assert past.index('20 minutes') < past.index('15 minutes')
    assert '/old' not in html and '/older' not in html
    assert 'data-appointment-link' not in past
    assert len(Appointment.objects.all()) == 4 and soon and later and old and older


def test_a_call_in_progress_is_still_upcoming_with_its_link(doctor, patient):
    wo = case(patient)
    appointment(wo, timezone.now() - timedelta(minutes=10), 30)
    html = page(doctor, patient)
    assert 'data-appointments-upcoming' in html and LINK in html
    assert 'data-appointments-past' not in html


def test_a_call_recorded_in_the_past_is_listed_as_past_without_the_link(doctor, patient):
    wo = case(patient)
    appointment(wo, timezone.now() - timedelta(days=1))
    html = page(doctor, patient)
    assert 'data-appointments-past' in html and 'data-appointments-upcoming' not in html
    assert LINK not in html


def test_times_are_in_the_doctors_zone_and_a_blank_zone_is_the_sites(doctor, patient, settings):
    wo = case(patient)
    appointment(wo, timezone.now().replace(hour=10, minute=0, second=0, microsecond=0)
                + timedelta(days=3))
    html = page(doctor, patient)
    assert f'({settings.TIME_ZONE})' in html
    Profile.objects.update_or_create(user=doctor, defaults={'time_zone': 'Asia/Dubai'})
    html = page(doctor, patient)
    assert '(Asia/Dubai)' in html and f'({settings.TIME_ZONE})' not in html
    start = Appointment.objects.get().start.astimezone(doctor_zone(doctor)[1])
    assert f'{start:%H:%M}' in html


def test_the_zone_helper_falls_back_to_the_site_zone(doctor, settings):
    assert doctor_zone(doctor)[0] == settings.TIME_ZONE
    Profile.objects.update_or_create(user=doctor, defaults={'time_zone': 'Not/AZone'})
    assert doctor_zone(doctor)[0] == settings.TIME_ZONE
    Profile.objects.filter(user=doctor).update(time_zone='America/Mexico_City')
    assert doctor_zone(doctor)[0] == 'America/Mexico_City'


def test_the_specialist_is_never_named_or_identified(doctor, patient):
    wo = case(patient)
    appointment(wo, timezone.now() + timedelta(days=2))
    html = page(doctor, patient)
    assert SPECIALIST not in html


def test_the_link_is_shown_only_when_it_is_https(doctor, patient):
    wo = case(patient)
    appointment(wo, timezone.now() + timedelta(days=2), link='javascript:alert(1)')
    html = page(doctor, patient)
    assert 'javascript:' not in html and 'data-appointment-link' not in html


def test_another_doctor_sees_nothing(patient, other_doctor):
    wo = case(patient)
    appointment(wo, timezone.now() + timedelta(days=2))
    assert browser(other_doctor).get(f'/en/patients/{patient.code}/').status_code == 404


def test_the_spanish_page_is_translated(doctor, patient):
    wo = case(patient)
    appointment(wo, timezone.now() + timedelta(days=2))
    html = page(doctor, patient, 'es')
    assert 'Próximas llamadas' in html and 'Unirse a la llamada' in html
    assert 'Upcoming calls' not in html


def test_the_link_is_stored_encrypted(patient):
    wo = case(patient)
    row = appointment(wo, timezone.now() + timedelta(days=2))
    from django.db import connection
    with connection.cursor() as cursor:
        cursor.execute('select link from appointments_appointment where id = %s',
                       [row.pk.hex if connection.vendor == 'sqlite' else str(row.pk)])
        raw = cursor.fetchone()[0]
    assert LINK not in raw
    row.refresh_from_db()
    assert row.link == LINK


def test_an_upper_case_https_scheme_link_is_shown_to_the_doctor(doctor, patient):
    wo = case(patient)
    appointment(wo, timezone.now() + timedelta(days=2), link='HTTPS://meet.example.com/x')
    html = page(doctor, patient)
    assert 'data-appointment-link' in html and 'HTTPS://meet.example.com/x' in html

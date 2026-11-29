"""Case approval by the doctor (epic-case-lifecycle 10.8): one test per row of the plan's
I/O matrix, plus the slot order, the login and the messages without a patient name."""
import uuid

import pytest
from django.test import Client

from accounts import makers, shipping
from approvals import service
from cart.tests.test_virtuaortho import ADDRESS
from cart.tests.test_wizard import CREDENTIALS, go, url
from integration.models import OutboxEvent
from mytp_core import stages
from notifications.models import Message
from patients import service as patients_service
from patients import slots
from patients.models import Patient, StageChange, WorkOrder
from patients.tests.conftest import BRANDED, IN_HOUSE, SPARK_ONE, VO_ONE, VO_TWIN

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls')]


def browser(user):
    client = Client()
    client.force_login(user)
    return client


def page_url(patient):
    return f'/en/patients/{patient.code}/'


def approve_url(patient):
    return f'{page_url(patient)}approve/'


def html(response):
    return response.content.decode()


def case(patient, product_id=VO_ONE['medium'], stage=stages.PENDING_APPROVAL):
    return WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(),
                                    product_id=product_id, stage=stage, actor_type='system')


def approve(client, patient, wo):
    wo.refresh_from_db()
    return client.post(approve_url(patient), {'version': wo.version})


def messages_of(response):
    return [m.message for m in response.wsgi_request._messages]


def events():
    return OutboxEvent.objects.filter(type='work_order.stage_changed').count()


def assert_unchanged(wo, stage, version):
    wo.refresh_from_db()
    assert (wo.stage, wo.version) == (stage, version)
    assert not StageChange.objects.filter(work_order=wo, move='approve').exists()


@pytest.mark.parametrize('product_id', [VO_ONE['medium'], VO_TWIN['short']])
def test_approve_moves_the_case_to_approved(advanced, patient, product_id):
    wo = case(patient, product_id)
    client = browser(advanced)
    page = html(client.get(page_url(patient)))
    assert 'data-approve-case' in page and 'id="approve-case"' in page
    assert 'js/dialog.js' in page and f'value="{wo.version}"' in page
    before, sent = events(), Message.objects.count()
    response = approve(client, patient, wo)
    assert response.status_code == 302 and response['Location'] == page_url(patient)
    assert messages_of(response) == ['Thank you. The case is approved.']
    wo.refresh_from_db()
    assert wo.stage == stages.APPROVED and wo.version == 2
    change = StageChange.objects.get(work_order=wo, move='approve')
    assert (change.from_stage, change.to_stage) == (stages.PENDING_APPROVAL, stages.APPROVED)
    assert (change.actor_type, change.actor_uuid) == ('doctor', advanced.uid)
    assert events() == before + 1 and Message.objects.count() == sent
    assert patients_service.live_work_order(patient) is None
    page = html(client.get(page_url(patient)))
    assert 'data-case-stage="approved"' in page and 'Approved' in page
    assert 'data-approve-case' not in page


def test_an_in_house_tps_can_be_approved(advanced, patient):
    wo = case(patient, IN_HOUSE['medium'])
    client = browser(advanced)
    assert 'data-approve-case' in html(client.get(page_url(patient)))
    approve(client, patient, wo)
    wo.refresh_from_db()
    assert wo.stage == stages.APPROVED


@pytest.mark.parametrize('product_id', [BRANDED['medium'], SPARK_ONE])
def test_a_third_party_tps_or_spark_has_no_approval_path(advanced, patient, product_id):
    wo = case(patient, product_id)
    client = browser(advanced)
    page = html(client.get(page_url(patient)))
    assert 'data-approve-case' not in page and 'data-case-approval' not in page
    before = events()
    response = approve(client, patient, wo)
    assert response.status_code == 302
    assert messages_of(response) == ['This case is not waiting for your approval.']
    assert_unchanged(wo, stages.PENDING_APPROVAL, 1)
    assert events() == before
    # The no-JS page is not offered either.
    response = client.get(approve_url(patient))
    assert response.status_code == 302 and response['Location'] == page_url(patient)


def test_a_case_in_another_stage_cannot_be_approved(advanced, patient):
    wo = case(patient, stage=stages.IN_DEVELOPMENT)
    client = browser(advanced)
    assert 'data-approve-case' not in html(client.get(page_url(patient)))
    response = approve(client, patient, wo)
    assert messages_of(response) == ['This case is not waiting for your approval.']
    assert_unchanged(wo, stages.IN_DEVELOPMENT, 1)
    # No live case at all: the same message.
    WorkOrder.objects.all().delete()
    response = client.post(approve_url(patient), {'version': 1})
    assert messages_of(response)[-1] == 'This case is not waiting for your approval.'


@pytest.fixture
def ready_vo(advanced, entity, patient):
    advanced.address = shipping.create(advanced, ADDRESS)
    makers.save(advanced, 'invisalign', CREDENTIALS)
    return patient


def retainers_offered(client, patient):
    go(client, patient, 'product', product='vo')
    go(client, patient, 'vo_type', variant='digitaltwin')
    return 'value="retainers"' in html(client.get(url(patient, 'options')))


def test_approving_a_virtuaortho_case_unlocks_retainers(advanced, ready_vo):
    wo = case(ready_vo, VO_ONE['short'])
    client = browser(advanced)
    assert not retainers_offered(client, ready_vo)
    assert approve(client, ready_vo, wo).status_code == 302
    assert retainers_offered(client, ready_vo)


def test_approving_an_in_house_tps_does_not_unlock_retainers(advanced, ready_vo):
    """Decision 3 (user, 2026-11-29): FINISHED_CATEGORIES is unchanged."""
    wo = case(ready_vo, IN_HOUSE['short'])
    client = browser(advanced)
    approve(client, ready_vo, wo)
    wo.refresh_from_db()
    assert wo.stage == stages.APPROVED
    assert not patients_service.has_finished_treatment(ready_vo)
    assert not retainers_offered(client, ready_vo)


def test_a_stale_version_moves_nothing(advanced, patient):
    wo = case(patient)
    client = browser(advanced)
    response = client.post(approve_url(patient), {'version': wo.version + 5})
    assert response.status_code == 302
    assert 'changed meanwhile' in messages_of(response)[-1]
    assert_unchanged(wo, stages.PENDING_APPROVAL, 1)
    response = client.post(approve_url(patient), {'version': 'x'})
    assert response.status_code == 302 and 'could not be saved' in messages_of(response)[-1]
    assert_unchanged(wo, stages.PENDING_APPROVAL, 1)


def test_a_refused_move_gives_a_message(advanced, patient, monkeypatch):
    wo = case(patient)

    def refuse(*args, **kwargs):
        raise patients_service.MoveRefused('refused')

    monkeypatch.setattr(patients_service, 'apply_move', refuse)
    response = approve(browser(advanced), patient, wo)
    assert messages_of(response) == ['The case could not be approved. Reload the page and '
                                     'try again.']
    assert_unchanged(wo, stages.PENDING_APPROVAL, 1)


def test_another_doctor_or_an_erased_patient_is_404(advanced, other_doctor, patient):
    wo = case(patient)
    stranger = browser(other_doctor)
    assert stranger.get(approve_url(patient)).status_code == 404
    assert approve(stranger, patient, wo).status_code == 404
    assert_unchanged(wo, stages.PENDING_APPROVAL, 1)
    Patient.objects.filter(pk=patient.pk).update(status=Patient.ERASED)
    owner = browser(advanced)
    assert owner.get(approve_url(patient)).status_code == 404
    assert approve(owner, patient, wo).status_code == 404
    assert_unchanged(wo, stages.PENDING_APPROVAL, 1)
    with pytest.raises(service.NotFound):
        service.approve(advanced, 'EU-NOSUCH00', 1)


def test_without_js_the_confirmation_page_has_the_same_form(advanced, patient):
    wo = case(patient)
    client = browser(advanced)
    page = html(client.get(page_url(patient)))
    assert f'href="{approve_url(patient)}"' in page
    response = client.get(approve_url(patient))
    assert response.status_code == 200
    page = html(response)
    assert 'data-approve-form' in page and f'action="{approve_url(patient)}"' in page
    assert f'name="version" value="{wo.version}"' in page and 'data-dialog-close' not in page
    assert patient.code in page and 'Ana' not in page and 'Pérez' not in page
    approve(client, patient, wo)
    wo.refresh_from_db()
    assert wo.stage == stages.APPROVED


def test_the_approval_needs_a_login(advanced, patient):
    wo = case(patient)
    assert Client().post(approve_url(patient), {'version': 1}).status_code == 302
    assert Client().get(approve_url(patient)).status_code == 302
    assert_unchanged(wo, stages.PENDING_APPROVAL, 1)


def test_the_slot_entry_comes_after_the_records_entry():
    order = list(slots._registry[slots.CASE_ACTIONS])
    assert order.index('case_records') + 1 == order.index('case_approval')


def test_the_messages_carry_no_patient_name(advanced, patient):
    wo = case(patient)
    for text in messages_of(approve(browser(advanced), patient, wo)):
        assert 'Ana' not in text and 'Pérez' not in text


def test_spanish_strings(advanced, patient):
    case(patient)
    page = html(browser(advanced).get(f'/es/patients/{patient.code}/'))
    assert 'Aprobar el caso' in page and '¿Aprobar este caso?' in page

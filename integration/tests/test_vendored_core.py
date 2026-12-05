"""The vendored mytp-core wheel is the release this site expects (epic-catalogue entry 1;
the configuration snapshot, epic-admin-interface entry 4; the client record events,
entry 8; the snapshot's catalogue section, epic-catalogue entry 2; remote reads, entry 5;
the contact message events, entry 9; the snapshot's country map section,
epic-catalogue entry 3; remote writes, entry 6; hub lookups, entry 7; the snapshot's
provider costs section, epic-catalogue entry 4; the products' texts, code and validity and
the in-house TPS discount, epic-catalogue entry 5; add-ons, sizes, per-unit quantities,
calls and cost links, entry 6; subscriptions in full, entry 8; billing companies and
billing rules, entry 9; voucher definitions, entry 10; the catalogue per region, entry
16; the client's personal-data fields, epic-doctor-profile entry 2; the included cases of
a subscription, epic-catalogue story 5.17; remote lists and the pending bank transfers,
epic-ordering 9.18; the named moves, epic-case-lifecycle 10.1; the case records
resource, 10.6)."""

from decimal import Decimal

import mytp_core
from mytp_core.contracts import SNAPSHOT_READER, ConfigSnapshot
from mytp_core.money import Money
from mytp_core.snapshots import sign_snapshot, verify_snapshot


def test_vendored_mytp_core_has_money():
    assert mytp_core.__version__ == '0.62.0'
    assert Money('10.005', 'EUR') == Money(Decimal('10.01'), 'EUR')
    assert Money('10', 'EUR') != Money('10', 'AED')


def test_vendored_mytp_core_has_the_config_snapshot():
    assert SNAPSHOT_READER == 1
    assert ConfigSnapshot.model_fields.keys() >= {'version', 'min_reader', 'generated_at',
                                                  'admin_directory'}
    assert callable(sign_snapshot) and callable(verify_snapshot)


def test_vendored_mytp_core_has_the_client_events_and_no_sample():
    from mytp_core import contracts
    assert contracts.registered_types() == ['appointment.cancelled', 'appointment.changed',
                                            'appointment.confirmed', 'appointment.declined',
                                            'appointment.recorded', 'client.erased',
                                            'client.updated',
                                            'contact_message.deleted',
                                            'contact_message.updated',
                                            'invoice.issued', 'payment.confirmed',
                                            'refund.completed', 'voucher.redeemed', 'voucher.released',
                                            'work_order.created', 'work_order.deleted',
                                            'work_order.stage_changed']
    assert not hasattr(contracts, 'SAMPLE_RECORDED')


def test_vendored_mytp_core_has_the_catalogue_section():
    from mytp_core.contracts import CatalogueSection
    assert ConfigSnapshot.model_fields['catalogue'].is_required() is False
    assert CatalogueSection.model_fields.keys() == {
        'country_groups', 'products', 'subscriptions', 'add_ons', 'manual_subscriptions',
        'billing_companies', 'billing_rules'}


def test_vendored_mytp_core_has_remote_reads():
    from mytp_core import access, interface
    from mytp_core.contracts import errors, remote_record
    assert access.rule_for('sample_record', 'clinical_manager').fields == {
        'uuid', 'patient_name', 'assignee_uuid', 'note'}
    assert callable(interface.remote_actor) and callable(remote_record)
    assert errors.remote_read_error('access_log_unavailable')[1] == 503


def test_vendored_mytp_core_has_the_contact_message_events():
    from mytp_core import contracts
    assert contracts.CONTACT_MESSAGE_READERS == {
        'contact_message.updated': contracts.ContactMessageUpdatedReader,
        'contact_message.deleted': contracts.ContactMessageDeletedReader}
    assert contracts.payload_model_for('contact_message.updated') is (
        contracts.ContactMessageUpdated)


def test_vendored_mytp_core_has_the_country_map_section():
    from mytp_core.contracts import CountryMapEntry, CountryMapSection
    assert ConfigSnapshot.model_fields['country_map'].is_required() is False
    assert CountryMapSection.model_fields.keys() == {'countries'}
    assert CountryMapEntry.model_fields.keys() == {'code', 'state'}


def test_vendored_mytp_core_has_remote_writes():
    from mytp_core import access
    from mytp_core.contracts import RESOURCE_WRITERS, errors, stale_version_body
    assert access.writable('sample_record', 'clinical_manager') == {'note'}
    assert set(RESOURCE_WRITERS) == {'appointment', 'sample_record', 'pending_transfer',
                                     'work_order',
                                     'case_records', 'case_stl', 'case_file', 'patient', 'subscription',
                                     'doctor_patient', 'sale_order',
                                     'patient_work_order', 'client_comment'}
    assert errors.REMOTE_WRITE_STATUS['stale_version'] == 409
    assert errors.REMOTE_WRITE_STATUS['idempotency_key_reused'] == 422
    assert errors.REMOTE_WRITE_STATUS['refused'] == 409
    assert stale_version_body(2)['current_version'] == 2


def test_vendored_mytp_core_has_hub_lookups():
    from mytp_core.contracts import (LOOKUP_READERS, MAX_LOOKUP_BYTES, FreeSlots, HoldAnswer,
                                     InvoiceSeriesHighestAnswer, errors, hub)
    assert LOOKUP_READERS == {'free_slots': FreeSlots, 'hold': HoldAnswer,
                              'invoice_series_highest': InvoiceSeriesHighestAnswer}
    assert hub.FREE_SLOTS_PATH == '/api/v1/hub/free-slots'
    assert hub.PLACE_HOLD_PATH == '/api/v1/hub/place-hold'
    assert hub.RELEASE_HOLD_PATH == '/api/v1/hub/release-hold'
    assert not hasattr(hub, 'SampleAvailability')
    assert MAX_LOOKUP_BYTES == 64 * 1024
    assert errors.HUB_LOOKUP_STATUS == {'invalid_request': 400, 'region_mismatch': 403,
                                        'not_found': 404, 'no_specialist': 409,
                                        'slot_taken': 409}


def test_vendored_mytp_core_has_the_provider_costs_section():
    from datetime import date

    from mytp_core.contracts import ProviderCost, ProviderCostProduct, ProviderCostsSection
    assert ConfigSnapshot.model_fields['provider_costs'].is_required() is False
    assert ProviderCostsSection.model_fields.keys() == {'products'}
    assert ProviderCostProduct.model_fields.keys() == {'id', 'code', 'currency', 'active',
                                                       'costs'}
    assert ProviderCost.model_fields.keys() == {'valid_from', 'valid_to', 'face',
                                                'discounted'}
    product = ProviderCostProduct.model_validate({
        'id': '6f1c2a4e-8b3d-4c5e-9f7a-1b2c3d4e5f60', 'code': 'DM', 'currency': 'EUR',
        'active': True, 'costs': [{'valid_from': '2026-07-01', 'valid_to': None,
                                   'face': '100.00', 'discounted': '90.00'}]})
    assert product.cost_at(date(2026, 7, 1)) == Decimal('90.00')


def test_vendored_mytp_core_has_the_products_core_fields():
    from mytp_core.contracts import CatalogueProduct, CatalogueSubscription, ProductText
    assert CatalogueProduct.model_fields.keys() >= {
        'id', 'name', 'category', 'net_price', 'active', 'texts', 'code', 'valid_from',
        'valid_to'}
    assert ProductText.model_fields.keys() == {'name', 'description'}
    field = CatalogueSubscription.model_fields['tps_in_house_discount_percent']
    assert field.is_required() is False
    assert callable(CatalogueProduct.name_in) and callable(CatalogueProduct.offered_on)


def test_vendored_mytp_core_has_add_ons_quantities_calls_and_costs():
    from mytp_core.contracts import (CatalogueAddOn, CatalogueProduct, CatalogueSection,
                                     CostLink, PerUnit, ProductCalls, line_price, sum_costs)
    from mytp_core.money import Money
    assert CatalogueSection.model_fields['add_ons'].is_required() is False
    assert CatalogueProduct.model_fields.keys() == {
        'id', 'name', 'category', 'net_price', 'active', 'texts', 'code', 'valid_from',
        'valid_to', 'size', 'per_unit', 'calls', 'cost_links', 'region'}
    assert CatalogueAddOn.model_fields.keys() == {
        'id', 'code', 'texts', 'amount', 'percent', 'categories', 'sizes', 'active'}
    assert PerUnit.model_fields.keys() == {'min_quantity', 'max_quantity'}
    assert ProductCalls.model_fields.keys() == {'count', 'minutes'}
    assert CostLink.model_fields.keys() == {'provider_product', 'quantity', 'monthly'}
    assert line_price(Money('100.00', 'EUR'), percents=[Decimal('-25.00')],
                      discount_percent=Decimal('10.00')) == Money('67.50', 'EUR')
    cost = sum_costs([('A', 1, False, Money('10.00', 'EUR')), ('B', 2, False, None)], 'EUR')
    assert cost.total == Money('10.00', 'EUR') and not cost.complete
    assert cost.missing == ('B',)


def test_vendored_mytp_core_has_subscriptions_in_full():
    from mytp_core.contracts import (CallExtras, CatalogueSection, CatalogueSubscription,
                                     SubscriptionPrice, calls_under, subscription_discount,
                                     subscription_offers)
    assert CatalogueSection.model_fields['manual_subscriptions'].is_required() is False
    assert CatalogueSubscription.model_fields.keys() == {
        'id', 'tier', 'country_group', 'tps_discount_percent',
        'tps_in_house_discount_percent', 'active', 'code', 'texts', 'products',
        'discounts', 'price', 'call_extras', 'included_cases', 'sold_until'}
    assert SubscriptionPrice.model_fields.keys() == {'currency', 'monthly', 'upfront'}
    assert CallExtras.model_fields.keys() == {'extra_calls', 'minutes'}
    assert subscription_discount('odb', discounts={'odb': Decimal('12.00')}) == Decimal('12.00')
    assert subscription_offers('a', None) and not subscription_offers('a', [])
    assert calls_under(3, 25, 1, 35) == (4, 35)


def test_vendored_mytp_core_has_the_catalogue_per_region():
    """Epic-catalogue entry 16 (0.25.0): the optional region of a group, a product and a
    company, and an empty rules list read as "rules exist"."""
    from mytp_core.contracts import (CatalogueBillingCompany, CatalogueCountryGroup,
                                     CatalogueSection, snapshot_for_region)
    for model in (CatalogueCountryGroup, CatalogueBillingCompany):
        assert model.model_fields['region'].is_required() is False
    section = CatalogueSection.model_validate({'country_groups': [], 'products': [],
                                               'subscriptions': [], 'billing_rules': []})
    assert not section.billing_offered('a', 'tps_branded')
    assert callable(snapshot_for_region)


def test_vendored_mytp_core_has_the_client_personal_data_fields():
    """Epic-doctor-profile entry 2 (0.26.0): the optional personal-data fields of
    `client.updated`, empty by default."""
    from mytp_core.contracts import ClientUpdated
    for name in ('city', 'time_zone', 'profession', 'landline', 'alternative_email',
                 'language'):
        assert ClientUpdated.model_fields[name].is_required() is False
        assert ClientUpdated.model_fields[name].default == ''


def test_vendored_mytp_core_has_the_included_cases():
    """Story 5.17 (0.27.0): a subscription's optional included cases per category and
    the helper the resolver reads them with."""
    from mytp_core.contracts import (MAX_INCLUDED_CASES, CatalogueSubscription,
                                     included_cases)
    assert CatalogueSubscription.model_fields['included_cases'].is_required() is False
    assert MAX_INCLUDED_CASES == 1000
    assert included_cases({'tps_branded': 12}, 'tps') == 12
    assert included_cases(None, 'tps_branded') == 0


def test_vendored_mytp_core_has_the_pending_transfers():
    """Epic-ordering 9.18 (0.34.0): remote lists and the `pending_transfer` resource."""
    from mytp_core import access
    from mytp_core.contracts import RESOURCE_WRITERS, RemoteList, remote_list
    assert access.writable('pending_transfer', 'financial_manager') == {'state'}
    assert access.writable('pending_transfer', 'commercial_manager') == frozenset()
    assert 'pending_transfer' in RESOURCE_WRITERS
    assert RemoteList.model_fields['truncated'].default is False
    assert callable(remote_list)


def test_vendored_mytp_core_has_the_work_order_events():
    """Epic-ordering 9.8 (0.35.0): the work-order events and the final `closed` stage."""
    from mytp_core import stages
    from mytp_core.contracts import (WORK_ORDER_READERS, WorkOrderCreatedReader,
                                     WorkOrderDeletedReader, WorkOrderStageChangedReader)
    assert stages.CLOSED in stages.FINAL_STAGES and stages.CLOSED not in stages.LIVE_STAGES
    assert WORK_ORDER_READERS == {'work_order.created': WorkOrderCreatedReader,
                                  'work_order.stage_changed': WorkOrderStageChangedReader,
                                  'work_order.deleted': WorkOrderDeletedReader}


def test_vendored_mytp_core_has_the_named_moves():
    """Epic-case-lifecycle 10.1 (0.36.0): the moves and the `work_order` resource."""
    from mytp_core import access, moves
    from mytp_core.contracts import RESOURCE_WRITERS
    assert moves.check_move('assign', 'pending_assignment', moves.STAFF) == 'assigned'
    assert access.rule_for('work_order', 'clinical_user').writable == {
        'move', 'comment', 'planning_notes'}
    assert 'work_order' in RESOURCE_WRITERS


def test_vendored_mytp_core_has_the_case_records_resource():
    """Epic-case-lifecycle 10.6 (0.37.0): the `case_records` resource and its mark."""
    from mytp_core import access
    from mytp_core.contracts import RESOURCE_READERS, RESOURCE_WRITERS, changes_for
    assert access.CASE_RECORDS == 'case_records'
    assert access.rule_for('case_records', 'clinical_user').scope == 'assigned'
    assert access.writable('case_records', 'clinical_manager') == {'uploaded_to_maker'}
    assert access.rule_for('case_records', 'commercial_manager') is None
    assert set(RESOURCE_READERS['case_records'].model_fields) == access.RESOURCES[
        'case_records'].fields
    assert changes_for('case_records', {'uploaded_to_maker': True}) == {
        'uploaded_to_maker': True}
    assert 'case_records' in RESOURCE_WRITERS


def test_vendored_mytp_core_has_the_case_stl_resource():
    """Epic-case-lifecycle 10.9 (0.38.0): the `case_stl` resource and its changes (0.61.0 adds
    `set_link` and the `download_link` read field)."""
    from mytp_core import access
    from mytp_core.contracts import RESOURCE_READERS, RESOURCE_WRITERS, changes_for
    assert access.CASE_STL == 'case_stl'
    assert access.rule_for('case_stl', 'clinical_user').scope == 'assigned'
    assert access.writable('case_stl', 'clinical_manager') == {
        'start_upload', 'complete_upload', 'remove', 'set_link'}
    assert access.rule_for('case_stl', 'commercial_manager') is None
    assert set(RESOURCE_READERS['case_stl'].model_fields) == {'files', 'upload', 'download_link'}
    assert changes_for('case_stl', {'set_link': 'https://x.example/a'}) == {
        'set_link': 'https://x.example/a'}
    start = {'start_upload': {'size': 5, 'content_type': 'model/stl'}}
    assert changes_for('case_stl', start)['start_upload']['size'] == 5
    assert 'case_stl' in RESOURCE_WRITERS


def test_vendored_mytp_core_has_the_patient_resource_and_the_deleted_event():
    """Epic-case-lifecycle 10.7 (0.39.0, widened in 0.46.0 by epic-clinical-ops 11.6): the
    `patient` resource, its changes and the `work_order.deleted` event."""
    from mytp_core import access
    from mytp_core.contracts import (RESOURCE_READERS, RESOURCE_WRITERS, build_payload,
                                     changes_for)
    assert access.PATIENT == 'patient'
    assert access.RESOURCES['patient'].area == 'patients'
    assert set(access.RESOURCES['patient'].rules) == {'sysadmin', 'clinical_manager',
                                                      'clinical_user'}
    assert access.writable('patient', 'clinical_manager') == {'delete', 'admin_comment',
                                                              'active'}
    assert access.writable('patient', 'clinical_user') == {'admin_comment'}
    assert access.rule_for('patient', 'clinical_user').scope == 'assigned'
    assert access.rule_for('patient', 'commercial_manager') is None
    assert {'code', 'status', 'delete', 'due_at', 'first_name', 'surname', 'work_orders',
            'admin_comment'} <= set(RESOURCE_READERS['patient'].model_fields)
    assert changes_for('patient', {'delete': True}) == {'delete': True}
    assert changes_for('patient', {'admin_comment': 'x'}) == {'admin_comment': 'x'}
    assert changes_for('patient', {'active': False}) == {'active': False}
    assert 'patient' in RESOURCE_WRITERS
    event = {'work_order_id': '8c6c5a0e-0c6f-4c7e-9a6e-3b8d3f0f1a11',
             'at': '2026-12-02T10:00:00Z'}
    assert build_payload('work_order.deleted', event) == event


def test_vendored_mytp_core_has_the_assignment_proposal_and_reassign():
    """Epic-case-lifecycle 10.10 (0.40.0): the proposal fields, the two writes and the
    `reassign` move."""
    import uuid

    import pytest
    from pydantic import ValidationError
    from mytp_core import access, moves, stages
    from mytp_core.contracts import WorkOrderChanges, WorkOrderData
    assert {'proposed_assignee', 'firm_after'} <= set(WorkOrderData.model_fields)
    uid = '8c6c5a0e-0c6f-4c7e-9a6e-3b8d3f0f1a11'
    assert WorkOrderChanges.model_validate({'propose_assignee': uid}).propose_assignee == uuid.UUID(uid)
    assert WorkOrderChanges.model_validate({'confirm_assignee': True}).confirm_assignee
    for bad in ({}, {'propose_assignee': uid, 'confirm_assignee': True},
                {'move': 'reassign'}, {'move': 'request_records', 'assignee': uid}):
        with pytest.raises(ValidationError):
            WorkOrderChanges.model_validate(bad)
    assert moves.ASSIGNEE_MOVES == ('assign', 'reassign')
    assert moves.check_move('reassign', 'in_development', moves.STAFF) == 'in_development'
    stages.check_transition('in_development', 'in_development', move='reassign')
    with pytest.raises(stages.InvalidStageTransition):
        stages.check_transition('in_development', 'in_development')
    assert access.writable('work_order', 'clinical_user') == {
        'move', 'comment', 'planning_notes'}
    assert {'propose_assignee', 'confirm_assignee'} <= access.writable(
        'work_order', 'clinical_manager')


def test_vendored_mytp_core_has_the_sale_orders():
    """Epic-sales-finance 13.1 (0.44.0): the `sale_order` resource with its closed list
    filters, and the REGIONS scope on the client's home region."""
    from mytp_core import access, interface
    from mytp_core.contracts import (RESOURCE_READERS, RESOURCE_WRITERS, SaleOrderData,
                                     sale_order_query)
    assert RESOURCE_READERS['sale_order'] is SaleOrderData
    assert 'sale_order' in RESOURCE_WRITERS  # 0.50.0: the full refund
    assert access.rule_for('sale_order', 'commercial_regional_manager').scope == 'regions'
    assert sale_order_query({'state': 'paid'}).params() == {'state': 'paid'}
    manager = interface.RemoteActor('6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c',
                                           'commercial_regional_manager', ('ae',))
    assert access.decide('sale_order', manager, 'eu', home_region='ae').granted
    assert access.decide('sale_order', manager, 'ae').reason == 'region'
    assert access.list_home_regions('sale_order', manager) == {'ae'}


def test_vendored_mytp_core_has_the_sale_order_refund():
    """Epic-sales-finance 13.4 (0.50.0): the closed refund change, the three read fields and
    the refusal codes."""
    from mytp_core import access
    from mytp_core.contracts import RESOURCE_WRITERS, SaleOrderData, errors
    assert set(RESOURCE_WRITERS['sale_order'].model_fields) == {
        'state', 'refund_reason', 'refund_note'}
    assert {'refund_state', 'cancel_block', 'refund_by_hand'} <= set(SaleOrderData.model_fields)
    for role in ('sysadmin', 'financial_manager'):
        assert access.writable('sale_order', role) == {'state', 'refund_reason', 'refund_note'}
    for role in ('commercial_manager', 'commercial_regional_manager', 'clinical_manager'):
        assert access.writable('sale_order', role) == frozenset()
    assert {code: errors.REMOTE_WRITE_STATUS[code] for code in (
        'case_approved', 'subscription_order', 'refund_open', 'refund_refused',
        'note_required', 'numbering_on_hold')} == {
        'case_approved': 409, 'subscription_order': 409, 'refund_open': 409,
        'refund_refused': 409, 'note_required': 400, 'numbering_on_hold': 503}


def test_vendored_mytp_core_has_the_sale_order_reopen():
    """Epic-sales-finance 13.2 (0.52.0): the reopen change, `reopen_block` and the codes."""
    import pytest
    from pydantic import ValidationError
    from mytp_core import access
    from mytp_core.contracts import (RESOURCE_WRITERS, SALE_ORDER_REOPEN_BLOCKS,
                                     SaleOrderData, changes_for, errors)
    assert 'reopen_block' in SaleOrderData.model_fields
    assert changes_for('sale_order', {'state': 'paid'}) == {'state': 'paid'}
    with pytest.raises(ValidationError):
        changes_for('sale_order', {'state': 'paid', 'refund_reason': 'error'})
    assert set(RESOURCE_WRITERS['sale_order'].model_fields) == {
        'state', 'refund_reason', 'refund_note'}
    assert access.decide_write('sale_order', _actor('financial_manager'), 'eu', ['state'],
                               home_region='eu').granted
    assert not access.decide_write('sale_order', _actor('commercial_manager'), 'eu',
                                   ['state'], home_region='eu').granted
    assert SALE_ORDER_REOPEN_BLOCKS == ('not_reopenable', 'voucher_taken', 'included_taken',
                                        'ice_taken', 'patient_busy', 'patient_gone')
    assert all(errors.REMOTE_WRITE_STATUS[code] == 409 for code in SALE_ORDER_REOPEN_BLOCKS)


def _actor(role):
    from mytp_core import interface
    return interface.RemoteActor('6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c', role, ('eu',))


def test_vendored_mytp_core_has_the_case_file_resource():
    """Epic-clinical-ops 11.14 (0.51.0): the `case_file` resource, its three changes and the
    allowed types."""
    from mytp_core import access
    from mytp_core.contracts import CASE_FILE_TYPES, RESOURCE_READERS, RESOURCE_WRITERS, changes_for
    assert access.CASE_FILE == 'case_file'
    assert access.rule_for('case_file', 'clinical_user').scope == 'assigned'
    assert access.writable('case_file', 'clinical_manager') == {
        'start_upload', 'complete_upload', 'remove'}
    assert access.rule_for('case_file', 'commercial_manager') is None
    assert set(RESOURCE_READERS['case_file'].model_fields) == {'files', 'upload'}
    assert set(CASE_FILE_TYPES) == {'pdf', 'ppt', 'pptx', 'key', 'doc', 'docx', 'zip', 'mp4',
                                    'mov'}
    start = {'start_upload': {'size': 5, 'content_type': 'application/pdf',
                              'kind': 'case_study', 'name': 'a.pdf'}}
    assert changes_for('case_file', start)['start_upload']['name'] == 'a.pdf'
    assert 'case_file' in RESOURCE_WRITERS


def test_vendored_mytp_core_has_the_appointment_resource():
    """Epic-appointments 12.1/12.2 (0.54.0, 0.55.0): the `appointment` resource, its closed `record`, `change` and `cancel`, the
    https link type, the stage window and the `appointment.recorded` payload."""
    from mytp_core import access, stages
    from mytp_core.contracts import (RESOURCE_READERS, RESOURCE_WRITERS, HttpsUrl, build_payload,
                                     changes_for)
    assert access.APPOINTMENT == 'appointment'
    assert access.rule_for('appointment', 'clinical_user').scope == 'assigned'
    assert access.rule_for('appointment', 'clinical_manager').scope == 'all'
    assert access.writable('appointment', 'sysadmin') == {'record', 'change', 'cancel', 'confirm',
                                                           'decline'}
    assert access.rule_for('appointment', 'commercial_manager') is None
    assert set(RESOURCE_READERS['appointment'].model_fields) == {'appointments', 'appointment_id'}
    assert 'appointment' in RESOURCE_WRITERS and HttpsUrl is not None
    asked = {'record': {'start': '2026-12-07T09:00:00Z', 'minutes': 30,
                        'link': 'https://meet.example.com/x'}}
    assert changes_for('appointment', asked) == asked
    assert stages.APPOINTMENT_STAGES == stages.REASSIGN_STAGES | {stages.APPROVED}
    payload = {'appointment_id': '2c5f39cb-3fb2-4e4c-b4a6-fa20c6b8744c',
               'work_order_id': '1b4e28ba-2fa1-4d3b-a3f5-ef19b5a7633b',
               'specialist': '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c',
               'start': '2026-12-07T09:00:00Z', 'end': '2026-12-07T09:30:00Z',
               'state': 'confirmed', 'origin': 'recorded', 'version': 1}
    assert build_payload('appointment.recorded', payload) == payload
    changed = dict(payload, version=2)
    assert build_payload('appointment.changed', changed) == changed
    cancelled = dict(payload, state='cancelled', version=2)
    assert build_payload('appointment.cancelled', cancelled) == cancelled
    ask = {'cancel': {'appointment_id': payload['appointment_id'], 'expected_version': 1}}
    assert changes_for('appointment', ask) == ask


def test_vendored_mytp_core_has_confirm_and_decline():
    """Epic-appointments 12.7 (0.60.0): the closed `confirm` and `decline` writes and their
    events."""
    from mytp_core.contracts import build_payload, changes_for
    ident = '2c5f39cb-3fb2-4e4c-b4a6-fa20c6b8744c'
    for name, extra in (('confirm', {}), ('decline', {'automatic': True})):
        asked = {name: {'appointment_id': ident, 'expected_version': 1, **extra}}
        assert changes_for('appointment', asked)[name]['appointment_id'] == ident
    payload = {'appointment_id': ident, 'work_order_id': '1b4e28ba-2fa1-4d3b-a3f5-ef19b5a7633b',
               'specialist': '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c',
               'start': '2026-12-07T09:00:00Z', 'end': '2026-12-07T09:30:00Z',
               'state': 'confirmed', 'origin': 'booked', 'version': 2}
    assert build_payload('appointment.confirmed', payload) == payload
    declined = dict(payload, state='declined', version=2)
    assert build_payload('appointment.declined', declined) == declined


def test_vendored_mytp_core_has_the_records_reason_and_the_stl_link():
    """Epic-clinical-ops 11.4 (0.61.0): the staff reason of a records download and the STL link."""
    from mytp_core.contracts import (CASE_RECORDS_REASON_TEXT_MAX, CASE_RECORDS_REASONS,
                                     CASE_STL_LINK_MAX, case_records_reason)
    assert CASE_RECORDS_REASONS == ('upload_to_maker', 'specialist_review', 'other')
    assert CASE_RECORDS_REASON_TEXT_MAX == 40 and CASE_STL_LINK_MAX == 500
    assert case_records_reason('other', 'Asked') == 'other: Asked'
    assert case_records_reason('other', '') is None


def test_vendored_mytp_core_has_the_client_comment_and_the_maker_login_list():
    """Epic-clinical-ops 11.9 (0.62.0): the client comment, the client's maker logins and the
    patient list's client filter."""
    from mytp_core import access
    from mytp_core.contracts import (CLIENT_COMMENT_MAX, RESOURCE_READERS, RESOURCE_WRITERS,
                                     PatientQuery, changes_for, client_maker_login_query)
    uid = '1b4e28ba-2fa1-4d3b-a3f5-ef19b5a7633b'
    assert CLIENT_COMMENT_MAX == 4000
    assert {'client_comment', 'client_maker_login'} <= set(RESOURCE_READERS)
    assert 'client_comment' in RESOURCE_WRITERS
    assert changes_for('client_comment', {'comment': 'Hola'}) == {'comment': 'Hola'}
    assert str(client_maker_login_query({'client_uid': uid}).client_uid) == uid
    assert str(PatientQuery(client_uid=uid).client_uid) == uid
    assert access.writable('client_comment', 'clinical_user') == {'comment'}
    assert access.writable('client_comment', 'financial_manager') == frozenset()
    assert access.rule_for('client_maker_login', 'clinical_user').scope == 'assigned'

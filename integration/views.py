"""The interface endpoints the admin site calls (epic-admin-interface, AD-4): the ping
(entry 1), the configuration snapshot's nudge (entry 4), the client re-sync (entry 8),
the contact message re-sync (entry 9), the remote reads (entry 5) and the remote writes
(entry 6; integration.remote), the pending bank transfers (epic-ordering 9.18:
integration.transfers), the work orders (epic-case-lifecycle 10.1:
integration.work_orders), a case's records file (10.6: integration.case_records) and
a case's STL files (10.9: integration.case_stl) and a patient's list, file and changes (10.7, 11.6:
integration.patients) and a doctor's manual subscription (epic-subscriptions 8.10:
integration.subscriptions) and a patient created in a doctor's account (epic-clinical-ops 11.7:
integration.doctor_patients) and a doctor's comment and maker logins (epic-clinical-ops 11.9:
integration.client_comments, integration.client_maker_logins) and a manual work order created for a patient (epic-clinical-ops
11.8: integration.patient_work_orders)."""
import json
import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from mytp_core.contracts import errors as contract_errors
from mytp_core.contracts import error_body, utc_text
from mytp_core.contracts.events import UUID_RE
from mytp_core.interface import remote_actor
from accounts import makers_remote
from mytp_publicsite.models import ContactMessage
from payments.service import admin_actor
from storage import service as storage_service

from case_files import service as case_files_service
from stl import service as stl_service

from . import (appointments, case_files, case_records, case_stl, client_comments, client_maker_logins, config, doctor_patients, patient_work_orders, patients,
               remote, sale_orders, sample, subscriptions, transfers, work_orders)
from .calls import not_the_admin_site, signed_endpoint

logger = logging.getLogger('integration.config')
clients_logger = logging.getLogger('integration.clients')
contact_messages_logger = logging.getLogger('integration.contact_messages')


@require_GET
@signed_endpoint
def ping(request):
    """GET /api/v1/ping, signed by the admin site: this site's name, region and time (the
    contract's form, ISO 8601 UTC ending in "Z")."""
    return JsonResponse({'site': settings.SITE, 'region': settings.REGION,
                         'time': utc_text(timezone.now())})


@require_POST
@signed_endpoint
def config_nudge(request):
    """POST /api/v1/config/nudge, signed by the admin site: a new configuration snapshot
    is there. Answers 202 at once and enqueues a pull (`integration.config.request_pull`;
    repeated nudges coalesce into the one already queued). The body is ignored: the
    snapshot is always pulled, never pushed. Only the admin site may nudge: another signed
    peer is refused as an unknown key (401)."""
    refused = not_the_admin_site(request)
    if refused is not None:
        return refused
    queued = config.request_pull()
    logger.info('config nudge from %s: %s', request.interface_claims['iss'],
                'pull queued' if queued else 'a pull is already queued')
    return JsonResponse({'status': 'queued' if queued else 'already_queued'}, status=202)


UNKNOWN_CLIENT = 'unknown_client'
UNKNOWN_CONTACT_MESSAGE = 'unknown_contact_message'
INVALID_BODY = 'invalid_body'


def _resync_uid(request):
    """The uid of a re-sync body `{"aggregate_id": "<uuid>"}` (no other key), or None."""
    try:
        data = json.loads(request.body)
    except (ValueError, RecursionError):
        data = None
    uid = data.get('aggregate_id') if isinstance(data, dict) and set(data) == {
        'aggregate_id'} else None
    return uid if isinstance(uid, str) and UUID_RE.fullmatch(uid) else None


@require_POST
@signed_endpoint
def clients_resync(request):
    """POST /api/v1/clients/resync, signed by the admin site (`resync_client`), body
    `{"aggregate_id": "<uid>"}`: emit that account's current state again
    (accounts.client_sync: `client.updated`, or `client.erased` for an erased account) as
    its next version. Answers 202 `{"status": "queued"}` and enqueues the task
    (`integration.tasks.resync_client_task`); 404 `unknown_client` for a uid that is no
    account here or a staff or erased account never sent; 400 `invalid_body` for any
    other body (extra keys included).
    Only the admin site may ask: another signed peer is refused as an unknown key
    (401)."""
    refused = not_the_admin_site(request)
    if refused is not None:
        return refused
    uid = _resync_uid(request)
    if uid is None:
        return JsonResponse(error_body(INVALID_BODY, 'The body is not {"aggregate_id": '
                                                     '"<uuid>"}.'), status=400)
    user = (get_user_model().objects.filter(uid=uid)
            .values('is_staff', 'is_superuser', 'sync_version', 'erased_at').first())
    issuer = request.interface_claims['iss']
    # Never sent and nothing to send (staff, or erased): unknown to the admin site.
    if user is None or (user['sync_version'] == 0 and (
            user['erased_at'] is not None or user['is_staff'] or user['is_superuser'])):
        clients_logger.info('client resync from %s: %s unknown', issuer, uid)
        return JsonResponse(error_body(UNKNOWN_CLIENT, 'No client has this id here.'),
                            status=404)
    from .tasks import resync_client_task
    resync_client_task.enqueue(uid)
    clients_logger.info('client resync from %s: %s queued', issuer, uid)
    return JsonResponse({'status': 'queued'}, status=202)


@require_POST
@signed_endpoint
def contact_messages_resync(request):
    """POST /api/v1/contact-messages/resync, signed by the admin site
    (`resync_contact_message`), body `{"aggregate_id": "<uid>"}`: emit that contact
    message's current state again (mytp_publicsite.contact_sync: `contact_message.updated`)
    as its next version. Answers 202 `{"status": "queued"}` and enqueues the task
    (`integration.tasks.resync_contact_message_task`); 404 `unknown_contact_message` for a
    uid that is no message here (never one, or deleted); 400 `invalid_body` for any other
    body (extra keys included). Only the admin site may ask: another signed peer is
    refused as an unknown key (401)."""
    refused = not_the_admin_site(request)
    if refused is not None:
        return refused
    uid = _resync_uid(request)
    if uid is None:
        return JsonResponse(error_body(INVALID_BODY, 'The body is not {"aggregate_id": '
                                                     '"<uuid>"}.'), status=400)
    issuer = request.interface_claims['iss']
    if not ContactMessage.objects.filter(uid=uid).exists():
        contact_messages_logger.info('contact message resync from %s: %s unknown', issuer,
                                     uid)
        return JsonResponse(error_body(UNKNOWN_CONTACT_MESSAGE,
                                       'No contact message has this id here.'), status=404)
    from .tasks import resync_contact_message_task
    resync_contact_message_task.enqueue(uid)
    contact_messages_logger.info('contact message resync from %s: %s queued', issuer, uid)
    return JsonResponse({'status': 'queued'}, status=202)


@require_http_methods(['GET', 'POST'])
@signed_endpoint
def remote_sample_record(request):
    """/api/v1/remote/sample-record, signed by the admin site with the admin user's
    access (staging only, INTERFACE_SAMPLE_RECORDS). GET: the newest sample record, with
    the fields the user's role sees and its version (integration.remote.remote_read).
    POST (entry 6): a remote write of its note (`RemoteWriteRequest`; idempotent,
    versioned: integration.remote.remote_write, through
    integration.sample.update_sample_record). Another signed peer is refused (401
    `unknown_key`) first, whatever the setting; then 404 `not_found` when the setting
    is off."""
    refused = not_the_admin_site(request)
    if refused is not None:
        return refused
    if not sample.enabled():
        return remote.error(contract_errors.NOT_FOUND)
    if request.method == 'POST':
        return remote.remote_write(request, sample.RESOURCE, sample.load,
                                   sample.update_sample_record, sample.build,
                                   assignee=sample.assignee, version=sample.version)
    return remote.remote_read(request, sample.RESOURCE, None, sample.load, sample.build,
                              assignee=sample.assignee, version=sample.version)


@require_http_methods(['GET', 'POST'])
@signed_endpoint
def remote_pending_transfers(request):
    """/api/v1/remote/pending-transfers, signed by the admin site with the admin user's
    access (epic-ordering 9.18, resource `pending_transfer`, area `sales_orders`). GET:
    this region's orders waiting for a bank transfer, a `RemoteList` with the fields the
    role sees, each order logged (integration.remote.remote_list). POST: a remote write
    of one order's `state`, `paid` or `cancelled` (`RemoteWriteRequest` with the order's
    `object_id` and `expected_version`; idempotent, versioned:
    integration.remote.remote_write), through `integration.transfers.update`, which calls
    `payments.service.mark_transfer_paid` or `cancel` as `admin_actor(<staff uuid>)`."""
    if request.method == 'POST':
        def update(object_id, expected_version, changes):
            # remote_write calls this only once the token's actor was granted the write.
            actor = remote_actor(request.interface_claims)
            return transfers.update(object_id, expected_version, changes,
                                    actor=admin_actor(actor.sub))
        return remote.remote_write(request, transfers.RESOURCE, transfers.load, update,
                                   transfers.build, version=transfers.version,
                                   home_region=transfers.home_region)
    return remote.remote_list(request, transfers.RESOURCE, transfers.load_all,
                              transfers.build, version=transfers.version)


@require_http_methods(['GET', 'POST'])
@signed_endpoint
def remote_sale_orders(request):
    """/api/v1/remote/sale-orders, signed by the admin site with the admin user's access
    (epic-sales-finance 13.1, mytp_core 0.44.0, resource `sale_order`, area `sales_orders`,
    read only). GET: every order ever placed in this region, newest first, a `RemoteList`
    with the fields the role sees (no lines), filtered by the query string
    (`SaleOrderQuery`; an unknown name or a bad value is a 400) and, for a Commercial
    Regional Manager, limited to clients whose home region is theirs
    (integration.remote.remote_list). GET `?id=<order uuid>`: one order with its lines and
    its version (integration.remote.remote_read); a regional manager gets it only when the
    client's home region is theirs. POST (epic-sales-finance 13.4, mytp_core 0.50.0): the
    order's full refund (`SaleOrderChanges`: `state` `refunded`, `refund_reason`, optional
    `refund_note`; the Sysadmin and the Financial Manager), the same flow as a write but
    outside any transaction (integration.remote.remote_write `outside`):
    `integration.sale_orders.cancel_with_refund` calls `payments.refunds.refund` as
    `admin_actor(<staff uuid>)`. POST (epic-sales-finance 13.2, mytp_core 0.52.0): the late bank
    transfer (`SaleOrderChanges` `{"state": "paid"}`), an ordinary atomic write (no gateway:
    `update`): `integration.sale_orders.reopen_and_pay` calls `payments.service.reopen_and_pay`
    as `admin_actor(<staff uuid>)`, which reopens a cancelled or expired transfer order and
    pays it, or refuses with a typed 409 and moves nothing."""
    if request.method == 'POST':
        def outside(object_id, expected_version, changes):
            # remote_write calls this only once the token's actor was granted the write.
            actor = remote_actor(request.interface_claims)
            return sale_orders.cancel_with_refund(object_id, expected_version, changes,
                                                  actor=admin_actor(actor.sub))

        def update(object_id, expected_version, changes):
            actor = remote_actor(request.interface_claims)
            return sale_orders.reopen_and_pay(object_id, expected_version, changes,
                                              actor=admin_actor(actor.sub))
        return remote.remote_write(request, sale_orders.RESOURCE, sale_orders.load, update,
                                   sale_orders.build_one, version=sale_orders.version,
                                   home_region=sale_orders.home_region, outside=outside,
                                   outside_when=lambda changes: changes.get('state') == 'refunded')
    if 'id' in request.GET:
        return remote.remote_read(request, sale_orders.RESOURCE, request.GET.get('id'),
                                  sale_orders.load, sale_orders.build_one,
                                  version=sale_orders.version,
                                  home_region=sale_orders.home_region)
    return remote.remote_list(request, sale_orders.RESOURCE, sale_orders.load_all,
                              sale_orders.build, version=sale_orders.version,
                              query=sale_orders.parse_query, omit=sale_orders.SINGLE_READ_ONLY)


@require_http_methods(['GET', 'POST'])
@signed_endpoint
def remote_work_orders(request):
    """/api/v1/remote/work-orders, signed by the admin site with the admin user's access
    (epic-case-lifecycle 10.1, resource `work_order`, area `work_orders`). GET `?id=`: one
    work order with the fields the role sees and its version
    (integration.remote.remote_read). POST: a remote write of one staff move
    (`RemoteWriteRequest` with the work order's `object_id` and `expected_version`;
    idempotent, versioned: integration.remote.remote_write), through
    `integration.work_orders.update`, which calls `patients.service.apply_move`,
    `propose_assignee` or `confirm_assignee` as `admin_actor(<staff uuid>)`."""
    if request.method == 'POST':
        def update(object_id, expected_version, changes):
            # remote_write calls this only once the token's actor was granted the write.
            actor = remote_actor(request.interface_claims)
            return work_orders.update(object_id, expected_version, changes,
                                      actor=admin_actor(actor.sub), role=actor.role)
        return remote.remote_write(request, work_orders.RESOURCE, work_orders.load, update,
                                   work_orders.build, assignee=work_orders.assignee,
                                   version=work_orders.version)
    return remote.remote_read(request, work_orders.RESOURCE, request.GET.get('id'),
                              work_orders.load, work_orders.build,
                              assignee=work_orders.assignee, version=work_orders.version)


@require_http_methods(['GET', 'POST'])
@signed_endpoint
def remote_case_records(request):
    """/api/v1/remote/case-records, signed by the admin site with the admin user's access
    (epic-case-lifecycle 10.6, resource `case_records`, area `work_orders`). GET `?id=`:
    the records file of one work order with the fields the role sees and its version, and
    for a clean file a logged download URL valid 5 minutes at most
    (integration.remote.remote_read with `integration.case_records.read_build`; the URL only
    when the call carries a valid `reason` and, for `other`, a `reason_text`, which are the
    access reason of both rows: 0.61.0, 11.4). POST: a
    remote write of the "uploaded to the maker" mark (`RemoteWriteRequest` with the work
    order's `object_id` and `expected_version`; idempotent, versioned:
    integration.remote.remote_write), through `integration.case_records.update`, which
    calls `records.service.mark_uploaded` as `admin_actor(<staff uuid>)`. The download's
    access record failing is a 503 `access_log_unavailable` (no URL); a site without the
    bucket settings answers 503 `unavailable`."""
    if request.method == 'POST':
        def update(object_id, expected_version, changes):
            # remote_write calls this only once the token's actor was granted the write.
            actor = remote_actor(request.interface_claims)
            return case_records.update(object_id, expected_version, changes,
                                       actor=admin_actor(actor.sub), role=actor.role)
        return remote.remote_write(request, case_records.RESOURCE, case_records.load,
                                   update, case_records.build,
                                   assignee=case_records.assignee,
                                   version=case_records.version)
    reason = case_records.stored_reason(request)
    try:
        return remote.remote_read(request, case_records.RESOURCE, request.GET.get('id'),
                                  case_records.load, case_records.read_build(request, reason),
                                  assignee=case_records.assignee,
                                  version=case_records.version,
                                  reason_asked=case_records.asked_reason(request),
                                  access_reason=((lambda record: reason or None)
                                                 if request.GET.get('reason') is not None
                                                 else None))
    except storage_service.AccessRecordFailed:
        return remote.error(contract_errors.ACCESS_LOG_UNAVAILABLE)
    except storage_service.NotConfigured:
        logger.error('remote case records: the file storage is not configured')
        return remote.no_store(JsonResponse(
            error_body(contract_errors.UNAVAILABLE, 'File storage is not configured.'),
            status=503))


@require_http_methods(['GET', 'POST'])
@signed_endpoint
def remote_case_stl(request):
    """/api/v1/remote/case-stl, signed by the admin site with the admin user's access
    (epic-case-lifecycle 10.9, resource `case_stl`, area `work_orders`). GET `?id=`: the
    STL files of one work order with the fields the role sees and its version
    (integration.remote.remote_read). POST: a remote write of exactly one of
    `start_upload` (the answer's `upload` has the object's uuid and a presigned PUT URL of
    15 minutes: the one write answer that carries a URL), `complete_upload` (answers at once,
    the copy and the scan run in the background), `remove` and `set_link` (0.61.0: the third-party
    download link, empty clears it)
    (`RemoteWriteRequest` with the work order's `object_id` and `expected_version`;
    idempotent, versioned: integration.remote.remote_write), through
    `integration.case_stl.update` and `stl.service` as `admin_actor(<staff uuid>)`. A site
    without the bucket settings, or a bucket that cannot be read, answers 503
    `unavailable` (nothing applied)."""
    if request.method == 'POST':
        answer = {}

        def update(object_id, expected_version, changes):
            # remote_write calls this only once the token's actor was granted the write.
            actor = remote_actor(request.interface_claims)
            return case_stl.update(object_id, expected_version, changes,
                                   actor=admin_actor(actor.sub), role=actor.role,
                                   answer=answer)

        def build(work_order):
            return case_stl.build(work_order, upload=answer.get('upload'), files=False)
        try:
            return remote.remote_write(request, case_stl.RESOURCE, case_stl.load, update,
                                       build, assignee=case_stl.assignee,
                                       version=case_stl.version)
        except (stl_service.NotConfigured, stl_service.BucketUnreadable):
            logger.error('remote case stl: the file storage is not available')
            return remote.no_store(JsonResponse(
                error_body(contract_errors.UNAVAILABLE, 'File storage is not available.'),
                status=503))
    return remote.remote_read(request, case_stl.RESOURCE, request.GET.get('id'),
                              case_stl.load, case_stl.build, assignee=case_stl.assignee,
                              version=case_stl.version)


@require_http_methods(['GET', 'POST'])
@signed_endpoint
def remote_case_files(request):
    """/api/v1/remote/case-files, signed by the admin site with the admin user's access
    (epic-clinical-ops 11.14, resource `case_file`, area `work_orders`). GET `?id=`: the
    files of one work order with the fields the role sees and its version
    (integration.remote.remote_read). POST: a remote write of exactly one of
    `start_upload` (the answer's `upload` has the object's uuid and a presigned PUT URL of
    15 minutes: the one write answer that carries a URL), `complete_upload` and `remove`
    (`RemoteWriteRequest` with the work order's `object_id` and `expected_version`;
    idempotent, versioned: integration.remote.remote_write), through
    `integration.case_files.update` and `case_files.service` as `admin_actor(<staff uuid>)`. A site
    without the bucket settings, or a bucket that cannot be read, answers 503
    `unavailable` (nothing applied)."""
    if request.method == 'POST':
        answer = {}

        def update(object_id, expected_version, changes):
            # remote_write calls this only once the token's actor was granted the write.
            actor = remote_actor(request.interface_claims)
            return case_files.update(object_id, expected_version, changes,
                                   actor=admin_actor(actor.sub), role=actor.role,
                                   answer=answer)

        def build(work_order):
            return case_files.build(work_order, upload=answer.get('upload'), files=False)
        try:
            return remote.remote_write(request, case_files.RESOURCE, case_files.load, update,
                                       build, assignee=case_files.assignee,
                                       version=case_files.version)
        except (case_files_service.NotConfigured, case_files_service.BucketUnreadable):
            logger.error('remote case files: the file storage is not available')
            return remote.no_store(JsonResponse(
                error_body(contract_errors.UNAVAILABLE, 'File storage is not available.'),
                status=503))
    return remote.remote_read(request, case_files.RESOURCE, request.GET.get('id'),
                              case_files.load, case_files.build, assignee=case_files.assignee,
                              version=case_files.version)


@require_http_methods(['GET', 'POST'])
@signed_endpoint
def remote_appointments(request):
    """/api/v1/remote/appointments, signed by the admin site with the admin user's access
    (epic-appointments 12.1, resource `appointment`, area `work_orders`). GET `?id=`: the
    appointments of one work order, with the meeting link, with the fields the role sees
    (integration.remote.remote_read). POST: a remote write of `record` (`RemoteWriteRequest`
    with the work order's `object_id` and `expected_version` 1; idempotent: an appointment per
    key), through `integration.appointments.update` and `appointments.service` as
    `admin_actor(<staff uuid>)`; the answer's `appointment_id` is the new appointment."""
    if request.method == 'POST':
        answer = {}

        def update(object_id, expected_version, changes):
            # remote_write calls this only once the token's actor was granted the write.
            actor = remote_actor(request.interface_claims)
            return appointments.update(object_id, expected_version, changes,
                                       actor=admin_actor(actor.sub), role=actor.role,
                                       answer=answer)

        def build(work_order):
            return appointments.build(work_order, appointment=answer.get('appointment'),
                                      appointments=False)
        return remote.remote_write(request, appointments.RESOURCE, appointments.load, update,
                                   build, assignee=appointments.assignee,
                                   version=appointments.version)
    return remote.remote_read(request, appointments.RESOURCE, request.GET.get('id'),
                              appointments.load, appointments.build,
                              assignee=appointments.assignee, version=appointments.version)


@require_http_methods(['GET', 'POST'])
@signed_endpoint
def remote_patients(request):
    """/api/v1/remote/patients, signed by the admin site with the admin user's access
    (epic-case-lifecycle 10.7, widened by epic-clinical-ops 11.6: resource `patient`, area
    `patients`). The record is a patient (`?id=<patient uuid>`; a work order's uuid, the 10.7
    key, still names its patient) and its version the patient's. GET: the patient's file
    (integration.remote.remote_read). POST: a remote write of exactly one of `{"delete":
    true}`, `{"admin_comment": text}` and `{"active": bool}` (`RemoteWriteRequest` with the
    record's `object_id` and the patient's `expected_version`; idempotent, versioned:
    integration.remote.remote_write), through `integration.patients.update`, which calls
    `patients.service` as `admin_actor(<staff uuid>)`. The Sysadmin and the Clinical Manager
    read every patient, a Clinical User only the patients of a live work order assigned to
    them. A patient with a live or pending-payment work order is answered 409
    `stale_version`. Answers are `Cache-Control: no-store`."""
    actor = remote_actor(request.interface_claims)
    assignee = patients.assignee_of(actor.sub) if actor is not None else None
    if request.method == 'POST':
        def update(object_id, expected_version, changes):
            # remote_write calls this only once the token's actor was granted the write.
            return patients.update(object_id, expected_version, changes,
                                   actor=admin_actor(actor.sub), role=actor.role)
        return remote.remote_write(request, patients.RESOURCE, patients.load, update,
                                   patients.build, assignee=assignee,
                                   version=patients.version)
    return remote.remote_read(request, patients.RESOURCE, request.GET.get('id'),
                              patients.load, patients.build, assignee=assignee,
                              version=patients.version)


@require_POST
@signed_endpoint
def remote_patients_search(request):
    """/api/v1/remote/patients/search, signed by the admin site with the admin user's access
    (epic-clinical-ops 11.6, resource `patient`). POST, the body a `PatientQuery` (the search
    term, the status filter and the page, in the signed body and never in a URL; a bad body
    is a 400): one page of the region's patients, a paged `RemoteList` with the code, status,
    mark, due time and names, each logged (integration.remote.remote_list). A Clinical User
    gets the patients of the live work orders assigned to them only."""
    return remote.remote_list(request, patients.RESOURCE, patients.load_all, patients.build_row,
                              version=patients.version, query=patients.parse_query,
                              omit=patients.SINGLE_READ_ONLY, body_query=True,
                              assigned_list=True)


@require_http_methods(['GET', 'POST'])
@signed_endpoint
def remote_subscriptions(request):
    """/api/v1/remote/subscriptions, signed by the admin site with the admin user's access
    (epic-subscriptions 8.10, resource `subscription`, area `clients`; the Sysadmin and the
    Commercial Manager only, other roles 403). The record is a doctor (`?id=<doctor uid>`, the
    client record the admin site holds) and its version the subscription record's. GET: the
    record's level, row, dates, auto-renew and included cases
    (integration.remote.remote_read). POST: a remote write of `{"subscription_id": ...,
    "ends_on": ..., "consent": true}` or `{"end_now": true, "consent": true}`
    (`RemoteWriteRequest` with the doctor's `object_id` and the record's `expected_version`;
    idempotent, versioned: integration.remote.remote_write), through
    `integration.subscriptions.update`, which calls `subscriptions.service.assign_manual` or
    `end_manual` as `admin_actor(<staff uuid>)`. Answers are `Cache-Control: no-store`."""
    if request.method == 'POST':
        def update(object_id, expected_version, changes):
            # remote_write calls this only once the token's actor was granted the write.
            actor = remote_actor(request.interface_claims)
            return subscriptions.update(object_id, expected_version, changes,
                                        actor=admin_actor(actor.sub), role=actor.role)
        return remote.remote_write(request, subscriptions.RESOURCE, subscriptions.load,
                                   update, subscriptions.build,
                                   version=subscriptions.version)
    return remote.remote_read(request, subscriptions.RESOURCE, request.GET.get('id'),
                              subscriptions.load, subscriptions.build,
                              version=subscriptions.version)


@require_POST
@signed_endpoint
def remote_doctor_patients(request):
    """/api/v1/remote/doctor-patients, signed by the admin site with the admin user's access
    (epic-clinical-ops 11.7, resource `doctor_patient`, area `patients`; the Sysadmin and the
    Clinical Manager only, other roles 403). The record is a doctor (the `object_id` of the
    `RemoteWriteRequest`, the client record the admin site holds), its version fixed at 1. POST
    only, a remote write of `{"first_name": ..., "surname": ..., "reference": ...}` (both names
    or a reference; idempotent: integration.remote.remote_write), through
    `integration.doctor_patients.update`, which calls `patients.service.create_patient` as
    `admin_actor(<staff uuid>)` and queues the doctor's email for the commit. The answer holds
    the new patient's UUID and code. Answers are `Cache-Control: no-store`."""
    def update(object_id, expected_version, changes):
        # remote_write calls this only once the token's actor was granted the write.
        actor = remote_actor(request.interface_claims)
        return doctor_patients.update(object_id, expected_version, changes,
                                      actor=admin_actor(actor.sub), role=actor.role)
    return remote.remote_write(request, doctor_patients.RESOURCE, doctor_patients.load, update,
                               doctor_patients.build, version=doctor_patients.version)


@require_POST
@signed_endpoint
def remote_patient_work_orders(request):
    """/api/v1/remote/patient-work-orders, signed by the admin site with the admin user's access
    (epic-clinical-ops 11.8, resource `patient_work_order`, area `work_orders`; the Sysadmin and
    the Clinical Manager only, other roles 403). The record is a patient (the `object_id` of the
    `RemoteWriteRequest`, the patient's own UUID), its version fixed at 1. POST only, a remote
    write of `{"product_id": ...}` (idempotent: integration.remote.remote_write), through
    `integration.patient_work_orders.update`, which calls
    `patients.service.create_manual_work_order` as `admin_actor(<staff uuid>)` and queues the
    doctor's message for the commit. A state that does not allow it (a patient or doctor that is
    not active, a product the doctor could not buy) is 409 `refused` with its text. The answer
    holds the new work order's UUID and code. Answers are `Cache-Control: no-store`."""
    def update(object_id, expected_version, changes):
        # remote_write calls this only once the token's actor was granted the write.
        actor = remote_actor(request.interface_claims)
        return patient_work_orders.update(object_id, expected_version, changes,
                                          actor=admin_actor(actor.sub), role=actor.role)
    return remote.remote_write(request, patient_work_orders.RESOURCE, patient_work_orders.load,
                               update, patient_work_orders.build,
                               version=patient_work_orders.version)


@require_GET
@signed_endpoint
def remote_maker_logins(request):
    """/api/v1/remote/maker-logins, signed by the admin site with the admin user's access
    (epic-clinical-ops 11.5, resource `maker_login`, area `work_orders`, read only). GET
    `?id=<login uuid>&work_order=<work order uuid>`: the doctor's login to a maker's platform
    (`accounts.makers_remote`, through integration.remote.remote_read). Any login of the doctor
    may be revealed, logged against a live work order of that doctor (a Clinical User's own
    assigned one; 11.9, decision 3a): its UUID is the access reason of every row logged (granted or
    refused), so each view names its case; any other work order (another doctor's, not live, or a
    Clinical User's other specialist's) is answered 404. The Sysadmin and
    the Clinical Manager reveal any login in the region, a Clinical User only when they are the
    assignee of a live work order of that doctor. Only the fields the role is granted are
    decrypted, after the access is logged; a log that cannot be written returns nothing (503).
    Values are never logged. Answers are `Cache-Control: no-store`."""
    actor = remote_actor(request.interface_claims)
    assignee = makers_remote.assignee_of(actor.sub) if actor is not None else None
    work_order = request.GET.get('work_order')
    return remote.remote_read(
        request, makers_remote.RESOURCE, request.GET.get('id'), makers_remote.load,
        makers_remote.build, assignee=assignee, version=makers_remote.version,
        build_fields=True, reason_asked=makers_remote.asked(work_order),
        access_reason=lambda record: makers_remote.access_reason(record, work_order, actor))


@require_GET
@signed_endpoint
def remote_client_maker_logins(request):
    """/api/v1/remote/client-maker-logins, signed by the admin site with the admin user's access
    (epic-clinical-ops 11.9, resource `client_maker_login`, area `work_orders`, read only). GET
    `?client_uid=<doctor uid>` (a bad or missing filter is a 400): the doctor's saved maker
    logins as a `RemoteList` with `maker`, `other_name` and `saved_at`, never a secret, each
    logged (integration.remote.remote_list; `integration.client_maker_logins`). A Clinical User
    gets the logins of a doctor with a live work order assigned to them only. Answers are
    `Cache-Control: no-store`."""
    return remote.remote_list(request, client_maker_logins.RESOURCE,
                              client_maker_logins.load_all, client_maker_logins.build,
                              query=client_maker_logins.parse_query, assigned_list=True)


@require_http_methods(['GET', 'POST'])
@signed_endpoint
def remote_client_comments(request):
    """/api/v1/remote/client-comments, signed by the admin site with the admin user's access
    (epic-clinical-ops 11.9, resource `client_comment`, area `clients`). The record is a doctor
    (`?id=<doctor uid>`) and its version the comment's. GET: the comment, who wrote it and when
    (integration.remote.remote_read). POST: a remote write of `{"comment": text}`
    (`RemoteWriteRequest` with the doctor's `object_id` and the comment's `expected_version`;
    idempotent, versioned: integration.remote.remote_write), through
    `integration.client_comments.update`. Everyone who opens the client page reads it; the
    Financial Manager does not write it; a Clinical User only for a doctor with a live work order
    assigned to them and the Commercial Regional Manager for the doctors of their home region.
    Answers are `Cache-Control: no-store`."""
    actor = remote_actor(request.interface_claims)
    assignee = client_comments.assignee_of(actor.sub) if actor is not None else None
    if request.method == 'POST':
        def update(object_id, expected_version, changes):
            # remote_write calls this only once the token's actor was granted the write.
            return client_comments.update(object_id, expected_version, changes,
                                          actor_uuid=actor.sub, role=actor.role)
        return remote.remote_write(request, client_comments.RESOURCE, client_comments.load,
                                   update, client_comments.build, assignee=assignee,
                                   version=client_comments.version,
                                   home_region=client_comments.home_region)
    return remote.remote_read(request, client_comments.RESOURCE, request.GET.get('id'),
                              client_comments.load, client_comments.build, assignee=assignee,
                              version=client_comments.version,
                              home_region=client_comments.home_region)

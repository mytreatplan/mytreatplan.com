"""Work orders on the admin site (epic-case-lifecycle 10.1; mytp_core 0.36.0, resource
`work_order`, area `work_orders`): the admin site reads one case and asks for one staff
move on it.

`GET /api/v1/remote/work-orders?id=<work order uuid>` (integration.remote.remote_read): the
case's `code`, `stage`, `product_category`, `assignee` (the admin user it is assigned to) and
`move` (the last named move that changed it) and (mytp-core 0.43.0, epic-clinical-ops 11.1)
the file: times, patient code, the doctor's client uid, the maker, how and when it was
assigned, the patient's comment (read only) and the two staff notes with who wrote them and
when, with its version; no patient name and no financial field.

`POST` to the same route (integration.remote.remote_write): `{"move": "<staff move>"}` (and
`"assignee"` for `assign`), a proposal, or one note (`{"comment": ...}` or
`{"planning_notes": ...}`) for the work order the request's `object_id` names, at its
`expected_version`. `update` is a thin adapter (AD-15): it calls
`patients.service.apply_move` (or `update_note`) as `admin_actor(<staff uuid>)`. A move the stage no longer
allows, or one the service refuses, is answered as a 409 `stale_version` (as the bank
transfer route does): the admin site reloads the case.
"""
import datetime
import logging
import uuid

from mytp_core import access
from patients import service
from patients.models import Patient, StageChange, WorkOrder

from .remote import RecordGone, StaleVersion

logger = logging.getLogger(__name__)

RESOURCE = access.WORK_ORDER


def load(object_id=None):
    """The work order `object_id`, or None (none named, not a UUID, or no such case)."""
    if object_id is None:
        return None
    try:
        pk = uuid.UUID(str(object_id))
    except ValueError:
        return None
    return WorkOrder.objects.filter(pk=pk).first()


def version(work_order):
    return work_order.version


def assignee(work_order):
    """The assigned admin user's UUID (text), or None: the `assigned` scope's check."""
    return str(work_order.assignee_uuid) if work_order.assignee_uuid else None


def _utc(moment):
    """`moment` as the contract's UTC text ("2026-12-01T10:00:00Z"), or None."""
    if moment is None:
        return None
    return moment.astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _text(value):
    return str(value) if value else None


def _maker_code(work_order):
    """The order line's raw maker code and `other` name ('' and '' without a line)."""
    if work_order.order_line_id is None:
        return '', ''
    from payments.models import OrderLine
    return (OrderLine.objects.filter(pk=work_order.order_line_id)
            .values_list('maker', 'other_name').first() or ('', ''))


def _maker(work_order):
    """The maker the doctor chose on the case's order line, by name (the catalogue's brand name
    for a named maker, "Undecided", "Other"), and the name given with `other`; '' without a
    line or for in-house printing."""
    if work_order.order_line_id is None:
        return '', ''
    from accounts.makers import MAKER_NAMES
    from payments.models import OrderLine
    line = (OrderLine.objects.filter(pk=work_order.order_line_id)
            .values_list('maker', 'other_name').first())
    if line is None or not line[0]:
        return '', ''
    code, other_name = line
    names = {**MAKER_NAMES, 'undecided': 'Undecided', 'other': 'Other'}
    return names.get(code, code), other_name


def _maker_login(work_order, patient, maker_code, other_name):
    """The UUID of the maker login the case's doctor saved for the order line's maker (a named
    maker, or the `other` name, case-insensitively), or None: no patient, no line, a maker
    that is undecided or in-house, or no saved login (epic-clinical-ops 11.5). An id only."""
    from accounts.models import MakerLogin
    if patient is None or not maker_code or maker_code == 'undecided':
        return None
    logins = MakerLogin.objects.filter(user_id=patient.doctor_id, maker=maker_code)
    if maker_code == MakerLogin.Maker.OTHER:
        if not other_name:
            return None
        logins = logins.filter(other_name__iexact=other_name)
    found = logins.values_list('pk', flat=True).first()
    return str(found) if found is not None else None


def maker_login_of(work_order):
    """The UUID (text) of the maker login of the work order's own maker, or None (the `maker_login`
    of the read, and what the reveal checks)."""
    patient = Patient.objects.filter(pk=work_order.patient_id).first()
    return _maker_login(work_order, patient, *_maker_code(work_order))


def build(work_order):
    """Every field of the resource, JSON-ready (the contract's `WorkOrderData`)."""
    last = (StageChange.objects.filter(work_order_id=work_order.pk).exclude(move='')
            .order_by('-at', '-id').values_list('move', flat=True).first())
    patient = (Patient.objects.select_related('doctor')
               .filter(pk=work_order.patient_id).first())
    maker, maker_other_name = _maker(work_order)
    return {
        'code': work_order.code,
        'stage': work_order.stage,
        'product_category': service.product_category(work_order),
        'assignee': assignee(work_order),
        'move': last or None,
        'proposed_assignee': (str(work_order.proposed_assignee_uuid)
                              if work_order.proposed_assignee_uuid
                              and work_order.stage == 'pending_assignment' else None),
        'firm_after': _utc(service.firm_after(work_order)),
        'created_at': _utc(work_order.created_at),
        'updated_at': _utc(work_order.updated_at),
        'patient_code': patient.code if patient is not None else None,
        'client_uid': str(patient.doctor.uid) if patient is not None else None,
        'maker': maker,
        'maker_other_name': maker_other_name,
        'maker_login': _maker_login(work_order, patient, *_maker_code(work_order)),
        'assignment_method': work_order.assignment_method or None,
        'assigned_at': _utc(work_order.assigned_at),
        'doctor_comment': (patient.comments or '') if patient is not None else '',
        'comment': work_order.comment or '',
        'comment_by': _text(work_order.comment_by_uuid),
        'comment_at': _utc(work_order.comment_at),
        'planning_notes': work_order.planning_notes or '',
        'planning_notes_by': _text(work_order.planning_notes_by_uuid),
        'planning_notes_at': _utc(work_order.planning_notes_at),
        # The write names a manager's role also "sees" (mytp_core.access): always null, as
        # integration.case_stl does for its writes.
        'propose_assignee': None,
        'confirm_assignee': None,
    }


def update(object_id, expected_version, changes, *, actor, role=''):
    """Apply a remote write's `changes` (exactly one of `{"move": ..., "assignee": ...}`,
    `{"propose_assignee": ...}`, `{"confirm_assignee": true}`, `{"comment": ...}` and
    `{"planning_notes": ...}`, already checked by the contract and the role's writable
    fields) to the work order `object_id` as `actor` (`subscriptions.service.admin_actor`),
    in the caller's transaction: the one service call (`apply_move`, `propose_assignee`,
    `confirm_assignee` or `update_note`). Returns the work order;
    RecordGone when it does not exist; StaleVersion when the version moved on or the
    change is refused."""
    work_order = load(object_id)
    if work_order is None:
        raise RecordGone(object_id)
    try:
        for note in service.NOTE_FIELDS:
            if changes.get(note) is not None:
                kind = note
                return service.update_note(work_order, note, changes[note],
                                           expected_version, actor)
        if changes.get('propose_assignee') is not None:
            kind = 'propose_assignee'
            return service.propose_assignee(work_order, expected_version,
                                            changes['propose_assignee'], actor, role=role)
        if changes.get('confirm_assignee'):
            kind = 'confirm_assignee'
            return service.confirm_assignee(work_order, expected_version, actor)
        kind = changes['move']
        if kind in ('assign', 'reassign') and role == 'clinical_user':
            raise service.MoveRefused('a clinical user assigns no one')
        return service.apply_move(work_order, kind, expected_version, actor,
                                  assignee=changes.get('assignee'))
    except service.StaleVersion as stale:
        raise StaleVersion(stale.current) from None
    except service.PatientError as refused:
        # Still at the version, yet the change is not allowed now: nothing changed; the
        # admin site reloads the case.
        logger.info('work order %s: %s refused (%s)', work_order.pk, kind,
                    type(refused).__name__)
        work_order.refresh_from_db()
        raise StaleVersion(work_order.version) from None

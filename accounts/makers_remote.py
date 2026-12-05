"""The regional reveal of a doctor's maker login (epic-doctor-profile entry 8 built the seam;
epic-clinical-ops 11.5 serves it, mytp_core 0.49.0, resource `maker_login`, area `work_orders`):
`integration.views.remote_maker_logins` answers a GET through `integration.remote.remote_read`
with these functions, shaped like `integration/sample.py`.

The object id is the login's UUID (the work order's `maker_login` gives it, or the client page's
list, 11.9) and the call names its work order (`work_order=<uuid>`): `access_reason` checks that
the work order is a live one of the login's doctor (and, for a Clinical User, assigned to them)
and gives the work order's UUID, which every access row carries. (11.5 also required the login to
be the work order's own maker's; the client page of 11.9 reveals any of the doctor's logins and logs
the client's newest live case, a Clinical User's own assigned one, decision 3a, 2026-12-05, so that
requirement went.) The Sysadmin and the
Clinical Manager reveal any login in the region; a Clinical User only when they are the
assignee of a live work order of that doctor (`assignee_of`). The framework logs who, when, the
resource, the object, the field names and the work order's UUID (never values) in `RemoteAccess`
before `build` runs, passes it only the fields the role was granted, and it is the only place a
username or a password leaves the database. Nothing here logs a value.
"""
import uuid

from django.core.exceptions import ValidationError

from .models import MakerLogin

RESOURCE = 'maker_login'
# The fields a reveal may ask for.
FIELDS = ('maker', 'other_name', 'username', 'password')


def load(object_id):
    """The login with this UUID in this region, or None (an unknown or another region's
    id: the framework answers 404)."""
    if object_id is None:
        return None
    try:
        # The secrets are read (decrypted) only when `build` asks for a granted field.
        return MakerLogin.objects.defer('username', 'password').filter(pk=object_id).first()
    except (ValueError, TypeError, ValidationError):
        return None


def assignee_of(admin_uuid):
    """The `assignee` function for the ``assigned`` scope (a Clinical User): the admin user's
    UUID when they are the assignee of a live work order of the login's doctor, else None."""
    def assignee(record):
        from patients.models import WorkOrder
        from mytp_core import stages
        live = WorkOrder.objects.filter(patient__doctor_id=record.user_id,
                                        assignee_uuid=admin_uuid,
                                        stage__in=sorted(stages.LIVE_STAGES)).exists()
        return str(admin_uuid) if live else None
    return assignee


def asked(work_order_id):
    """What the call claims as its work order, for a refused row: the UUID in canonical form, else
    the raw text cut to 50 characters."""
    try:
        return str(uuid.UUID(str(work_order_id)))
    except ValueError:
        return str(work_order_id or '')[:50]


def access_reason(record, work_order_id, actor=None):
    """The UUID (text) of the work order `work_order_id` (the call's) when it may be the case a
    reveal of this login is logged with (decision 3a, epic-clinical-ops 11.9): a work order of the
    login's doctor in a live stage; and, when the actor's rule is the ``assigned`` scope (a Clinical
    User; `actor` is the token's `RemoteActor`), one assigned to them. Else None (the framework
    answers 404 and logs a refusal). The UUID is the access row's reason: the case the login was
    revealed for."""
    from mytp_core import access, stages
    from patients.models import WorkOrder
    try:
        work_order = (WorkOrder.objects.filter(
            pk=work_order_id, patient__doctor_id=record.user_id,
            stage__in=sorted(stages.LIVE_STAGES)).first())
    except (ValueError, TypeError, ValidationError):
        return None
    if work_order is None:
        return None
    rule = access.rule_for(RESOURCE, actor.role) if actor is not None else None
    if rule is not None and rule.scope == access.ASSIGNED and (
            work_order.assignee_uuid is None or str(work_order.assignee_uuid) != actor.sub):
        return None
    return str(work_order.pk)


def version(record):
    """The login's version: when it was saved, in microseconds (a replace changes it)."""
    return int(record.saved_at.timestamp() * 1_000_000)


def build(record, fields):
    """The requested `fields` of the login, decrypted (only those: ValueError for a name
    that is not in FIELDS)."""
    unknown = set(fields) - set(FIELDS)
    if unknown:
        raise ValueError(f'Not a maker login field: {", ".join(sorted(unknown))}')
    return {name: getattr(record, name) for name in fields}

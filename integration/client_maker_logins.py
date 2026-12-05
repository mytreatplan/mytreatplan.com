"""A doctor's maker logins, listed (epic-clinical-ops 11.9; mytp_core 0.62.0, resource
`client_maker_login`, area `work_orders`, read only): the client page's Maker logins section on the
admin site. `GET /api/v1/remote/client-maker-logins?client_uid=<doctor uid>`
(integration.remote.remote_list, the query `mytp_core.contracts.ClientMakerLoginQuery`): the
doctor's saved logins with `maker`, `other_name` and `saved_at` and nothing secret; each record's
id is the login's own UUID, the one `accounts.makers_remote` reveals (the username and password
are never decrypted here: they are deferred, so no secret is read). Every listed login is logged
(`RemoteAccess`). The Sysadmin and the Clinical Manager list any doctor's logins; a Clinical User
only those of a doctor with a live work order assigned to them (`load_all` keeps nothing for
another doctor).
"""
import uuid

from django.contrib.auth import get_user_model

from accounts.client_sync import is_client
from accounts.makers import NAMED
from accounts.models import MakerLogin
from mytp_core import access, stages
from mytp_core.contracts import client_maker_login_query, utc_text
from patients.models import WorkOrder

RESOURCE = access.CLIENT_MAKER_LOGIN


def parse_query(params):
    """The `ClientMakerLoginQuery` of the request's query string; ValueError when it is not valid
    (`integration.remote.remote_list` answers 400)."""
    return client_maker_login_query(params)


def _client(client_uid):
    try:
        uid = uuid.UUID(str(client_uid))
    except ValueError:
        return None
    user = get_user_model().objects.filter(uid=uid, erased_at__isnull=True).first()
    return user if user is not None and is_client(user) else None


def load_all(limit, home_regions=None, query=None, assignee=None):
    """The doctor's logins (the named makers in their order, then the others by name), at most
    `limit`: none for an unknown or erased doctor, and, when `assignee` (a Clinical User's UUID)
    is given, none unless they are the assignee of a live work order of the doctor. The secrets are
    deferred (never read)."""
    user = _client(query.client_uid) if query is not None else None
    if user is None:
        return []
    if assignee is not None and not WorkOrder.objects.filter(
            patient__doctor_id=user.pk, assignee_uuid=assignee,
            stage__in=sorted(stages.LIVE_STAGES)).exists():
        return []
    rows = list(MakerLogin.objects.defer('username', 'password').filter(user_id=user.pk))
    order = {code: index for index, code in enumerate(NAMED)}
    rows.sort(key=lambda row: (order.get(row.maker, len(order)), row.other_name.casefold(),
                               row.saved_at))
    return rows[:limit]


def build(record):
    """Every field of the resource, JSON-ready (the contract's `ClientMakerLoginData`)."""
    return {'maker': record.maker, 'other_name': record.other_name,
            'saved_at': utc_text(record.saved_at)}

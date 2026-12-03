"""The appointments slot of the patient file (epic-appointments 12.1): the case's calls, only
from Assigned through Approved."""
from . import service


def slot_context(request, patient):
    """The context of the slot entry (templates/appointments/_appointments.html): `view`, the
    doctor's upcoming and past calls, or None (the template renders nothing)."""
    return {'view': service.doctor_view(patient)}

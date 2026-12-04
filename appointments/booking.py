"""The doctor's booking page (epic-appointments 12.6) at patients/<code>/book/: GET lists the
next free slots of the case's call length (from the admin site, 12.5, fetched only here, never
while the patient file renders) grouped by day in the doctor's zone; POST books the chosen slot
through `service.book` and goes back to the patient file with a message. Another doctor's or an
erased patient, and a case outside Assigned through Approved, are a 404. The hub's failures are
fixed texts, never a traceback or a code. The specialist is never named (decision 7b); the patient
code is the only thing a URL carries (AD-23)."""
import uuid
import zoneinfo
from datetime import UTC, date, datetime, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from accounts import profile
from approvals import service as approvals_service
from integration import hub
from patients import service as patients_service

from . import availability, service

SLOT_FORMAT = '%Y-%m-%dT%H:%M:%SZ'


def _patient_file(code):
    return reverse('patient', args=[code])


def _book_url(code):
    return reverse('case_book', args=[code])


def _unavailable():
    return _('Booking is not available right now. Try again later.')


def _not_for_case():
    return _('Booking is not available for this case.')


def _slots(work_order, doctor, after=None):
    """The next free slots as `(days, later)`: `days` a list of `{'label', 'slots': [{'value',
    'time', 'end_time'}]}` in the doctor's zone, `later` the date to ask from for more days (None
    when this was the last page). Raises the hub's failures."""
    answer = availability.free_slots(work_order, after=after)
    zone = profile.doctor_zone(doctor)[1]
    days = []
    for slot in answer.slots:
        start, end = slot.start.astimezone(zone), slot.end.astimezone(zone)
        label = date_format(start, 'l j F Y')
        if not days or days[-1]['label'] != label:
            days.append({'label': label, 'slots': []})
        days[-1]['slots'].append({'value': slot.start.astimezone(UTC).strftime(SLOT_FORMAT),
                                  'time': date_format(start, 'H:i'),
                                  'end_time': date_format(end, 'H:i')})
    later = None
    if len(answer.slots) >= availability.DEFAULT_LIMIT:
        later = answer.slots[-1].start.astimezone(zone).date() + timedelta(days=1)
    return days, later


def _page(request, patient, work_order, after=None):
    """The booking page with fresh slots and a new appointment id."""
    status = service.calls_status(work_order)
    context = {'patient': patient, 'appointment_id': uuid.uuid4(), 'days': [], 'later': None,
               'unavailable': '', 'minutes': work_order.call_minutes,
               'last_call': bool(status and status.last_call),
               'zone': profile.doctor_zone(patient.doctor)[0]}
    try:
        context['days'], context['later'] = _slots(work_order, patient.doctor, after)
    except hub.HubUnavailable:
        context['unavailable'] = _unavailable()
    except (hub.HubLookupFailed, ValueError):
        context['unavailable'] = _not_for_case()
    return render(request, 'appointments/book.html', context)


@login_required
@csrf_protect
@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
def book(request, code):
    """GET: the booking page. POST: book the chosen slot."""
    try:
        patient = approvals_service.own_patient(request.user, code)
    except approvals_service.NotFound:
        raise Http404
    current = patients_service.current_work_order(patient)
    if not service.in_window(current):
        raise Http404
    work_order = service.bookable(patient)
    if work_order is None:
        messages.error(request, _not_for_case())
        return redirect(_patient_file(patient.code))
    if request.method != 'POST':
        try:
            after = date.fromisoformat(request.GET.get('after', ''))
        except ValueError:
            after = None
        if after is not None and after <= timezone.localdate():
            after = None
        return _page(request, patient, work_order, after)
    try:
        appointment_id = uuid.UUID(request.POST.get('appointment', ''))
        start = datetime.strptime(request.POST.get('start', ''), SLOT_FORMAT).replace(
            tzinfo=zoneinfo.ZoneInfo('UTC'))
    except ValueError:
        messages.error(request, _('Pick a time to book your call.'))
        return redirect(_book_url(patient.code))
    status = service.calls_status(work_order)
    if status is not None and status.last_call and request.POST.get('understood') != 'on':
        messages.error(request, _('Tick "I understand" to book your last call.'))
        return redirect(_book_url(patient.code))
    try:
        service.book(request.user, patient, appointment_id, start)
    except availability.SlotTaken:
        messages.error(request, _('That time is no longer available. Pick another.'))
        return _page(request, patient, work_order)
    except hub.HubUnavailable:
        messages.error(request, _unavailable())
        return redirect(_patient_file(patient.code))
    except (hub.HubLookupFailed, service.BookingRefused):
        messages.error(request, _not_for_case())
        return redirect(_patient_file(patient.code))
    messages.success(request, _('Your call is requested. It shows as "Waiting for confirmation" '
                                'until the specialist confirms it.'))
    return redirect(_patient_file(patient.code))

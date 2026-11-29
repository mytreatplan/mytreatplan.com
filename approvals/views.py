"""The approval entry of the patient file (epic-case-lifecycle 10.8): the case-actions slot
entry (`slot_context`: the "Approve the case" button and its confirmation dialog) and
`approve` at patients/<code>/approve/: GET is the confirmation page (the no-JS fallback
of the dialog), POST approves and redirects to the patient file with a message. Another
doctor's or an erased patient is a 404. The patient code is the only thing a URL carries;
no patient name goes into a message or a log line (AD-23)."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from patients import service as patients_service

from . import service


def slot_context(request, patient):
    """The context of the slot entry (templates/approvals/_case_approval.html): the work
    order's version when the case may be approved (the button shows only then)."""
    work_order = service.approvable(patient)
    return {'approvable': work_order is not None,
            'version': work_order.version if work_order is not None else 0}


def _target(code):
    return reverse('patient', args=[code])


def _not_approvable():
    return _('This case is not waiting for your approval.')


@login_required
@csrf_protect
@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
def approve(request, code):
    """GET: the confirmation page. POST: the doctor's move `approve`."""
    try:
        patient = service.own_patient(request.user, code)
    except service.NotFound:
        raise Http404
    if request.method != 'POST':
        work_order = service.approvable(patient)
        if work_order is None:
            messages.error(request, _not_approvable())
            return redirect(_target(patient.code))
        return render(request, 'approvals/confirm.html', {
            'patient': patient, 'version': work_order.version})
    try:
        version = int(request.POST.get('version', ''))
    except ValueError:
        messages.error(request, _('The change could not be saved. Reload the page and try '
                                  'again.'))
        return redirect(_target(patient.code))
    try:
        service.approve(request.user, patient.code, version)
    except service.NotFound:
        raise Http404
    except service.NotApprovable:
        messages.error(request, _not_approvable())
    except patients_service.StaleVersion:
        messages.error(request, _('This case changed meanwhile. Reload the page and try '
                                  'again.'))
    except patients_service.MoveRefused:
        messages.error(request, _('The case could not be approved. Reload the page and try '
                                  'again.'))
    else:
        messages.success(request, _('Thank you. The case is approved.'))
    return redirect(_target(patient.code))

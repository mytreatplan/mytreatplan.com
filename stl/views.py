"""The STL section of the patient file (epic-case-lifecycle 10.9, L8): the case-actions slot
entry (`slot_context`, the clean files of each approved in-house case) and the download at
patients/<code>/stl/<object uuid>/. The doctor's download goes through
`storage.service.download_url`, which records it (reason `stl_download`) before the URL is
made; the URL lives 5 minutes and the browser saves the file as `<object uuid>.<extension>`.
Another doctor's or an erased patient, a file not offered (not approved, removed, not
clean) or an unconfigured bucket is a 404. No patient name or file name goes into a URL, a
message or a log line (AD-23)."""
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from accounts.client_sync import is_client
from patients import service as patients_service
from patients.models import Patient
from storage import service as storage_service

from . import service
from .models import CaseStlFile


def slot_context(request, patient):
    """The context of the slot entry (templates/stl/_case_stl.html): the approved cases
    with clean STL files, nothing before approval."""
    return {'cases': service.approved_cases(patient)}


@login_required
@never_cache
@require_http_methods(['GET', 'HEAD'])
def download(request, code, object_id):
    """302 to a fresh presigned download of the STL file, recorded first."""
    if not is_client(request.user):
        raise Http404
    patient = (patients_service.patients_of(request.user).filter(code=code)
               .exclude(status=Patient.ERASED).first())
    if patient is None:
        raise Http404
    row = (CaseStlFile.objects.filter(pk=object_id, work_order__patient_id=patient.pk,
                                      removed_at__isnull=True, stored_object__isnull=False)
           .select_related('stored_object').first())
    if row is None:
        raise Http404
    try:
        url = storage_service.download_url(row.stored_object, request.user,
                                           service.DOWNLOAD_REASON, request=request)
    except (storage_service.DownloadRefused, storage_service.NotConfigured):
        raise Http404
    except storage_service.AccessRecordFailed:
        return HttpResponse(status=503)
    return redirect(url)

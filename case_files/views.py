"""The case files section of the patient file (epic-clinical-ops 11.14): the case-actions slot
entry (`slot_context`, the clean files of each work order) and the download at
patients/<code>/files/<object uuid>/. The doctor's download goes through
`storage.service.download_url`, which records it (reason `case_file_download`) before the URL is
made; the URL lives 5 minutes and names nothing: the browser saves the file under its original
name from the `Content-Disposition` stored on the object. Another
doctor's or an erased patient, a file not offered (removed, not clean) or an unconfigured bucket
is a 404. No patient name or file name goes into a URL or a log line (AD-23)."""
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
from .models import CaseFile


def slot_context(request, patient):
    """The context of the slot entry (templates/case_files/_case_files.html): the work
    orders with clean files."""
    return {'cases': service.doctor_cases(patient)}


@login_required
@never_cache
@require_http_methods(['GET', 'HEAD'])
def download(request, code, object_id):
    """302 to a fresh presigned download of the file, recorded first."""
    if not is_client(request.user):
        raise Http404
    patient = (patients_service.patients_of(request.user).filter(code=code)
               .exclude(status=Patient.ERASED).first())
    if patient is None:
        raise Http404
    row = (CaseFile.objects.filter(pk=object_id, work_order__patient_id=patient.pk,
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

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
from .models import TREATMENT_VIDEO, CaseFile


def slot_context(request, patient):
    """The context of the slot entry (templates/case_files/_case_files.html): the work
    orders with clean files."""
    cases = service.doctor_cases(patient)
    return {'cases': cases, 'has_videos': any(case['videos'] for case in cases)}


def _file_of(request, code, object_id, kind=None):
    """The `CaseFile` the doctor may fetch (404 otherwise): the patient is the doctor's own
    and not erased, the file is on one of its work orders, linked and not removed; `kind`
    limits it to one kind."""
    if not is_client(request.user):
        raise Http404
    patient = (patients_service.patients_of(request.user).filter(code=code)
               .exclude(status=Patient.ERASED).first())
    if patient is None:
        raise Http404
    row = (CaseFile.objects.filter(pk=object_id, work_order__patient_id=patient.pk,
                                   removed_at__isnull=True, stored_object__isnull=False)
           .select_related('stored_object').first())
    if row is None or (kind is not None and row.kind != kind):
        raise Http404
    return row


def _redirect(request, row, reason, **options):
    try:
        url = storage_service.download_url(row.stored_object, request.user, reason,
                                           request=request, **options)
    except (storage_service.DownloadRefused, storage_service.NotConfigured):
        raise Http404
    except storage_service.AccessRecordFailed:
        return HttpResponse(status=503)
    return redirect(url)


@login_required
@never_cache
@require_http_methods(['GET', 'HEAD'])
def download(request, code, object_id):
    """302 to a fresh presigned download of the file, recorded first."""
    return _redirect(request, _file_of(request, code, object_id), service.DOWNLOAD_REASON)


@login_required
@never_cache
@require_http_methods(['GET', 'HEAD'])
def play(request, code, object_id):
    """302 to an inline presigned GET of a treatment video, valid 1 hour (a 5-minute URL
    breaks seeking in a long video: the signature is checked when each request starts), with
    one access row (reason `case_video_play`). Another kind of file is a 404."""
    row = _file_of(request, code, object_id, kind=TREATMENT_VIDEO)
    return _redirect(request, row, service.PLAY_REASON, play=True)

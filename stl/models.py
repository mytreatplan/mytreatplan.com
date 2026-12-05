"""The STL files of a work order (epic-case-lifecycle 10.9), written only by `stl.service`."""
import uuid

from django.db import models
from django.utils import timezone

from patients.models import WorkOrder


class CaseStlFile(models.Model):
    """One STL file of an in-house case.

    The primary key is the staff-facing object id: the presigned PUT names the key
    `quarantine/<id>`, which never holds a stored object (the object made at the staff
    "complete" has a new UUID and a server-side copy of the bytes); the row is made by the staff "start" and has no `stored_object` until the staff
    "complete" (the file is then `uploading`, and never listed or offered). The row goes
    with its work order (the erasure purge deletes the work orders first). `stored_object`
    is SET_NULL: the storage deletion task removes the object row. No patient data and no
    file name here (AD-23).

    Who did what is kept here, not on the object (whose `uploaded_by` stays null): the admin
    user's UUID and role at the start, and at the removal (`removed_at`: staff removed it;
    the row stays as the trace)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    work_order = models.ForeignKey(WorkOrder, on_delete=models.CASCADE,
                                   related_name='stl_files')
    stored_object = models.ForeignKey('storage.StoredObject', on_delete=models.SET_NULL,
                                      null=True, blank=True, related_name='+')
    size = models.BigIntegerField()
    content_type = models.CharField(max_length=255)
    started_at = models.DateTimeField(default=timezone.now)
    started_by_uuid = models.UUIDField(null=True, blank=True)
    started_by_role = models.CharField(max_length=40, blank=True, default='')
    # The download's extension (lowercase, no dot) the staff gave at the start, if any.
    extension = models.CharField(max_length=10, blank=True, default='')
    # When the staff "complete" linked the object (null while `uploading`: a row with
    # `attached_at` is never an upload, even if its object is gone), and by whom.
    attached_at = models.DateTimeField(null=True, blank=True)
    completed_by_uuid = models.UUIDField(null=True, blank=True)
    completed_by_role = models.CharField(max_length=40, blank=True, default='')
    # Set when the background step could not make the file's object (shown as `refused`).
    failed_at = models.DateTimeField(null=True, blank=True)
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_by_uuid = models.UUIDField(null=True, blank=True)
    removed_by_role = models.CharField(max_length=40, blank=True, default='')

    class Meta:
        ordering = ['started_at', 'id']

    def __str__(self):
        return f'STL file {self.pk}'


class CaseStlLink(models.Model):
    """The third-party download link of a work order's STL files (epic-clinical-ops 11.4, mytp_core
    0.61.0 `set_link`): one https link per work order, set by staff and shown to the doctor with the
    files once the case is approved. Written only by `stl.service.set_link`; clearing the link
    deletes the row. The link is checked in mytp_core and again there (https, at most 500
    characters, a host, no credentials). Never logged (AD-23). The row goes with its work order."""

    work_order = models.OneToOneField(WorkOrder, on_delete=models.CASCADE,
                                      related_name='stl_link', primary_key=True)
    url = models.CharField(max_length=500)
    set_at = models.DateTimeField(default=timezone.now)
    set_by_uuid = models.UUIDField(null=True, blank=True)
    set_by_role = models.CharField(max_length=40, blank=True, default='')

    def __str__(self):
        return f'STL link of {self.work_order_id}'

"""The files of a work order (epic-clinical-ops 11.14), written only by `case_files.service`."""
import uuid

from django.db import models
from django.utils import timezone

from accounts.crypto import EncryptedCharField
from patients.models import WorkOrder

NAME_MAX_LENGTH = 255
LABEL_MAX_LENGTH = 40
CASE_STUDY = 'case_study'
TREATMENT_VIDEO = 'treatment_video'
KINDS = (CASE_STUDY, TREATMENT_VIDEO)


class CaseFile(models.Model):
    """One file staff attached to a case (a case study; 11.15 adds videos with another
    `kind`), of any product category.

    As `stl.models.CaseStlFile`: the primary key is the staff-facing object id, the presigned
    PUT names `quarantine/<id>`, and the stored object has a new UUID and a copy of the bytes.
    The staff "complete" only marks the row (`attached_at`: `checking`); a background task
    (`case_files.tasks`) makes the copy and the object, or sets `failed_at`. The row goes with its work order; `stored_object` is
    SET_NULL. The original file name is kept here and on the object, field-encrypted, in the
    region only: never in a URL, a log line, an audit entry or the admin database (AD-23).

    Who did what is kept here (the admin user's UUID and role), not on the object, whose
    `uploaded_by` stays null."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    work_order = models.ForeignKey(WorkOrder, on_delete=models.CASCADE,
                                   related_name='case_files')
    kind = models.CharField(max_length=20, default=CASE_STUDY)
    stored_object = models.ForeignKey('storage.StoredObject', on_delete=models.SET_NULL,
                                      null=True, blank=True, related_name='+')
    size = models.BigIntegerField()
    content_type = models.CharField(max_length=255)
    original_name = EncryptedCharField(max_length=NAME_MAX_LENGTH, blank=True)
    # The label of a treatment video ("Plan #1", 1 to 40 characters; blank for a case study).
    # Field-encrypted and in the region only, like the name: it may name the patient.
    label = EncryptedCharField(max_length=LABEL_MAX_LENGTH, blank=True, default='')
    started_at = models.DateTimeField(default=timezone.now)
    started_by_uuid = models.UUIDField(null=True, blank=True)
    started_by_role = models.CharField(max_length=40, blank=True, default='')
    # When the staff "complete" linked the object (null while `uploading`), and by whom.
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
        return f'Case file {self.pk}'

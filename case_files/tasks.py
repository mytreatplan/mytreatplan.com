"""The background step of a case file's completion (epic-clinical-ops 11.14)."""
from django.tasks import task


@task
def finish_case_file_task(row_id):
    """Copy the uploaded bytes to the file's own object, link it and queue its virus scan
    (`case_files.service.finish`). Returns 'linked', 'skipped' or 'refused'. Safe to run
    again: a linked, removed or refused file is left as it is."""
    from . import service
    return service.finish(row_id)

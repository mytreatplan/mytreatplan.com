"""The background step of an STL file's completion (epic-clinical-ops 11.4)."""
from django.tasks import task


@task
def finish_stl_task(row_id):
    """Copy the uploaded bytes to the file's own object, link it and queue its virus scan
    (`stl.service.finish`). Returns 'linked', 'skipped' or 'refused'. Safe to run again: a
    linked, removed or refused file is left as it is."""
    from . import service
    return service.finish(row_id)

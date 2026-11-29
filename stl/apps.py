from django.apps import AppConfig


class StlConfig(AppConfig):
    """The STL files of an in-house case (epic-case-lifecycle 10.9, L8): the `case_stl`
    storage purpose, the staff upload of the files (over the signed remote resource
    `case_stl`, straight to the bucket), and the patient file's STL section, which shows the
    clean files to the patient's doctor once the case is approved."""

    default_auto_field = 'django.db.models.BigAutoField'
    name = 'stl'
    verbose_name = 'Case STL files'

    def ready(self):
        from patients import slots

        from . import service, views
        service.register()
        slots.register(slots.CASE_ACTIONS, 'case_stl', 'stl/_case_stl.html',
                       views.slot_context)

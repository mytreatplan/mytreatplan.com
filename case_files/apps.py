from django.apps import AppConfig


class CaseFilesConfig(AppConfig):
    """The files staff attach to a case (epic-clinical-ops 11.14: case study files; 11.15
    adds treatment videos under another `kind`): the `case_file` storage purpose, the staff
    upload over the signed remote resource `case_file` (straight to the bucket), and the
    patient file's section, which shows the clean files to the patient's doctor."""

    default_auto_field = 'django.db.models.BigAutoField'
    name = 'case_files'
    verbose_name = 'Case files'

    def ready(self):
        from patients import slots

        from . import service, views
        service.register()
        slots.register(slots.CASE_ACTIONS, 'case_files', 'case_files/_case_files.html',
                       views.slot_context)

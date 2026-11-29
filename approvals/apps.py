from django.apps import AppConfig


class ApprovalsConfig(AppConfig):
    """The doctor's approval of a case (epic-case-lifecycle 10.8, L7, L3): the "Approve the
    case" entry of the patient file's case-actions slot, its confirmation and the doctor's
    move `approve` to the final stage `approved`. No models."""

    default_auto_field = 'django.db.models.BigAutoField'
    name = 'approvals'
    verbose_name = 'Case approval'

    def ready(self):
        from patients import slots

        from . import views
        slots.register(slots.CASE_ACTIONS, 'case_approval', 'approvals/_case_approval.html',
                       views.slot_context)

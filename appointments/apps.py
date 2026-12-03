from django.apps import AppConfig


class AppointmentsConfig(AppConfig):
    """The appointments recorded on a case (epic-appointments 12.1): the `Appointment` rows,
    staff recording one over the signed remote resource `appointment` (integration.appointments),
    and the patient file's appointments slot, which shows them to the case's doctor from
    Assigned through Approved."""

    default_auto_field = 'django.db.models.BigAutoField'
    name = 'appointments'
    verbose_name = 'Appointments'

    def ready(self):
        from patients import slots

        from . import views
        slots.register(slots.APPOINTMENTS, 'appointments', 'appointments/_appointments.html',
                       views.slot_context)

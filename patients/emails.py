"""The email to a doctor whose patient the clinical team created in their account (epic-clinical-ops
11.7, user decision 2026-12-02): plain text in the doctor's language, the patient code only (AD-23: no
name or reference in an email) and the link to the patient. `integration.
doctor_patients.update` queues `patients.tasks.send_patient_created` after commit; the task sends
it once per patient. No `notifications.Message` row (that model is tied to a work order or an
order)."""
from django.conf import settings
from django.core.mail import EmailMessage
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import translation

from invoices import pdf

TEMPLATE = 'patients/email/patient_created'


def build_patient_created(patient):
    """The email of `patient` (a `Patient` of a doctor) created by the clinical team."""
    user = patient.doctor
    language = pdf.language_of(user)
    with translation.override(language):
        context = {
            'code': patient.code,
            'patient_url': f"{settings.SITE_URL}{reverse('patient', args=[patient.code])}",
        }
        subject = ''.join(render_to_string(f'{TEMPLATE}_subject.txt', context).splitlines())
        body = render_to_string(f'{TEMPLATE}.txt', context)
    return EmailMessage(subject.strip(), body, to=[user.email])

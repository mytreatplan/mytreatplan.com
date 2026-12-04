"""Routed at /api/v1/ by mytreatplan/urls.py, outside the language prefixes."""
from django.urls import path

from . import views

urlpatterns = [
    path('ping', views.ping, name='interface_ping'),
    path('config/nudge', views.config_nudge, name='interface_config_nudge'),
    path('clients/resync', views.clients_resync, name='interface_clients_resync'),
    path('contact-messages/resync', views.contact_messages_resync,
         name='interface_contact_messages_resync'),
    path('remote/sample-record', views.remote_sample_record,
         name='interface_remote_sample_record'),
    path('remote/pending-transfers', views.remote_pending_transfers,
         name='interface_remote_pending_transfers'),
    path('remote/sale-orders', views.remote_sale_orders,
         name='interface_remote_sale_orders'),
    path('remote/work-orders', views.remote_work_orders,
         name='interface_remote_work_orders'),
    path('remote/case-records', views.remote_case_records,
         name='interface_remote_case_records'),
    path('remote/case-stl', views.remote_case_stl, name='interface_remote_case_stl'),
    path('remote/case-files', views.remote_case_files, name='interface_remote_case_files'),
    path('remote/appointments', views.remote_appointments,
         name='interface_remote_appointments'),
    path('remote/patients', views.remote_patients, name='interface_remote_patients'),
    path('remote/patients/search', views.remote_patients_search,
         name='interface_remote_patients_search'),
    path('remote/subscriptions', views.remote_subscriptions,
         name='interface_remote_subscriptions'),
    path('remote/doctor-patients', views.remote_doctor_patients,
         name='interface_remote_doctor_patients'),
    path('remote/patient-work-orders', views.remote_patient_work_orders,
         name='interface_remote_patient_work_orders'),
    path('remote/maker-logins', views.remote_maker_logins,
         name='interface_remote_maker_logins'),
]

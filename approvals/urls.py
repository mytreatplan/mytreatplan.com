from django.urls import path

from . import views

# Under the patient file's prefix (accounts.page_records PORTAL_PREFIXES: 'patients/'); the
# patient code is the only thing a URL carries.
urlpatterns = [
    path('patients/<str:code>/approve/', views.approve, name='case_approve'),
]

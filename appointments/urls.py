from django.urls import path

from . import booking

# Under the patient file's prefix (accounts.page_records PORTAL_PREFIXES: 'patients/'); the
# patient code is the only thing a URL carries.
urlpatterns = [
    path('patients/<str:code>/book/', booking.book, name='case_book'),
]

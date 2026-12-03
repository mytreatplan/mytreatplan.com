from django.urls import path

from . import views

# Under the patient file's prefix (accounts.page_records PORTAL_PREFIXES: 'patients/'); the
# patient code and the object's UUID are the only things a URL carries.
urlpatterns = [
    path('patients/<str:code>/files/<uuid:object_id>/', views.download,
         name='case_file_download'),
    path('patients/<str:code>/files/<uuid:object_id>/play/', views.play,
         name='case_video_play'),
]

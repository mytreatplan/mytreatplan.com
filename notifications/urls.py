from django.urls import path

from . import callbacks

# Twilio's SMS delivery status callbacks (10.13): public, signed by Twilio, outside the
# language prefixes (included from mytreatplan.urls with the site's own routes).
notification_urlpatterns = [
    path('notifications/twilio/status/<uuid:message_id>/', callbacks.sms_status,
         name='twilio_sms_status'),
]

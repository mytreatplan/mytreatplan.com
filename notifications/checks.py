"""The notifications app's system checks, registered from NotificationsConfig.ready()."""
from django.conf import settings
from django.core.checks import Error, register
from django.utils.module_loading import import_string

from .sms import CREDENTIAL_SETTINGS, TWILIO_SENDER

TWILIO_SMS_SETTINGS_MISSING = 'notifications.E001'
SMS_SENDER_NOT_IMPORTABLE = 'notifications.E002'


@register('notifications')
def check_twilio_sms_settings(app_configs, **kwargs):
    """Fail every `check` (and `migrate`) while the Twilio SMS sender is selected and one of
    its settings is empty. Names the settings only, never a value."""
    if getattr(settings, 'SMS_SENDER', '') != TWILIO_SENDER:
        return []
    missing = [name for name in CREDENTIAL_SETTINGS
               if not str(getattr(settings, name, '') or '').strip()]
    if not missing:
        return []
    return [Error(
        f"The Twilio SMS sender is selected but {', '.join(missing)} "
        f"{'is' if len(missing) == 1 else 'are'} empty: no SMS fallback can be sent.",
        hint='Type the Twilio settings into settings.env on the server '
             '(deploy/README.md, "Twilio Messaging sender").',
        id=TWILIO_SMS_SETTINGS_MISSING,
    )]


@register('notifications')
def check_sms_sender_importable(app_configs, **kwargs):
    """Fail every `check` (and `migrate`) while `SMS_SENDER` cannot be imported. Names the
    setting only, never its value."""
    try:
        sender = import_string(getattr(settings, 'SMS_SENDER', ''))
    except Exception:  # noqa: BLE001 - any failure to import is this error; never shown
        sender = None
    if not isinstance(sender, type):
        return [Error(
            'SMS_SENDER cannot be imported: no SMS fallback can be sent.',
            hint='Set SMS_SENDER to a sender class path in settings.env on the server '
                 '(deploy/README.md, "Twilio Messaging sender").',
            id=SMS_SENDER_NOT_IMPORTABLE,
        )]
    return []

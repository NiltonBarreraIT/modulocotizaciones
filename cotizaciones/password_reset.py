import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from flask import current_app


class MailDeliveryError(RuntimeError):
    """The password recovery email could not be accepted by Microsoft Graph."""


def _mail_settings():
    settings = {
        "client_id": current_app.config.get("MAIL_MICROSOFT_CLIENT_ID", "").strip(),
        "client_secret": current_app.config.get(
            "MAIL_MICROSOFT_CLIENT_SECRET", ""
        ).strip(),
        "tenant_id": current_app.config.get("MAIL_MICROSOFT_TENANT_ID", "").strip(),
        "sender": current_app.config.get("MAIL_SENDER_ADDRESS", "").strip(),
    }
    if not all(settings.values()):
        raise MailDeliveryError("La configuración de correo está incompleta")
    return settings


def _graph_access_token(settings):
    body = urlencode(
        {
            "client_id": settings["client_id"],
            "client_secret": settings["client_secret"],
            "scope": "https://graph.microsoft.com/.default",
            "grant_type": "client_credentials",
        }
    ).encode()
    request = Request(
        "https://login.microsoftonline.com/"
        f"{quote(settings['tenant_id'], safe='')}/oauth2/v2.0/token",
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            payload = json.loads(response.read())
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as error:
        raise MailDeliveryError("Microsoft no emitió el token de correo") from error
    access_token = payload.get("access_token")
    if not access_token:
        raise MailDeliveryError("Microsoft no devolvió un token de correo")
    return access_token


def send_password_reset_email(recipient, reset_url, expiry_minutes):
    settings = _mail_settings()
    access_token = _graph_access_token(settings)
    message = {
        "message": {
            "subject": "Restablecer contraseña del Portal de Cotizaciones ITS",
            "body": {
                "contentType": "Text",
                "content": (
                    "Se solicitó restablecer la contraseña de su cuenta en el "
                    "Portal de Cotizaciones ITS.\n\n"
                    f"Abra este enlace dentro de los próximos {expiry_minutes} "
                    f"minutos:\n{reset_url}\n\n"
                    "El enlace funciona una sola vez. Si no realizó esta solicitud, "
                    "puede ignorar este mensaje."
                ),
            },
            "toRecipients": [{"emailAddress": {"address": recipient}}],
        },
        "saveToSentItems": True,
    }
    request = Request(
        "https://graph.microsoft.com/v1.0/users/"
        f"{quote(settings['sender'], safe='')}/sendMail",
        data=json.dumps(message).encode(),
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            if response.status != 202:
                raise MailDeliveryError("Microsoft no aceptó el correo")
    except MailDeliveryError:
        raise
    except (HTTPError, URLError, TimeoutError) as error:
        raise MailDeliveryError("No se pudo entregar el correo a Microsoft") from error

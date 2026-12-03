import secrets

from flask import current_app, g
from werkzeug.exceptions import HTTPException, InternalServerError

UNEXPECTED_ERROR_MESSAGE = "Ocurrió un error inesperado. Intente nuevamente."
DEFAULT_HTTP_MESSAGES = {
    400: "La solicitud no es válida o está incompleta.",
    403: "No tiene permisos para acceder a este recurso.",
    404: (
        "No se encontró la página solicitada. "
        "Verifique la dirección e intente nuevamente."
    ),
    405: "El método utilizado no está permitido para este recurso.",
    409: "La solicitud entra en conflicto con el estado actual del recurso.",
    413: "El archivo enviado excede el tamaño permitido.",
    429: (
        "Se realizaron demasiadas solicitudes. "
        "Intente nuevamente más tarde."
    ),
    500: "Ocurrió un error interno en el servidor.",
    503: (
        "El servicio no está disponible temporalmente. "
        "Intente nuevamente más tarde."
    ),
}


def _render_error_page(*, status_code, message, incident_id=None):
    template = current_app.jinja_env.get_or_select_template("error.html")
    return template.render(
        status_code=status_code,
        message=message,
        incident_id=incident_id,
    )


def register_error_handlers(app):
    def log_exception(exc_info):
        incident_id = secrets.token_hex(8)
        g.error_incident_id = incident_id
        app.logger.error(
            "Error inesperado. Referencia: %s",
            incident_id,
            exc_info=exc_info,
        )

    app.log_exception = log_exception

    @app.errorhandler(HTTPException)
    def handle_http_error(error):
        response = error.get_response()
        incident_id = None
        message = error.description
        if error.description == getattr(type(error), "description", None):
            message = DEFAULT_HTTP_MESSAGES.get(error.code, error.description)
        if (
            isinstance(error, InternalServerError)
            and error.original_exception is not None
        ):
            incident_id = getattr(g, "error_incident_id", None)
            if incident_id is None:
                incident_id = secrets.token_hex(8)
                original = error.original_exception
                current_app.logger.error(
                    "Error inesperado. Referencia: %s",
                    incident_id,
                    exc_info=(type(original), original, original.__traceback__),
                )
            message = UNEXPECTED_ERROR_MESSAGE
        response.set_data(
            _render_error_page(
                status_code=error.code,
                message=message,
                incident_id=incident_id,
            )
        )
        response.content_type = "text/html; charset=utf-8"
        return response

    @app.errorhandler(Exception)
    def handle_unexpected_error(error):
        incident_id = secrets.token_hex(8)
        current_app.logger.exception(
            "Error inesperado. Referencia: %s",
            incident_id,
            exc_info=error,
        )
        return (
            _render_error_page(
                status_code=500,
                message=UNEXPECTED_ERROR_MESSAGE,
                incident_id=incident_id,
            ),
            500,
        )

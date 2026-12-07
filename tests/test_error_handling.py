import re
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from flask import Flask, abort, request
from werkzeug.exceptions import InternalServerError, TooManyRequests

from cotizaciones.attachments import remove_attachment, store_attachment
from cotizaciones.errors import register_error_handlers

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ErrorHandlingTests(unittest.TestCase):
    def make_app(self):
        app = Flask(
            "error-handling-tests",
            template_folder=str(PROJECT_ROOT / "templates"),
        )
        app.config.update(SECRET_KEY="test-secret", TESTING=False)
        register_error_handlers(app)
        return app

    def test_expected_http_error_keeps_status_description_and_headers(self):
        app = self.make_app()

        @app.get("/limited")
        def limited():
            raise TooManyRequests(
                description="Espere antes de volver a intentar.",
                retry_after=120,
            )

        response = app.test_client().get("/limited")

        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers["Retry-After"], "120")
        self.assertIn("its-solutions-logo.png", response.text)
        self.assertIn("Portal Gestión de Cotización", response.text)
        self.assertIn("Espere antes de volver a intentar.", response.text)
        self.assertIn("429", response.text)

    def test_default_http_error_descriptions_are_localized_to_spanish(self):
        app = self.make_app()

        @app.get("/default-error/<int:status_code>")
        def default_error(status_code):
            abort(status_code)

        expected_messages = {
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
                "Se realizaron demasiadas solicitudes. Intente nuevamente más tarde."
            ),
            500: "Ocurrió un error interno en el servidor.",
            503: (
                "El servicio no está disponible temporalmente. "
                "Intente nuevamente más tarde."
            ),
        }

        client = app.test_client()
        for status_code, message in expected_messages.items():
            with self.subTest(status_code=status_code):
                response = client.get(f"/default-error/{status_code}")
                self.assertEqual(response.status_code, status_code)
                self.assertIn(message, response.text)

    def test_explicit_internal_http_error_keeps_safe_description(self):
        app = self.make_app()

        @app.get("/safe-internal-error")
        def safe_internal_error():
            raise InternalServerError(
                description="No se encontró el formato oficial.",
            )

        response = app.test_client().get("/safe-internal-error")

        self.assertEqual(response.status_code, 500)
        self.assertIn("No se encontró el formato oficial.", response.text)
        self.assertNotIn("Referencia:", response.text)

    def test_unexpected_error_returns_safe_incident_id_and_logs_traceback(self):
        app = self.make_app()

        @app.get("/unexpected")
        def unexpected():
            raise RuntimeError("detalle interno secreto")

        with self.assertLogs(app.logger, level="ERROR") as captured:
            response = app.test_client().get("/unexpected")

        match = re.search(r"Referencia: ([0-9a-f]{16})", response.text)
        self.assertEqual(response.status_code, 500)
        self.assertIsNotNone(match)
        self.assertNotIn("detalle interno secreto", response.text)
        self.assertIn("Ocurrió un error inesperado", response.text)
        self.assertIn(match.group(1), "\n".join(captured.output))
        self.assertIn(
            "RuntimeError: detalle interno secreto",
            "\n".join(captured.output),
        )

    def test_unexpected_error_page_does_not_run_application_context_processor(self):
        app = self.make_app()

        @app.context_processor
        def broken_context_processor():
            raise AssertionError("el context processor no debe ejecutarse")

        @app.get("/database-failure")
        def database_failure():
            raise RuntimeError("base de datos no disponible")

        with self.assertLogs(app.logger, level="ERROR"):
            response = app.test_client().get("/database-failure")

        self.assertEqual(response.status_code, 500)
        self.assertIn("Ocurrió un error inesperado", response.text)
        self.assertNotIn("context processor", response.text)

    def test_response_finalization_error_uses_same_incident_id_in_page_and_log(self):
        app = self.make_app()

        @app.get("/invalid-response")
        def invalid_response():
            return None

        with self.assertLogs(app.logger, level="ERROR") as captured:
            response = app.test_client().get("/invalid-response")

        match = re.search(r"Referencia: ([0-9a-f]{16})", response.text)
        logs = "\n".join(captured.output)
        self.assertEqual(response.status_code, 500)
        self.assertIsNotNone(match)
        self.assertIn("Ocurrió un error inesperado", response.text)
        self.assertIn(match.group(1), logs)
        self.assertIn("did not return a valid response", logs)

    def test_remove_attachment_reports_success(self):
        app = self.make_app()
        with tempfile.TemporaryDirectory() as temporary:
            app.config["UPLOAD_FOLDER"] = temporary
            target = Path(temporary) / "stored.pdf"
            target.write_bytes(b"content")

            with app.app_context():
                removed = remove_attachment({"stored_name": "stored.pdf"})

            self.assertTrue(removed)
            self.assertFalse(target.exists())

    def test_remove_attachment_logs_oserror_and_does_not_raise(self):
        app = self.make_app()
        app.config["UPLOAD_FOLDER"] = "unused"

        with (
            app.app_context(),
            patch.object(Path, "unlink", side_effect=OSError("archivo bloqueado")),
            self.assertLogs(app.logger, level="WARNING") as captured,
        ):
            removed = remove_attachment({"stored_name": "stored.pdf"})

        self.assertFalse(removed)
        self.assertIn("stored.pdf", "\n".join(captured.output))
        self.assertIn("archivo bloqueado", "\n".join(captured.output))

    def test_cleanup_failure_does_not_mask_original_exception(self):
        app = self.make_app()
        app.config["UPLOAD_FOLDER"] = "unused"

        with (
            app.app_context(),
            patch.object(Path, "unlink", side_effect=OSError("archivo bloqueado")),
            self.assertLogs(app.logger, level="WARNING"),
        ):
            try:
                try:
                    raise RuntimeError("falló la transacción")
                except RuntimeError:
                    remove_attachment({"stored_name": "stored.pdf"})
                    raise
            except RuntimeError as error:
                caught = error

        self.assertEqual(str(caught), "falló la transacción")

    def test_rejected_attachment_keeps_413_when_cleanup_fails(self):
        app = self.make_app()
        app.config["ATTACHMENT_MAX_BYTES"] = 10

        @app.post("/upload")
        def upload():
            store_attachment(request.files.get("file"), required=True)
            return "ok"

        with tempfile.TemporaryDirectory() as temporary:
            app.config["UPLOAD_FOLDER"] = temporary
            with (
                patch.object(
                    Path,
                    "unlink",
                    side_effect=OSError("archivo bloqueado"),
                ),
                self.assertLogs(app.logger, level="WARNING") as captured,
            ):
                response = app.test_client().post(
                    "/upload",
                    data={"file": (BytesIO(b""), "empty.pdf")},
                    content_type="multipart/form-data",
                )

        self.assertEqual(response.status_code, 413)
        self.assertIn("vacío o excede", response.text)
        self.assertIn("archivo bloqueado", "\n".join(captured.output))


if __name__ == "__main__":
    unittest.main()

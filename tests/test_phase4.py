import json
import os
import tempfile
import unittest
from io import BytesIO

from werkzeug.security import generate_password_hash

from cotizaciones import create_app
from cotizaciones.db import connection
from cotizaciones.deadlines import local_today


class PhaseFourTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.upload_folder = os.path.join(cls.tmp.name, "attachments")
        cls.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": os.path.join(cls.tmp.name, "test.db"),
                "UPLOAD_FOLDER": cls.upload_folder,
                "ADMIN_PASSWORD": "AdminPassword123!",
                "SECRET_KEY": "phase-four-test-secret",
            }
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        with self.app.app_context(), connection() as database:
            database.execute("DELETE FROM audit")
            database.execute("DELETE FROM quotes")
            database.execute("DELETE FROM login_attempts")
            database.execute("DELETE FROM users WHERE role!='admin'")
            database.execute(
                "INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                (
                    "vendedor1",
                    generate_password_hash("UserPassword123!"),
                    "usuario",
                ),
            )
            database.execute(
                "INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                (
                    "vendedor2",
                    generate_password_hash("UserPassword123!"),
                    "usuario",
                ),
            )
        if os.path.isdir(self.upload_folder):
            for filename in os.listdir(self.upload_folder):
                os.unlink(os.path.join(self.upload_folder, filename))

    def login(self, username="vendedor1"):
        client = self.app.test_client()
        client.get("/login")
        with client.session_transaction() as current_session:
            token = current_session["csrf"]
        response = client.post(
            "/login",
            data={
                "csrf": token,
                "username": username,
                "password": "UserPassword123!",
            },
        )
        self.assertEqual(response.status_code, 302)
        with client.session_transaction() as current_session:
            return client, current_session["csrf"]

    def test_seller_reviews_draft_and_can_withdraw_before_assignment(self):
        seller, csrf = self.login()
        with self.app.app_context(), connection() as database:
            database.execute(
                """INSERT INTO quote_estimators(user_id)
                SELECT id FROM users WHERE username='vendedor2'"""
            )
        estimator, estimator_csrf = self.login("vendedor2")
        self.assertIn('name="intent" value="review"', seller.get("/new").text)
        created = seller.post(
            "/new",
            data={
                "csrf": csrf,
                "intent": "review",
                "cliente": "Cliente revisión previa",
                "descripcion": "Requerimiento preliminar",
                "tipo_cotizacion": "Comercial",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "contacto@cliente.cl",
            },
        )
        self.assertEqual(created.status_code, 302)
        url = created.headers["Location"]
        quote_id = int(url.rsplit("/", 1)[-1])
        self.assertIn("Confirmar y enviar a cotización", seller.get(url).text)
        self.assertNotIn("Cliente revisión previa", estimator.get("/").text)
        self.assertEqual(estimator.get(url).status_code, 403)
        self.assertEqual(
            estimator.post(f"{url}/take", data={"csrf": estimator_csrf}).status_code,
            409,
        )
        edited = seller.post(
            f"{url}/edit",
            data={
                "csrf": csrf,
                "version": 1,
                "cliente": "Cliente revisión previa",
                "descripcion": "Requerimiento corregido",
                "tipo_cotizacion": "Comercial",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "contacto@cliente.cl",
            },
        )
        self.assertEqual(edited.status_code, 302)
        self.assertEqual(
            seller.post(
                f"{url}/submission",
                data={"csrf": csrf, "version": 1, "action": "submit"},
            ).status_code,
            409,
        )
        attached = seller.post(
            f"{url}/attachments",
            data={"csrf": csrf, "file": (BytesIO(b"archivo"), "referencia.pdf")},
        )
        self.assertEqual(attached.status_code, 302)
        with self.app.app_context(), connection() as database:
            attachment_id = database.execute(
                "SELECT id FROM quote_attachments WHERE quote_id=?", (quote_id,)
            ).fetchone()[0]
            database.execute(
                "UPDATE quotes SET created_at=? WHERE id=?",
                ("2020-01-01T00:00:00+00:00", quote_id),
            )
        self.assertIn("referencia.pdf", seller.get(url).text)
        self.assertEqual(
            seller.post(
                f"{url}/attachments/{attachment_id}/remove", data={"csrf": csrf}
            ).status_code,
            302,
        )
        self.assertNotIn("referencia.pdf", seller.get(url).text)
        for version, action in ((4, "submit"), (5, "withdraw"), (6, "submit")):
            response = seller.post(
                f"{url}/submission",
                data={"csrf": csrf, "version": version, "action": action},
            )
            self.assertEqual(response.status_code, 302)
            if action == "withdraw":
                self.assertEqual(estimator.get(url).status_code, 403)
            else:
                detail = estimator.get(url)
                self.assertEqual(detail.status_code, 200)
                self.assertIn("Requerimiento corregido", detail.text)
                self.assertNotIn("Pendiente de tomar fuera de plazo", detail.text)
        self.assertEqual(
            estimator.post(f"{url}/take", data={"csrf": estimator_csrf}).status_code,
            302,
        )
        self.assertEqual(
            seller.post(
                f"{url}/submission",
                data={"csrf": csrf, "version": 7, "action": "withdraw"},
            ).status_code,
            403,
        )
        self.assertNotIn("Volver a borrador", seller.get(url).text)
        self.assertIn("Volver a borrador", estimator.get(url).text)
        returned = estimator.post(
            f"{url}/submission",
            data={"csrf": estimator_csrf, "version": 7, "action": "withdraw"},
        )
        self.assertEqual(returned.status_code, 302)
        self.assertEqual(estimator.get(url).status_code, 403)
        self.assertIn("Confirmar y enviar a cotización", seller.get(url).text)
        self.assertIn("Requerimiento corregido", seller.get(url).text)
        self.assertEqual(
            seller.post(
                f"{url}/submission",
                data={"csrf": csrf, "version": 8, "action": "submit"},
            ).status_code,
            302,
        )
        self.assertEqual(
            estimator.post(f"{url}/take", data={"csrf": estimator_csrf}).status_code,
            302,
        )
        general = estimator.post(
            f"{url}/edit",
            data={
                "csrf": estimator_csrf,
                "version": 9,
                "cliente": "Cliente revisión previa",
                "descripcion": "Datos generales completados por el cotizador",
                "tipo_cotizacion": "Comercial",
            },
        )
        self.assertEqual(general.status_code, 302)
        self.assertNotIn("Volver a borrador", estimator.get(url).text)
        self.assertEqual(
            estimator.post(
                f"{url}/submission",
                data={"csrf": estimator_csrf, "version": 10, "action": "withdraw"},
            ).status_code,
            403,
        )

    def test_simplified_request_uses_authenticated_seller_and_initial_attachment(self):
        client, token = self.login()
        dashboard = client.get("/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(
            '<a class="btn" href="/new">Nueva solicitud</a>',
            dashboard.get_data(as_text=True),
        )
        form_response = client.get("/new")
        self.assertEqual(form_response.status_code, 200)
        form = form_response.get_data(as_text=True)
        self.assertIn("Nueva solicitud de cotización", form)
        self.assertIn("Requerimiento o comentarios", form)
        self.assertIn('name="client_contact_name"', form)
        self.assertIn('name="client_email"', form)
        self.assertIn('name="client_phone"', form)
        self.assertNotIn("Monto CLP", form)
        self.assertIn("data-platform-revision-url", form)
        initial_revision = client.get("/live/revision").get_json()["revision"]

        response = client.post(
            "/new",
            data={
                "csrf": token,
                "solicitud": "2026-11-17",
                "vendedor": "usuario-manipulado",
                "cliente": "Cliente fase 4",
                "descripcion": "Preparar una propuesta técnica y comercial.",
                "tipo_cotizacion": "Técnica-Comercial",
                "client_contact_name": "Camila Cliente",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "contacto.fase4@cliente.cl",
                "client_phone": "+56 9 1234 5678",
                "file": (BytesIO(b"documento de respaldo"), "antecedentes.docx"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 302)
        quote_id = int(response.headers["Location"].rsplit("/", 1)[-1])
        current_revision = client.get("/live/revision").get_json()["revision"]
        self.assertGreater(current_revision, initial_revision)

        with self.app.app_context(), connection() as database:
            quote = database.execute(
                "SELECT * FROM quotes WHERE id=?", (quote_id,)
            ).fetchone()
            attachment = database.execute(
                "SELECT original_name FROM quote_attachments WHERE quote_id=?",
                (quote_id,),
            ).fetchone()
            event = database.execute(
                "SELECT action FROM audit WHERE quote_id=? ORDER BY id LIMIT 1",
                (quote_id,),
            ).fetchone()

        data = json.loads(quote["data"])
        self.assertTrue(quote["number"].startswith("ITS-SOL-"))
        self.assertEqual(quote["request_status"], "pendiente_asignacion")
        self.assertEqual(data["vendedor"], "vendedor1")
        with self.app.app_context():
            expected_request_date = local_today().isoformat()
        self.assertEqual(data["solicitud"], expected_request_date)
        self.assertEqual(data["estado"], "")
        self.assertEqual(data["tipo_cotizacion"], "Técnica-Comercial")
        self.assertEqual(quote["client_contact_name"], "Camila Cliente")
        self.assertEqual(quote["client_email"], "contacto.fase4@cliente.cl")
        self.assertEqual(quote["client_phone"], "+56 9 1234 5678")
        self.assertEqual(attachment["original_name"], "antecedentes.docx")
        self.assertEqual(event["action"], "crear_solicitud")

        detail = client.get(response.headers["Location"]).get_data(as_text=True)
        self.assertIn("Pendiente de asignación", detail)
        self.assertIn("Edición bloqueada", detail)
        self.assertIn("antecedentes.docx", detail)
        self.assertIn("Camila Cliente", detail)
        self.assertIn("contacto.fase4@cliente.cl", detail)
        self.assertIn("+56 9 1234 5678", detail)
        self.assertIn("Tipo de cotización", detail)
        self.assertIn("Técnica-Comercial", detail)
        self.assertIn("creó la solicitud", detail)
        self.assertNotIn("crear_solicitud", detail)
        listing = client.get("/?request_status=pendiente_asignacion").get_data(
            as_text=True
        )
        self.assertIn("Cliente fase 4", listing)

    def test_client_email_is_required_and_validated_by_server(self):
        client, token = self.login()
        base = {
            "csrf": token,
            "cliente": "Cliente contacto",
            "descripcion": "Solicitud con datos de contacto",
            "client_contact_name": "Contacto Cliente",
            "client_contact_position": "Ingeniero de proyectos",
        }

        missing_name = client.post(
            "/new",
            data={
                "csrf": token,
                "cliente": "Cliente contacto",
                "descripcion": "Solicitud sin nombre de contacto",
                "client_email": "contacto@cliente.cl",
            },
        )
        missing = client.post("/new", data=base)
        invalid = client.post("/new", data=base | {"client_email": "correo-invalido"})

        self.assertEqual(missing_name.status_code, 400)
        self.assertEqual(missing.status_code, 400)
        self.assertEqual(invalid.status_code, 400)
        with self.app.app_context(), connection() as database:
            count = database.execute("SELECT count(*) FROM quotes").fetchone()[0]
        self.assertEqual(count, 0)

    def test_invalid_initial_attachment_does_not_create_request(self):
        client, token = self.login()
        response = client.post(
            "/new",
            data={
                "csrf": token,
                "cliente": "Cliente inválido",
                "descripcion": "Solicitud con adjunto no permitido",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "contacto@cliente.cl",
                "file": (BytesIO(b"contenido"), "archivo.exe"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 400)
        with self.app.app_context(), connection() as database:
            count = database.execute("SELECT count(*) FROM quotes").fetchone()[0]
        self.assertEqual(count, 0)

    def test_request_accepts_up_to_five_initial_attachments(self):
        client, token = self.login()
        response = client.post(
            "/new",
            data={
                "csrf": token,
                "cliente": "Cliente con respaldos",
                "descripcion": "Solicitud con cinco archivos iniciales",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "contacto@cliente.cl",
                "files": [
                    (BytesIO(f"archivo {index}".encode()), f"respaldo-{index}.pdf")
                    for index in range(1, 6)
                ],
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 302)
        quote_id = int(response.headers["Location"].rsplit("/", 1)[-1])
        with self.app.app_context(), connection() as database:
            attachments = database.execute(
                "SELECT original_name FROM quote_attachments "
                "WHERE quote_id=? ORDER BY id",
                (quote_id,),
            ).fetchall()
        self.assertEqual(
            [attachment["original_name"] for attachment in attachments],
            [f"respaldo-{index}.pdf" for index in range(1, 6)],
        )

    def test_request_rejects_more_than_five_initial_attachments(self):
        client, token = self.login()
        response = client.post(
            "/new",
            data={
                "csrf": token,
                "cliente": "Cliente exceso",
                "descripcion": "Solicitud con demasiados archivos",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "contacto@cliente.cl",
                "files": [
                    (BytesIO(f"archivo {index}".encode()), f"exceso-{index}.pdf")
                    for index in range(1, 7)
                ],
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 400)
        with self.app.app_context(), connection() as database:
            quote_count = database.execute("SELECT count(*) FROM quotes").fetchone()[0]
            attachment_count = database.execute(
                "SELECT count(*) FROM quote_attachments"
            ).fetchone()[0]
        self.assertEqual(quote_count, 0)
        self.assertEqual(attachment_count, 0)

    def test_seller_cannot_update_commercial_status(self):
        client, token = self.login()
        response = client.post(
            "/new",
            data={
                "csrf": token,
                "cliente": "Cliente seguimiento",
                "descripcion": "Solicitud que requiere seguimiento comercial",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "contacto@cliente.cl",
            },
        )
        quote_id = int(response.headers["Location"].rsplit("/", 1)[-1])

        blocked_before_delivery = client.post(
            f"/quote/{quote_id}/commercial-status",
            data={
                "csrf": token,
                "estado": "Postergada",
                "justificacion": "Aún no se entrega la oferta.",
            },
        )
        self.assertEqual(blocked_before_delivery.status_code, 403)
        with self.app.app_context(), connection() as database:
            saved = database.execute(
                "SELECT data FROM quotes WHERE id=?", (quote_id,)
            ).fetchone()
        self.assertEqual(json.loads(saved["data"])["estado"], "")


if __name__ == "__main__":
    unittest.main()

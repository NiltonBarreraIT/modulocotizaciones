import hashlib
import io
import json
import os
import tempfile
import unittest

from werkzeug.security import generate_password_hash

from cotizaciones import create_app
from cotizaciones.db import connection


class ClientContactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": os.path.join(cls.tmp.name, "contacts.db"),
                "ADMIN_PASSWORD": "AdminPassword123!",
                "SECRET_KEY": "contact-tests",
                "INTEGRATION_API_TOKEN": "integration-secret",
            }
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        with self.app.app_context(), connection() as database:
            database.execute("DELETE FROM integration_quote_requests")
            database.execute("DELETE FROM quotes")
            database.execute("DELETE FROM client_contacts")
            database.execute("DELETE FROM clients")
            self.client_id = database.execute(
                "INSERT INTO clients(name,tax_id,active,created_at,updated_at) "
                "VALUES(?, '', 1, '', '')",
                ("Minera Central",),
            ).lastrowid

    def login_admin(self):
        browser = self.app.test_client()
        browser.get("/login")
        with browser.session_transaction() as session:
            csrf = session["csrf"]
        browser.post(
            "/login",
            data={"csrf": csrf, "username": "admin", "password": "AdminPassword123!"},
        )
        with browser.session_transaction() as session:
            return browser, session["csrf"]

    def test_admin_registers_contact_on_client_record(self):
        browser, csrf = self.login_admin()
        response = browser.post(
            f"/clients/{self.client_id}/contacts",
            data={
                "csrf": csrf,
                "full_name": "Mario Ahumada",
                "position": "Ingeniero de Proyecto",
                "email": "mario@minera.cl",
                "phone": "+56 9 1234 5678",
            },
        )
        self.assertEqual(response.status_code, 302)
        page = browser.get(f"/clients/{self.client_id}/edit").get_data(as_text=True)
        self.assertIn("Mario Ahumada", page)
        self.assertIn("Ingeniero de Proyecto", page)

    def test_integration_authenticates_active_local_user_without_exposing_password(
        self,
    ):
        response = self.app.test_client().post(
            "/api/integration/v1/authenticate",
            headers={"Authorization": "Bearer integration-secret"},
            json={"email": "admin", "password": "AdminPassword123!"},
        )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["contractVersion"], "1.0")
        self.assertEqual(payload["email"], "admin")
        self.assertNotIn("password", payload)

        rejected = self.app.test_client().post(
            "/api/integration/v1/authenticate",
            headers={"Authorization": "Bearer integration-secret"},
            json={"email": "admin", "password": "incorrecta"},
        )
        self.assertEqual(rejected.status_code, 401)
        self.assertEqual(rejected.get_json()["code"], "invalid_credentials")

    def test_integration_changes_required_initial_password(self):
        with self.app.app_context(), connection() as database:
            database.execute(
                """UPDATE users SET email=?,password_hash=?,must_change_password=1
                WHERE username='admin'""",
                ("admin@example.test", generate_password_hash("Temporal123!")),
            )
        client = self.app.test_client()
        headers = {"Authorization": "Bearer integration-secret"}
        response = client.post(
            "/api/integration/v1/change-initial-password",
            headers=headers,
            json={
                "email": "admin@example.test",
                "currentPassword": "Temporal123!",
                "newPassword": "Definitiva123!",
                "confirmation": "Definitiva123!",
            },
        )
        self.assertEqual(response.status_code, 200)
        authenticated = client.post(
            "/api/integration/v1/authenticate",
            headers=headers,
            json={"email": "admin@example.test", "password": "Definitiva123!"},
        )
        self.assertEqual(authenticated.status_code, 200)
        with self.app.app_context(), connection() as database:
            database.execute(
                """UPDATE users SET email='',password_hash=?,must_change_password=0
                WHERE username='admin'""",
                (generate_password_hash("AdminPassword123!"),),
            )

    def test_integration_api_lists_and_creates_client_contacts(self):
        api = self.app.test_client()
        headers = {"Authorization": "Bearer integration-secret"}
        created = api.post(
            f"/api/integration/clients/{self.client_id}/contacts",
            headers=headers,
            json={
                "fullName": "María González",
                "position": "Abastecimiento",
                "email": "maria@minera.cl",
                "phone": "",
            },
        )
        self.assertEqual(created.status_code, 201)
        payload = created.get_json()
        self.assertEqual(payload["fullName"], "María González")
        listed = api.get(
            f"/api/integration/clients/{self.client_id}/contacts", headers=headers
        )
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.get_json()[0]["email"], "maria@minera.cl")
        self.assertEqual(
            api.get(f"/api/integration/clients/{self.client_id}/contacts").status_code,
            401,
        )

    def test_quote_request_reuses_contact_snapshot(self):
        browser, csrf = self.login_admin()
        with self.app.app_context(), connection() as database:
            contact_id = database.execute(
                """INSERT INTO client_contacts(
                client_id,full_name,position,email,phone,created_at,updated_at
                ) VALUES(?,?,?,?,?,'','')""",
                (
                    self.client_id,
                    "mARIO   aHUMADA",
                    "Ingeniero",
                    "mario@minera.cl",
                    "+56911111111",
                ),
            ).lastrowid
        form = browser.get("/new").get_data(as_text=True)
        self.assertIn('name="client_contact_id"', form)
        self.assertIn("mARIO   aHUMADA", form)
        response = browser.post(
            "/new",
            data={
                "csrf": csrf,
                "client_id": self.client_id,
                "client_contact_id": contact_id,
                "tipo_cotizacion": "",
                "descripcion": "Revisar suministro",
                "intent": "review",
            },
        )
        self.assertEqual(response.status_code, 302)
        with self.app.app_context(), connection() as database:
            quote = database.execute(
                "SELECT client_contact_name,client_email,client_phone FROM quotes"
            ).fetchone()
        self.assertEqual(quote["client_contact_name"], "Mario Ahumada")
        self.assertEqual(quote["client_email"], "mario@minera.cl")

    def test_abb_sheet_survives_request_draft_and_edit(self):
        browser, csrf = self.login_admin()
        page = browser.get("/new").get_data(as_text=True)
        self.assertIn('id="add-sheet"', page)
        self.assertIn('class="sheet-dialog"', page)
        sheets = [{"status": "Borrador", "answers": {"tag": "ABB-TEST-42"}}]
        fields = {
            "csrf": csrf,
            "client_id": self.client_id,
            "client_contact_name": "Juan Perez",
            "client_contact_position": "Compras",
            "client_email": "juan@example.org",
            "descripcion": "Solicitud de prueba",
            "abb_sheets": json.dumps(sheets),
        }
        response = browser.post("/new", data=fields | {"intent": "review"})
        self.assertEqual(response.status_code, 302)
        detail = response.location
        self.assertIn("ABB-TEST-42", browser.get(detail).get_data(as_text=True))
        with self.app.app_context(), connection() as database:
            quote = database.execute("SELECT id,version FROM quotes").fetchone()
        edit = f"/quote/{quote['id']}/edit"
        self.assertIn("ABB-TEST-42", browser.get(edit).get_data(as_text=True))
        sheets[0]["answers"]["tag"] = "ABB-EDIT-42"
        result = browser.post(
            edit,
            data=fields
            | {"version": quote["version"], "abb_sheets": json.dumps(sheets)},
        )
        self.assertEqual(result.status_code, 302)
        self.assertIn("ABB-EDIT-42", browser.get(detail).get_data(as_text=True))

    def test_quote_request_requires_position_and_normalizes_full_name(self):
        browser, csrf = self.login_admin()
        data = {
            "csrf": csrf,
            "client_id": self.client_id,
            "client_contact_name": "  jUAN   pÉREZ ",
            "client_email": "juan@minera.cl",
            "descripcion": "Revisar suministro",
            "intent": "review",
        }
        for position in ("", "   "):
            response = browser.post(
                "/new", data=data | {"client_contact_position": position}
            )
            self.assertEqual(response.status_code, 400)
            self.assertIn(
                "El cargo del contacto es obligatorio", response.get_data(as_text=True)
            )

        data["client_contact_position"] = "Ingeniero"
        response = browser.post("/new", data=data | {"client_contact_name": "Juan"})
        self.assertEqual(response.status_code, 400)
        response = browser.post("/new", data=data)
        self.assertEqual(response.status_code, 302)
        with self.app.app_context(), connection() as database:
            quote = database.execute(
                "SELECT client_contact_name FROM quotes"
            ).fetchone()
            contact = database.execute(
                "SELECT full_name,position FROM client_contacts"
            ).fetchone()
        self.assertEqual(quote["client_contact_name"], "Juan Pérez")
        self.assertEqual(contact["full_name"], "Juan Pérez")
        self.assertEqual(contact["position"], "Ingeniero")

    def test_integration_api_lists_master_clients(self):
        response = self.app.test_client().get(
            "/api/integration/clients",
            headers={"Authorization": "Bearer integration-secret"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json(),
            [
                {
                    "id": self.client_id,
                    "name": "Minera Central",
                    "taxId": "",
                    "isActive": True,
                }
            ],
        )
        filtered = self.app.test_client().get(
            "/api/integration/clients?sellerEmail=sin-cartera@it-solutions.cl",
            headers={"Authorization": "Bearer integration-secret"},
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.get_json(), [])

    def test_integration_api_lists_only_active_directory_users(self):
        with self.app.app_context(), connection() as database:
            active_id = database.execute(
                """INSERT INTO users(
                username,password_hash,role,first_name,last_name,email,phone,is_active
                ) VALUES(?,?,?,?,?,?,?,1)""",
                (
                    "assistant@its.cl",
                    "unused",
                    "usuario",
                    "Ana",
                    "Técnica",
                    "assistant@its.cl",
                    "+56911111111",
                ),
            ).lastrowid
            database.execute(
                """INSERT INTO users(
                username,password_hash,role,first_name,last_name,email,phone,is_active
                ) VALUES(?,?,?,?,?,?,?,0)""",
                (
                    "inactive@its.cl",
                    "unused",
                    "usuario",
                    "Usuario",
                    "Inactivo",
                    "inactive@its.cl",
                    "",
                ),
            )
        response = self.app.test_client().get(
            "/api/integration/users",
            headers={"Authorization": "Bearer integration-secret"},
        )
        self.assertEqual(response.status_code, 200)
        directory = response.get_json()
        assistant = next(item for item in directory if item["id"] == active_id)
        self.assertEqual(assistant["displayName"], "Ana Técnica")
        self.assertEqual(assistant["email"], "assistant@its.cl")
        self.assertFalse(any(item["email"] == "inactive@its.cl" for item in directory))
        self.assertEqual(
            self.app.test_client().get("/api/integration/users").status_code, 401
        )

    def test_integration_api_exports_custom_access_role_name(self):
        with self.app.app_context(), connection() as database:
            database.execute(
                "INSERT INTO system_roles(code,name,description,profile) "
                "VALUES(?,?,?,?)",
                ("rol_directorio_test", "Directorio", "Consulta global", "admin"),
            )
            user_id = database.execute(
                """INSERT INTO users(
                username,password_hash,role,first_name,last_name,email,phone,is_active,access_role
                ) VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    "director@its.cl",
                    "unused",
                    "admin",
                    "David",
                    "Sanchez",
                    "director@its.cl",
                    "",
                    1,
                    "rol_directorio_test",
                ),
            ).lastrowid

        response = self.app.test_client().get(
            "/api/integration/users",
            headers={"Authorization": "Bearer integration-secret"},
        )

        self.assertEqual(response.status_code, 200)
        director = next(item for item in response.get_json() if item["id"] == user_id)
        self.assertEqual(director["accessRole"], "Directorio")

    def test_integration_api_returns_catalog_in_one_request(self):
        with self.app.app_context(), connection() as database:
            database.execute(
                """INSERT INTO client_contacts(
                client_id,full_name,position,email,phone,created_at,updated_at
                ) VALUES(?,?,?,?,?,'','')""",
                (self.client_id, "Pedro Leiva", "Operaciones", "pedro@minera.cl", ""),
            )
        response = self.app.test_client().get(
            "/api/integration/catalog",
            headers={"Authorization": "Bearer integration-secret"},
        )
        self.assertEqual(response.status_code, 200)
        catalog = response.get_json()
        self.assertEqual(len(catalog), 1)
        self.assertEqual(catalog[0]["id"], self.client_id)
        self.assertEqual(catalog[0]["contacts"][0]["fullName"], "Pedro Leiva")

    def test_versioned_snapshot_returns_master_data_in_one_request(self):
        with self.app.app_context(), connection() as database:
            database.execute(
                "INSERT INTO client_sellers(client_id,user_id) "
                "SELECT ?,id FROM users WHERE username='admin'",
                (self.client_id,),
            )
        headers = {"Authorization": "Bearer integration-secret"}
        response = self.app.test_client().get(
            "/api/integration/v1/snapshot", headers=headers
        )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["contractVersion"], "1.0")
        self.assertEqual(payload["clients"][0]["id"], self.client_id)
        self.assertTrue(payload["users"])
        self.assertEqual(payload["portfolios"][0]["clientIds"], [self.client_id])
        self.assertEqual(
            self.app.test_client().get("/api/integration/v1/snapshot").status_code,
            401,
        )

    def quote_request_payload(self):
        return {
            "contractVersion": "1.0",
            "opportunityId": 81,
            "clientId": self.client_id,
            "quoteType": "Comercial",
            "dueDate": "2026-12-20",
            "sellerEmail": "admin@example.test",
            "description": "Cotizar solución de medición para línea principal.",
            "contact": {
                "name": "Mario Ahumada",
                "position": "Ingeniero de Proyecto",
                "email": "mario@minera.cl",
                "phone": "+56 9 1234 5678",
            },
        }

    def test_quote_request_is_created_once_and_replayed_idempotently(self):
        with self.app.app_context(), connection() as database:
            database.execute(
                "UPDATE users SET email='admin@example.test' WHERE username='admin'"
            )
            database.execute(
                "INSERT INTO client_sellers(client_id,user_id) "
                "SELECT ?,id FROM users WHERE username='admin'",
                (self.client_id,),
            )
        api = self.app.test_client()
        headers = {
            "Authorization": "Bearer integration-secret",
            "Idempotency-Key": "opportunity-81-v1",
            "X-Correlation-Id": "correlation-81",
        }
        created = api.post(
            "/api/integration/v1/quote-requests",
            headers=headers,
            json=self.quote_request_payload(),
        )
        replayed = api.post(
            "/api/integration/v1/quote-requests",
            headers=headers,
            json=self.quote_request_payload(),
        )

        self.assertEqual(created.status_code, 201)
        self.assertEqual(replayed.status_code, 200)
        self.assertFalse(created.get_json()["replayed"])
        self.assertTrue(replayed.get_json()["replayed"])
        self.assertEqual(
            created.get_json()["internalId"], replayed.get_json()["internalId"]
        )
        self.assertEqual(created.get_json()["status"], "pendiente_asignacion")
        with self.app.app_context(), connection() as database:
            count = database.execute("SELECT count(*) FROM quotes").fetchone()[0]
            self.assertEqual(count, 1)
            self.assertEqual(
                database.execute(
                    "SELECT count(*) FROM quote_status_webhook_outbox"
                ).fetchone()[0],
                1,
            )
            quote = database.execute("SELECT * FROM quotes").fetchone()
            self.assertEqual(quote["client_contact_name"], "Mario Ahumada")
            self.assertEqual(quote["due_date"], "2026-12-20")
            request_date = json.loads(quote["data"])["solicitud"]
        browser, _ = self.login_admin()
        listing = browser.get("/").get_data(as_text=True)
        self.assertIn("Fecha de solicitud", listing)
        formatted_request_date = (
            request_date[-2:] + "-" + request_date[5:7] + "-" + request_date[:4]
        )
        self.assertIn(formatted_request_date, listing)

    def test_quote_request_rejects_changed_replay_and_foreign_portfolio(self):
        with self.app.app_context(), connection() as database:
            database.execute(
                "UPDATE users SET email='admin@example.test' WHERE username='admin'"
            )
        api = self.app.test_client()
        headers = {
            "Authorization": "Bearer integration-secret",
            "Idempotency-Key": "opportunity-81-v1",
            "X-Correlation-Id": "correlation-81",
        }
        outside = api.post(
            "/api/integration/v1/quote-requests",
            headers=headers,
            json=self.quote_request_payload(),
        )
        self.assertEqual(outside.status_code, 422)
        self.assertEqual(outside.get_json()["code"], "client_outside_portfolio")

        with self.app.app_context(), connection() as database:
            database.execute(
                "INSERT INTO client_sellers(client_id,user_id) "
                "SELECT ?,id FROM users WHERE username='admin'",
                (self.client_id,),
            )
        self.assertEqual(
            api.post(
                "/api/integration/v1/quote-requests",
                headers=headers,
                json=self.quote_request_payload(),
            ).status_code,
            201,
        )
        changed = self.quote_request_payload()
        changed["description"] = "Contenido diferente"
        conflict = api.post(
            "/api/integration/v1/quote-requests", headers=headers, json=changed
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.get_json()["code"], "idempotency_conflict")

    def test_quote_request_attachment_is_stored_once_and_replayed(self):
        with self.app.app_context(), connection() as database:
            database.execute(
                "UPDATE users SET email='admin@example.test' WHERE username='admin'"
            )
            database.execute(
                "INSERT INTO client_sellers(client_id,user_id) "
                "SELECT ?,id FROM users WHERE username='admin'",
                (self.client_id,),
            )
        api = self.app.test_client()
        headers = {
            "Authorization": "Bearer integration-secret",
            "Idempotency-Key": "opportunity-attachment-v1",
            "X-Correlation-Id": "correlation-attachment",
        }
        created = api.post(
            "/api/integration/v1/quote-requests",
            headers=headers,
            json=self.quote_request_payload(),
        )
        quote_id = created.get_json()["internalId"]
        content = b"\x89PNG\r\n\x1a\n" + b"evidence"
        digest = hashlib.sha256(content).hexdigest()

        def upload():
            return api.post(
                f"/api/integration/v1/quote-requests/{quote_id}/attachments",
                headers={"Authorization": "Bearer integration-secret"},
                data={
                    "sourceId": "visit-attachment-91",
                    "sha256": digest,
                    "file": (io.BytesIO(content), "evidencia.png"),
                },
                content_type="multipart/form-data",
            )

        first = upload()
        replay = upload()
        self.assertEqual(first.status_code, 201)
        self.assertEqual(replay.status_code, 200)
        self.assertFalse(first.get_json()["replayed"])
        self.assertTrue(replay.get_json()["replayed"])
        with self.app.app_context(), connection() as database:
            self.assertEqual(
                database.execute(
                    "SELECT count(*) FROM quote_attachments WHERE quote_id=?",
                    (quote_id,),
                ).fetchone()[0],
                1,
            )
        browser, _ = self.login_admin()
        detail = browser.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertIn("Portal de Oportunidades", detail)
        self.assertIn("Integrado", detail)
        self.assertIn("&lt; 0.01 MB", detail)

    def test_catalog_limits_results_to_the_seller_portfolio(self):
        with self.app.app_context(), connection() as database:
            assigned_client = database.execute(
                "INSERT INTO clients(name,tax_id,active,created_at,updated_at) "
                "VALUES('Cliente asignado', '', 1, '', '')"
            ).lastrowid
            database.execute(
                "INSERT INTO client_sellers(client_id,user_id) "
                "SELECT ?,id FROM users WHERE username='admin'",
                (assigned_client,),
            )
            database.execute(
                """INSERT INTO client_contacts(
                client_id,full_name,active,created_at,updated_at
                ) VALUES(?,?,?,'',''),(?,?,?,'','')""",
                (
                    self.client_id,
                    "Contacto fuera de cartera",
                    1,
                    assigned_client,
                    "Contacto inactivo",
                    0,
                ),
            )
        response = self.app.test_client().get(
            "/api/integration/catalog?sellerEmail=ADMIN",
            headers={"Authorization": "Bearer integration-secret"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json(),
            [
                {
                    "id": assigned_client,
                    "name": "Cliente asignado",
                    "taxId": "",
                    "isActive": True,
                    "contacts": [],
                }
            ],
        )


if __name__ == "__main__":
    unittest.main()

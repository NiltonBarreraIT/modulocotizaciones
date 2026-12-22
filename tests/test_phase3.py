import json
import os
import tempfile
import unittest
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document
from openpyxl import load_workbook
from werkzeug.security import generate_password_hash

from cotizaciones import create_app
from cotizaciones.dashboard import _approval_clp_breakdown
from cotizaciones.db import connection
from cotizaciones.deadlines import local_today
from cotizaciones.word_pdf import PdfConversionError


class PhaseThreeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": os.path.join(cls.tmp.name, "test.db"),
                "UPLOAD_FOLDER": os.path.join(cls.tmp.name, "attachments"),
                "ADMIN_PASSWORD": "AdminPassword123!",
                "SECRET_KEY": "phase-three-test-secret",
            }
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        with self.app.app_context(), connection() as database:
            database.execute("DELETE FROM import_batches")
            database.execute("DELETE FROM audit")
            database.execute("DELETE FROM quotes")
            database.execute("DELETE FROM client_sellers")
            database.execute("DELETE FROM clients")
            database.execute("DELETE FROM login_attempts")
            database.execute("DELETE FROM users WHERE role!='admin'")
            for username in ("user1", "user2", "estimator"):
                database.execute(
                    "INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                    (
                        username,
                        generate_password_hash("UserPassword123!"),
                        "usuario",
                    ),
                )
            self.user_ids = {
                row["username"]: row["id"]
                for row in database.execute("SELECT id,username FROM users")
            }
            database.execute(
                """UPDATE users SET first_name='Segundo',last_name='Vendedor',
                email='user2@i-tsolutions.cl',phone='+56 9 2222 2222'
                WHERE id=?""",
                (self.user_ids["user2"],),
            )
            database.execute(
                """UPDATE users SET first_name='Ana',last_name='Comercial',
                email='ana.comercial@i-tsolutions.cl',phone='+56 9 1111 1111'
                WHERE id=?""",
                (self.user_ids["user1"],),
            )
            database.execute(
                "INSERT INTO quote_estimators(user_id) VALUES(?)",
                (self.user_ids["estimator"],),
            )

    def login(self, username="user1", password="UserPassword123!"):
        client = self.app.test_client()
        client.get("/login")
        with client.session_transaction() as current_session:
            token = current_session["csrf"]
        response = client.post(
            "/login",
            data={"csrf": token, "username": username, "password": password},
        )
        self.assertEqual(response.status_code, 302)
        with client.session_transaction() as current_session:
            return client, current_session["csrf"]

    def create_quote(self, client, token, name="Cliente comercial", **collaboration):
        response = client.post(
            "/new",
            data={
                "csrf": token,
                "cliente": name,
                "descripcion": "Solución tecnológica integral",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "contacto@cliente.cl",
                "vendedor": "Ana Comercial",
                "rfq": "RFQ-300",
                "fecha": "2026-11-17",
                "estado": "Referencial",
                "business_shared": "no",
                **collaboration,
            },
        )
        self.assertEqual(response.status_code, 302)
        return int(response.headers["Location"].rsplit("/", 1)[-1])

    def assign_estimator(self, quote_id):
        with self.app.app_context(), connection() as database:
            database.execute(
                """UPDATE quotes SET estimator_id=?,request_status='en_cotizacion'
                WHERE id=?""",
                (self.user_ids["estimator"], quote_id),
            )

    def test_approval_clp_breakdown_uses_profit_over_cost(self):
        breakdown = _approval_clp_breakdown(
            {"currency": "CLP", "total": "12500", "profit_percent": "25"}
        )

        self.assertEqual(breakdown["cost_clp"], Decimal("10000"))
        self.assertEqual(breakdown["profit_clp"], Decimal("2500"))
        self.assertEqual(breakdown["final_clp"], Decimal("12500"))

    def test_responsible_seller_and_admin_manage_five_statuses_after_approval(self):
        owner, owner_token = self.login()
        quote_id = self.create_quote(owner, owner_token, "Cliente estados")
        with self.app.app_context(), connection() as database:
            row = database.execute(
                "SELECT data FROM quotes WHERE id=?", (quote_id,)
            ).fetchone()
            data = json.loads(row["data"])
            data["estado"] = "Activa"
            database.execute(
                "UPDATE quotes SET workflow_status='aprobada',data=? WHERE id=?",
                (json.dumps(data, ensure_ascii=False), quote_id),
            )

        detail = owner.get(f"/quote/{quote_id}").get_data(as_text=True)
        status_form = detail.split("data-commercial-status-form", 1)[1].split(
            "</form>", 1
        )[0]
        for status in ("Referencial", "Activa", "Perdida", "Ganada", "Anulada"):
            self.assertIn(f'value="{status}"', status_form)
        for legacy_status in (
            "Elaborando cotización",
            "Abierta",
            "Enviada",
            "Adjudicada",
            "Postergada",
        ):
            self.assertNotIn(f'value="{legacy_status}"', status_form)

        missing_annulment_reason = owner.post(
            f"/quote/{quote_id}/commercial-status",
            data={"csrf": owner_token, "estado": "Anulada", "justificacion": ""},
        )
        self.assertEqual(missing_annulment_reason.status_code, 400)

        annulled = owner.post(
            f"/quote/{quote_id}/commercial-status",
            data={
                "csrf": owner_token,
                "estado": "Anulada",
                "justificacion": "El cliente canceló el requerimiento",
            },
        )
        self.assertEqual(annulled.status_code, 302)
        filtered = owner.get("/?estado=Anulada").get_data(as_text=True)
        self.assertIn("Cliente estados", filtered)
        with self.app.app_context(), connection() as database:
            saved = json.loads(
                database.execute(
                    "SELECT data FROM quotes WHERE id=?", (quote_id,)
                ).fetchone()["data"]
            )
            audit_after = json.loads(
                database.execute(
                    """SELECT after FROM audit
                    WHERE quote_id=? AND action='cambiar_estado_comercial'
                    ORDER BY id DESC LIMIT 1""",
                    (quote_id,),
                ).fetchone()["after"]
            )
        self.assertEqual(saved["estado"], "Anulada")
        self.assertNotIn("orden_compra", saved)
        self.assertEqual(
            audit_after,
            {
                "estado": "Anulada",
                "justificacion": "El cliente canceló el requerimiento",
            },
        )

        missing_order = owner.post(
            f"/quote/{quote_id}/commercial-status",
            data={"csrf": owner_token, "estado": "Ganada", "justificacion": ""},
        )
        self.assertEqual(missing_order.status_code, 400)

        invalid = owner.post(
            f"/quote/{quote_id}/commercial-status",
            data={
                "csrf": owner_token,
                "estado": "Abierta",
                "justificacion": "Estado antiguo",
            },
        )
        self.assertEqual(invalid.status_code, 400)

        won = owner.post(
            f"/quote/{quote_id}/commercial-status",
            data={
                "csrf": owner_token,
                "estado": "Ganada",
                "justificacion": "OC-2026-001",
            },
        )
        self.assertEqual(won.status_code, 302)
        with self.app.app_context(), connection() as database:
            saved = json.loads(
                database.execute(
                    "SELECT data FROM quotes WHERE id=?", (quote_id,)
                ).fetchone()["data"]
            )
        self.assertEqual(saved["estado"], "Ganada")
        self.assertEqual(saved["orden_compra"], "OC-2026-001")

        other, other_token = self.login("user2")
        self.assertEqual(
            other.post(
                f"/quote/{quote_id}/commercial-status",
                data={
                    "csrf": other_token,
                    "estado": "Perdida",
                    "justificacion": "Intento ajeno",
                },
            ).status_code,
            403,
        )
        estimator, estimator_token = self.login("estimator")
        self.assertEqual(
            estimator.post(
                f"/quote/{quote_id}/commercial-status",
                data={
                    "csrf": estimator_token,
                    "estado": "Perdida",
                    "justificacion": "Intento del cotizador",
                },
            ).status_code,
            403,
        )
        admin, admin_token = self.login("admin", "AdminPassword123!")
        admin_detail = admin.get(f"/quote/{quote_id}").get_data(as_text=True)
        admin_status_form = admin_detail.split("data-commercial-status-form", 1)[
            1
        ].split("</form>", 1)[0]
        for status in ("Referencial", "Activa", "Perdida", "Ganada", "Anulada"):
            self.assertIn(f'value="{status}"', admin_status_form)

        admin_update = admin.post(
            f"/quote/{quote_id}/commercial-status",
            data={
                "csrf": admin_token,
                "estado": "Perdida",
                "justificacion": "Actualizado a solicitud del vendedor",
            },
        )
        self.assertEqual(admin_update.status_code, 302)
        with self.app.app_context(), connection() as database:
            admin_id = database.execute(
                "SELECT id FROM users WHERE username='admin'"
            ).fetchone()["id"]
            saved = json.loads(
                database.execute(
                    "SELECT data FROM quotes WHERE id=?", (quote_id,)
                ).fetchone()["data"]
            )
            audit = database.execute(
                """SELECT user_id,after FROM audit
                WHERE quote_id=? AND action='cambiar_estado_comercial'
                ORDER BY id DESC LIMIT 1""",
                (quote_id,),
            ).fetchone()
        self.assertEqual(saved["estado"], "Perdida")
        self.assertEqual(audit["user_id"], admin_id)
        self.assertEqual(
            json.loads(audit["after"]),
            {
                "estado": "Perdida",
                "justificacion": "Actualizado a solicitud del vendedor",
            },
        )

    def test_seller_cannot_change_commercial_status_before_approval(self):
        owner, token = self.login()
        quote_id = self.create_quote(owner, token, "Cliente sin aprobar")

        response = owner.post(
            f"/quote/{quote_id}/commercial-status",
            data={
                "csrf": token,
                "estado": "Activa",
                "justificacion": "Aún no corresponde",
            },
        )

        self.assertEqual(response.status_code, 403)
        admin, admin_token = self.login("admin", "AdminPassword123!")
        admin_response = admin.post(
            f"/quote/{quote_id}/commercial-status",
            data={
                "csrf": admin_token,
                "estado": "Activa",
                "justificacion": "Aún no corresponde",
            },
        )
        self.assertEqual(admin_response.status_code, 403)
        with self.app.app_context(), connection() as database:
            data = json.loads(
                database.execute(
                    "SELECT data FROM quotes WHERE id=?", (quote_id,)
                ).fetchone()["data"]
            )
        self.assertEqual(data["estado"], "")

    def save_commercial(
        self,
        client,
        token,
        quote_id,
        version=1,
        currency="USD",
        profit_usd="38,30",
        **overrides,
    ):
        return client.post(
            f"/quote/{quote_id}/commercial",
            data={
                "csrf": token,
                "version": str(version),
                "currency": currency,
                "global_discount": "10",
                "tax_percent": "19",
                "validity_days": "30",
                "payment_terms": "50% anticipo, saldo contra entrega",
                "notes": "Incluye instalación remota.",
                "delivery_time": "4 semanas desde la orden de compra",
                "delivery_location": "Bodega del cliente, Santiago",
                "supply_scope": "Suministro de 2 equipos y servicio de instalación",
                "profit_percent": "18,50",
                "profit_usd": profit_usd,
                "shared_user_id": str(self.user_ids["user2"]),
                "shared_percent": "40",
                "technical_support_user_id": str(self.user_ids["admin"]),
                "item_kind": ["producto", "servicio"],
                "item_description": ["Equipo principal", "Instalación"],
                "item_details": [
                    "Diámetro nominal: DN25\nSeñal de salida: 4-20 mA + HART",
                    "Configuración y puesta en marcha",
                ],
                "item_quantity": ["2", "1"],
                "item_unit_price": ["100", "50"],
                "item_discount": ["10", "0"],
                **overrides,
            },
        )

    def test_commercial_without_shared_seller_accepts_zero(self):
        owner, owner_token = self.login()
        quote_id = self.create_quote(owner, owner_token, "Cliente sin compartir")
        self.assign_estimator(quote_id)
        client, token = self.login("estimator")
        response = self.save_commercial(
            client, token, quote_id, shared_user_id="", shared_percent="0"
        )
        self.assertEqual(response.status_code, 302)
        with self.app.app_context(), connection() as database:
            row = database.execute(
                "SELECT shared_user_id, shared_percent "
                "FROM quote_commercial WHERE quote_id=?",
                (quote_id,),
            ).fetchone()
            self.assertIsNone(row["shared_user_id"])
            self.assertEqual(row["shared_percent"], "")

    def test_seller_sets_and_edits_collaboration_in_request_draft(self):
        owner, token = self.login()
        with self.app.app_context(), connection() as database:
            client_id = database.execute(
                """INSERT INTO clients(name,created_at,updated_at)
                VALUES('Cliente colaboración','','')"""
            ).lastrowid
            database.execute(
                "INSERT INTO client_sellers(client_id,user_id) VALUES(?,?)",
                (client_id, self.user_ids["user1"]),
            )
        new_form = owner.get("/new").get_data(as_text=True)
        self.assertIn('name="business_shared"', new_form)
        self.assertIn('name="technical_support_user_id"', new_form)
        created = owner.post(
            "/new",
            data={
                "csrf": token,
                "intent": "review",
                "cliente": "Cliente colaboración",
                "client_id": str(client_id),
                "descripcion": "Solicitud de equipos",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Compras",
                "client_email": "contacto@cliente.cl",
                "business_shared": "yes",
                "shared_user_id": str(self.user_ids["user2"]),
                "shared_percent": "35,5",
                "technical_support_user_id": str(self.user_ids["admin"]),
            },
        )
        self.assertEqual(created.status_code, 302)
        quote_id = int(created.headers["Location"].rsplit("/", 1)[-1])
        with self.app.app_context(), connection() as database:
            commercial = database.execute(
                """SELECT shared_user_id,shared_percent,technical_support_user_id
                FROM quote_commercial WHERE quote_id=?""",
                (quote_id,),
            ).fetchone()
        self.assertEqual(commercial["shared_user_id"], self.user_ids["user2"])
        self.assertEqual(commercial["shared_percent"], "35.50")
        self.assertEqual(
            commercial["technical_support_user_id"], self.user_ids["admin"]
        )
        draft_form = owner.get(f"/quote/{quote_id}/edit").get_data(as_text=True)
        self.assertRegex(draft_form, r'value="yes"\s+selected')
        self.assertIn("request-guide.js?v=collaboration1", draft_form)
        updated = owner.post(
            f"/quote/{quote_id}/edit",
            data={
                "csrf": token,
                "version": "1",
                "cliente": "Cliente colaboración",
                "client_id": str(client_id),
                "descripcion": "Solicitud de equipos",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Compras",
                "client_email": "contacto@cliente.cl",
                "business_shared": "no",
                "technical_support_user_id": "",
            },
        )
        self.assertEqual(updated.status_code, 302)
        with self.app.app_context(), connection() as database:
            commercial = database.execute(
                """SELECT shared_user_id,shared_percent,technical_support_user_id
                FROM quote_commercial WHERE quote_id=?""",
                (quote_id,),
            ).fetchone()
        self.assertIsNone(commercial["shared_user_id"])
        self.assertEqual(commercial["shared_percent"], "")
        self.assertIsNone(commercial["technical_support_user_id"])

    def test_request_rejects_incomplete_or_invalid_collaboration(self):
        owner, token = self.login()
        base = {
            "csrf": token,
            "cliente": "Cliente colaboración inválida",
            "descripcion": "Solicitud de equipos",
            "client_contact_name": "Contacto Cliente",
            "client_contact_position": "Compras",
            "client_email": "contacto@cliente.cl",
            "business_shared": "yes",
            "shared_user_id": str(self.user_ids["user2"]),
        }
        self.assertEqual(owner.post("/new", data=base).status_code, 400)
        self.assertEqual(
            owner.post("/new", data=base | {"shared_percent": "120"}).status_code,
            400,
        )
        self.assertEqual(
            owner.post(
                "/new",
                data=base
                | {
                    "shared_user_id": str(self.user_ids["user1"]),
                    "shared_percent": "35",
                },
            ).status_code,
            400,
        )

    def test_private_recovery_conflicts_and_cleanup(self):
        owner, csrf = self.login()
        quote_id = self.create_quote(owner, csrf)
        self.assign_estimator(quote_id)
        editor, token = self.login("estimator")
        admin, _ = self.login("admin", "AdminPassword123!")
        url = f"/recovery/commercial/{quote_id}"
        form = f"/quote/{quote_id}/commercial"
        data = {
            "csrf": token,
            "base_version": "1",
            "payload": json.dumps({"item_description": ["Sensor privado"]}),
        }
        self.assertEqual(owner.post(url, data=data | {"csrf": csrf}).status_code, 403)
        self.assertEqual(editor.post(url, data=data | {"csrf": ""}).status_code, 400)
        initial = editor.post(url, data=data).get_json()
        self.assertIn("Sensor privado", editor.get(form).text)
        self.assertNotIn("Sensor privado", admin.get(form).text)
        self.assertEqual(editor.post(url, data=data).status_code, 409)
        previous = data | {"recovery_revision": initial["revision"]}
        updated = editor.post(url, data=previous).get_json()
        self.assertEqual(editor.post(url, data=previous).status_code, 409)
        self.assertEqual(
            editor.post(url, data=previous | {"discard": "1"}).status_code, 409
        )
        with self.app.app_context(), connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT version FROM quotes WHERE id=?", (quote_id,)
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM quote_items").fetchone()[0], 0
            )
        post = {
            "csrf": token,
            "version": "1",
            "item_description": "Sensor",
            "item_kind": "producto",
            "item_quantity": "1",
            "item_unit_price": "150",
            "recovery_revision": initial["revision"],
        }
        self.assertEqual(editor.post(form, data=post).status_code, 409)
        post["recovery_revision"] = updated["revision"]
        self.assertEqual(editor.post(form, data=post).status_code, 302)
        self.assertNotIn("Sensor privado", editor.get(form).text)
        self.assertEqual(editor.post(url, data=data).status_code, 409)

    def test_new_request_recovery_and_repeat_submission(self):
        seller, csrf = self.login()
        other, _ = self.login("user2")
        url = "/recovery/request/0"
        autosave = {
            "csrf": csrf,
            "base_version": "0",
            "payload": json.dumps({"descripcion": ["Trabajo privado"]}),
        }
        saved = seller.post(url, data=autosave).get_json()
        self.assertNotIn("Trabajo privado", other.get("/new").text)
        self.assertIn("Trabajo privado", seller.get("/new").text)
        discarded = seller.post(
            url,
            data=autosave | {"discard": "1", "recovery_revision": saved["revision"]},
        )
        self.assertTrue(discarded.get_json()["discarded"])
        saved = seller.post(url, data=autosave).get_json()
        data = {
            "csrf": csrf,
            "cliente": "Andes",
            "descripcion": "Trabajo privado",
            "client_contact_name": "Ana Soto",
            "client_contact_position": "Compras",
            "client_email": "ana@example.org",
            "intent": "review",
            "submission_key": "a" * 32,
            "recovery_revision": saved["revision"],
        }
        response = seller.post("/new", data=data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, seller.post("/new", data=data).location)
        self.assertNotIn("Trabajo privado", seller.get("/new").text)
        with self.app.app_context(), connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM quotes").fetchone()[0], 1)

    def test_guided_review_is_read_only_and_approval_checks_version(self):
        owner, csrf = self.login()
        quote_id = self.create_quote(owner, csrf)
        self.assign_estimator(quote_id)
        client, token = self.login("estimator")
        url = f"/quote/{quote_id}/commercial"
        data = {
            "csrf": token,
            "version": "1",
            "currency": "CLP",
            "item_description": "Sensor",
            "item_kind": "producto",
            "item_quantity": "2",
            "item_unit_price": "10.000",
            "item_discount": "10",
            "global_discount": "5",
        }
        self.assertEqual(
            owner.post(url + "/review", data=data | {"csrf": csrf}).status_code, 403
        )
        review = client.post(url + "/review", data=data)
        self.assertIn("Total neto CLP 17.100", review.text)
        with patch(
            "cotizaciones.commercial.convert_docx_to_pdf",
            return_value=BytesIO(b"%PDF-1.4"),
        ):
            preview = client.post(url + "/review", data=data | {"preview": "pdf"})
        self.assertEqual(preview.mimetype, "application/pdf")
        self.assertIn("inline", preview.headers["Content-Disposition"])
        with self.app.app_context(), connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT version FROM quotes WHERE id=?", (quote_id,)
                ).fetchone()[0],
                1,
            )
        saved = client.post(url, data=data | {"guided": "1"})
        self.assertTrue(saved.location.endswith("#review-offer"))
        self.assertEqual(client.post(url + "/review", data=data).status_code, 409)
        workflow_url = f"/quote/{quote_id}/workflow"
        submit = {"csrf": token, "action": "submit", "version": "1"}
        self.assertEqual(client.post(workflow_url, data=submit).status_code, 409)
        self.assertEqual(
            client.post(workflow_url, data=submit | {"version": "2"}).status_code, 302
        )

    def test_commercial_calculation_versions_and_pdf(self):
        owner, owner_token = self.login()
        quote_id = self.create_quote(
            owner,
            owner_token,
            business_shared="yes",
            shared_user_id=str(self.user_ids["user2"]),
            shared_percent="40",
            technical_support_user_id=str(self.user_ids["admin"]),
        )
        self.assign_estimator(quote_id)
        client, token = self.login("estimator")
        commercial_form = client.get(f"/quote/{quote_id}/commercial").get_data(
            as_text=True
        )
        self.assertIn("data-commercial-record", commercial_form)
        self.assertIn(
            'class="commercial-lines-table mobile-scroll-table"', commercial_form
        )
        self.assertIn("Desplaza horizontalmente", commercial_form)
        response = self.save_commercial(
            client,
            token,
            quote_id,
            shared_user_id="",
            shared_percent="",
            technical_support_user_id="",
        )
        self.assertEqual(response.status_code, 302)

        with self.app.app_context(), connection() as database:
            commercial = database.execute(
                "SELECT * FROM quote_commercial WHERE quote_id=?", (quote_id,)
            ).fetchone()
            items = database.execute(
                "SELECT count(*) FROM quote_items WHERE quote_id=?", (quote_id,)
            ).fetchone()[0]
            versions = database.execute(
                "SELECT count(*) FROM quote_versions WHERE quote_id=?", (quote_id,)
            ).fetchone()[0]
            quote_data = json.loads(
                database.execute(
                    "SELECT data FROM quotes WHERE id=?", (quote_id,)
                ).fetchone()[0]
            )
            database.execute(
                "UPDATE quotes SET request_status='registrada' WHERE id=?",
                (quote_id,),
            )
        self.assertEqual(commercial["subtotal"], "230.00")
        self.assertEqual(commercial["discount_total"], "23.00")
        self.assertEqual(commercial["tax_percent"], "0.00")
        self.assertEqual(commercial["tax_total"], "0.00")
        self.assertEqual(commercial["total"], "207.00")
        self.assertEqual(commercial["profit_percent"], "")
        self.assertEqual(commercial["profit_usd"], "38.30")
        self.assertEqual(commercial["shared_user_id"], self.user_ids["user2"])
        self.assertEqual(commercial["shared_percent"], "40.00")
        self.assertEqual(
            commercial["technical_support_user_id"], self.user_ids["admin"]
        )
        self.assertEqual(quote_data["usd"], "207.00")
        self.assertEqual(quote_data["clp"], "")
        self.assertEqual(quote_data["eur"], "")
        self.assertEqual(quote_data["margen"], "")
        self.assertEqual(quote_data["utilidad_usd"], "38.30")
        self.assertEqual(items, 2)
        self.assertEqual(versions, 2)
        detail = client.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertIn("data-quote-header", detail)
        for group in ("request", "technical", "commercial", "contact"):
            self.assertIn(f'data-record-group="{group}"', detail)
        self.assertIn("data-record-key-facts", detail)
        self.assertIn("data-record-detail-layout", detail)
        self.assertIn("data-record-description", detail)
        self.assertIn('data-action-group="content"', detail)
        self.assertIn('data-action-group="workflow"', detail)
        self.assertIn('data-action-group="document"', detail)
        self.assertIn('data-action-group="secondary"', detail)
        self.assertIn("data-activity-timeline", detail)
        self.assertIn('class="commercial-lines-table mobile-scroll-table"', detail)
        self.assertIn('data-workflow-version="2"', detail)
        self.assertIn("207,00", detail)
        self.assertNotIn("% utilidad", detail)
        self.assertIn("38,30", detail)
        self.assertIn("Negocio compartido con", detail)
        self.assertIn("Segundo Vendedor", detail)
        self.assertIn("40.00%", detail)
        self.assertIn("Apoyo Técnico PM", detail)
        self.assertIn("Monto USD", detail)
        self.assertIn("Utilidad US$", detail)
        self.assertNotIn("Monto CLP", detail)
        self.assertNotIn("Monto EUR", detail)
        self.assertLess(
            detail.index("Negocio compartido con"),
            detail.index("Productos y servicios"),
        )
        self.assertEqual(detail.count("Negocio compartido con"), 1)
        general_form = client.get(f"/quote/{quote_id}/edit").get_data(as_text=True)
        commercial_fields = (
            "tipo-cotizacion",
            "cliente",
            "vendedor",
            "fabrica",
            "area",
        )
        positions = [general_form.index(f'id="{key}"') for key in commercial_fields]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn('name="fecha"', general_form)
        self.assertNotIn('name="solicitud"', general_form)
        self.assertIn('name="due_date"', general_form)
        self.assertIn('value="Ana Comercial" readonly', general_form)
        for key in ("clp", "usd", "eur", "margen", "utilidad_usd", "estado"):
            self.assertNotIn(f'<label for="{key}">', general_form)
        self.assertEqual(client.get(f"/quote/{quote_id}/version/1").status_code, 200)
        version_two = client.get(f"/quote/{quote_id}/version/2")
        self.assertEqual(version_two.status_code, 200)
        version_page = version_two.get_data(as_text=True)
        self.assertIn("data-quote-header", version_page)
        self.assertIn(
            'class="commercial-lines-table mobile-scroll-table"', version_page
        )
        self.assertIn("Segundo Vendedor", version_page)

        exported = client.get("/export")
        export_workbook = load_workbook(BytesIO(exported.data), data_only=True)
        try:
            headers = [cell.value for cell in export_workbook.active[1]]
            values = [cell.value for cell in export_workbook.active[2]]
            self.assertEqual(
                values[headers.index("Negocio compartido con")], "Segundo Vendedor"
            )
            self.assertEqual(values[headers.index("Porcentaje compartido %")], "40.00")
            self.assertEqual(values[headers.index("Apoyo Técnico PM")], "admin")
        finally:
            export_workbook.close()

        with patch(
            "cotizaciones.commercial.convert_docx_to_pdf",
            return_value=BytesIO(b"%PDF-1.4\n%%EOF"),
        ) as converter:
            pdf = client.get(f"/quote/{quote_id}/pdf")
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf.mimetype, "application/pdf")
        self.assertTrue(pdf.data.startswith(b"%PDF"))
        self.assertTrue(converter.called)
        generated_docx = converter.call_args.args[0]
        self.assertTrue(generated_docx.getvalue().startswith(b"PK"))
        self.assertIn(
            "Oferta-Comercial.pdf", pdf.headers.get("Content-Disposition", "")
        )

        word = client.get(f"/quote/{quote_id}/offer.docx")
        self.assertEqual(word.status_code, 200)
        self.assertEqual(
            word.mimetype,
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        document = Document(BytesIO(word.data))
        generated_text = "\n".join(
            [paragraph.text for paragraph in document.paragraphs]
            + [
                cell.text
                for table in document.tables
                for row in table.rows
                for cell in row.cells
            ]
        )
        self.assertIn("Cliente comercial", generated_text)
        self.assertIn(
            "Suministro de 2 equipos y servicio de instalación", generated_text
        )
        self.assertIn("Producto - Equipo principal", generated_text)
        self.assertIn("Servicio - Instalación", generated_text)
        self.assertIn("• Diámetro nominal: DN25", generated_text)
        self.assertIn("• Señal de salida: 4-20 mA + HART", generated_text)
        self.assertLess(
            generated_text.index("• Señal de salida: 4-20 mA + HART"),
            generated_text.index("Descuento de línea: 10%"),
        )
        self.assertIn("USD $207,00", generated_text)
        self.assertIn("Total Neto", generated_text)
        commercial_table = next(
            table
            for table in document.tables
            if table.rows[-1].cells[-2].text == "Total Neto"
        )
        self.assertEqual(
            [cell.text for cell in commercial_table.rows[-2].cells[-2:]],
            ["Descuento 10%", "-$23,00"],
        )
        self.assertEqual(
            [cell.text for cell in commercial_table.rows[-1].cells[-2:]],
            ["Total Neto", "$207,00"],
        )
        self.assertIn("Notas para la cotización", generated_text)
        self.assertIn("Incluye instalación remota.", generated_text)
        self.assertIn("4 semanas desde la orden de compra", generated_text)
        self.assertIn("Bodega del cliente, Santiago", generated_text)
        self.assertIn("Bodega del cliente, Santiago", detail)
        with ZipFile(BytesIO(word.data)) as package:
            document_xml = package.read("word/document.xml").decode("utf-8")
            embedded_fonts = [
                name for name in package.namelist() if name.startswith("word/fonts/")
            ]
        self.assertEqual(len(embedded_fonts), 11)
        self.assertIn("Ana Comercial", document_xml)
        self.assertIn("ana.comercial@i-tsolutions.cl", document_xml)
        self.assertIn("+56 9 1111 1111", document_xml)
        self.assertNotIn("Impuesto", generated_text)
        self.assertNotIn("SQM S.A.", generated_text)
        self.assertNotIn("FLUJÓMETRO ELECTROMAGNÉTICO", generated_text)

    def test_commercial_data_edit_preserves_seller(self):
        seller, seller_token = self.login()
        quote_id = self.create_quote(seller, seller_token)
        self.assign_estimator(quote_id)
        estimator, token = self.login("estimator")
        with self.app.app_context(), connection() as database:
            database.execute(
                "UPDATE users SET is_active=0 WHERE id=?", (self.user_ids["user2"],)
            )
        form = estimator.get(f"/quote/{quote_id}/edit").get_data(as_text=True)
        for field in ("deteccion", "levantamiento", "propuesta"):
            self.assertIn(
                f'name="{field}" type="text" list="technical-responsibles"', form
            )
        self.assertIn('<option value="Ana Comercial">', form)
        self.assertIn('<option value="estimator">', form)
        self.assertNotIn('<option value="Segundo Vendedor">', form)

        response = estimator.post(
            f"/quote/{quote_id}/edit",
            data={
                "csrf": token,
                "version": "1",
                "cliente": "Cliente comercial",
                "descripcion": "Descripción actualizada",
                "vendedor": "Otro vendedor",
            },
        )
        self.assertEqual(response.status_code, 302)
        with self.app.app_context(), connection() as database:
            quote = database.execute(
                "SELECT data FROM quotes WHERE id=?", (quote_id,)
            ).fetchone()
        data = json.loads(quote["data"])
        self.assertEqual(data["descripcion"], "Descripción actualizada")
        self.assertEqual(data["vendedor"], "Ana Comercial")
        detail = estimator.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertLess(
            detail.index('<h2 id="quote-timeline-heading">Avance de cotización</h2>'),
            detail.index("Ficha técnica"),
        )
        self.assertIn("Última modificación de Datos generales", detail)
        self.assertIn("actualizó los datos comerciales", detail)

    def test_detail_only_shows_values_for_selected_clp_currency(self):
        owner, owner_token = self.login()
        quote_id = self.create_quote(owner, owner_token, "Cliente CLP")
        self.assign_estimator(quote_id)
        client, token = self.login("estimator")
        response = self.save_commercial(
            client, token, quote_id, currency="CLP", profit_usd="38,30"
        )
        self.assertEqual(response.status_code, 302)
        with self.app.app_context(), connection() as database:
            quote = database.execute(
                "SELECT data FROM quotes WHERE id=?", (quote_id,)
            ).fetchone()
            data = json.loads(quote["data"])
            self.assertEqual(data["utilidad_usd"], "")
            self.assertEqual(data["margen"], "18.50")
            database.execute(
                "UPDATE quotes SET request_status='registrada' WHERE id=?",
                (quote_id,),
            )

        form = client.get(f"/quote/{quote_id}/commercial").get_data(as_text=True)
        self.assertIn("<div data-usd-profit hidden>", form)
        self.assertLess(
            form.index("Condiciones de la oferta"), form.index(">% utilidad<")
        )
        self.assertIn("Colaboración informada por el vendedor", form)
        self.assertNotIn('name="shared_user_id"', form)
        detail = client.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertIn("Monto CLP", detail)
        self.assertNotIn("Monto USD", detail)
        self.assertNotIn("Monto EUR", detail)
        self.assertNotIn("Utilidad US$", detail)
        self.assertIn("% utilidad", detail)

    def test_clp_thousands_are_parsed_and_displayed_with_dots(self):
        owner, owner_token = self.login()
        quote_id = self.create_quote(owner, owner_token, "Cliente CLP")
        self.assign_estimator(quote_id)
        client, token = self.login("estimator")
        response = client.post(
            f"/quote/{quote_id}/commercial",
            data={
                "csrf": token,
                "version": "1",
                "currency": "CLP",
                "global_discount": "0,00",
                "tax_percent": "19,00",
                "validity_days": "15",
                "item_kind": ["producto", "producto"],
                "item_description": ["Transmisor", "Sensor"],
                "item_quantity": ["5", "10"],
                "item_unit_price": ["150.000", "250.000"],
                "item_discount": ["0", "0"],
            },
        )
        self.assertEqual(response.status_code, 302)
        with self.app.app_context(), connection() as database:
            commercial = database.execute(
                "SELECT * FROM quote_commercial WHERE quote_id=?", (quote_id,)
            ).fetchone()
            prices = [
                row[0]
                for row in database.execute(
                    """SELECT unit_price FROM quote_items
                    WHERE quote_id=? ORDER BY position""",
                    (quote_id,),
                )
            ]
            database.execute(
                "UPDATE quotes SET request_status='registrada' WHERE id=?",
                (quote_id,),
            )
        self.assertEqual(prices, ["150000.00", "250000.00"])
        self.assertEqual(commercial["subtotal"], "3250000.00")
        self.assertEqual(commercial["tax_total"], "0.00")
        self.assertEqual(commercial["total"], "3250000.00")

        detail = client.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertIn("3.250.000", detail)
        self.assertIn("Total neto CLP 3.250.000", detail)
        self.assertNotIn("Impuesto", detail)
        self.assertIn("actualizó el detalle comercial", detail)
        self.assertNotIn("editar_comercial", detail)
        self.assertIn("Ver detalles", detail)
        self.assertIn("Descargar oferta PDF", detail)
        self.assertNotIn("Descargar oferta Word", detail)
        form = client.get(f"/quote/{quote_id}/commercial").get_data(as_text=True)
        self.assertIn('value="150.000"', form)
        self.assertIn('value="250.000"', form)

    def test_reassignment_shows_current_estimator_and_preserves_first_take(self):
        seller, seller_token = self.login()
        quote_id = self.create_quote(seller, seller_token)
        estimator, estimator_token = self.login("estimator")
        admin, token = self.login("admin", "AdminPassword123!")
        with self.app.app_context(), connection() as database:
            database.execute(
                "INSERT INTO quote_estimators(user_id) VALUES(?)",
                (self.user_ids["user2"],),
            )
        with patch("cotizaciones.quotes.iso", return_value="2026-12-08T16:25:00+00:00"):
            result = estimator.post(
                f"/quote/{quote_id}/take", data={"csrf": estimator_token}
            )
        self.assertEqual(result.status_code, 302)
        reassignment = {"csrf": token, "estimator_id": self.user_ids["user2"]}
        with patch("cotizaciones.quotes.iso", return_value="2026-12-08T16:30:00+00:00"):
            result = admin.post(f"/quote/{quote_id}/reassign", data=reassignment)
        self.assertEqual(result.status_code, 302)
        with patch("cotizaciones.quotes.iso", return_value="2026-12-08T16:35:00+00:00"):
            result = admin.post(f"/quote/{quote_id}/reassign", data=reassignment)
        self.assertEqual(result.status_code, 302)

        detail = admin.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertIn("Cotizador: <b>Segundo Vendedor</b>", detail)
        self.assertIn("</span>Asignado desde:", detail)
        taken = detail.split('id="milestone-taken" role="tooltip" hidden>', 1)[1]
        taken = taken.split("</li>", 1)[0]
        self.assertNotIn("2026-12-08T16:25:00Z", taken)
        self.assertIn("Asignación actual", taken)
        self.assertIn("Cotizador asignado: <b>Segundo Vendedor</b>", taken)
        self.assertIn("Asignado por admin", taken)
        self.assertIn("2026-12-08T16:30:00Z", taken)
        self.assertNotIn("2026-12-08T16:35:00Z", taken)
        with self.app.app_context(), connection() as database:
            count = database.execute(
                "SELECT count(*) FROM audit WHERE quote_id=? "
                "AND action='reasignar_solicitud'",
                (quote_id,),
            ).fetchone()[0]
        self.assertEqual(count, 1)

    def test_admin_can_submit_and_then_approve_the_offer_they_prepared(self):
        owner, owner_token = self.login()
        quote_id = self.create_quote(owner, owner_token)
        self.assign_estimator(quote_id)
        admin, token = self.login("admin", "AdminPassword123!")
        self.assertEqual(self.save_commercial(admin, token, quote_id).status_code, 302)
        workflow_url = f"/quote/{quote_id}/workflow"
        detail_url = f"/quote/{quote_id}"

        detail = admin.get(detail_url).get_data(as_text=True)
        self.assertIn("Solicitar aprobación", detail)
        self.assertNotIn('name="action" value="approve"', detail)
        premature = admin.post(workflow_url, data={"csrf": token, "action": "approve"})
        self.assertEqual(premature.status_code, 403)

        submitted = admin.post(workflow_url, data={"csrf": token, "action": "submit"})
        self.assertEqual(submitted.status_code, 302)
        detail = admin.get(detail_url).get_data(as_text=True)
        review = detail.split('id="milestone-review" role="tooltip" hidden>', 1)[1]
        review = review.split("</div>", 1)[0]
        self.assertIn("<time datetime=", review)
        self.assertIn("<span>admin</span>", review)
        for action in ("approve", "reject", "reopen"):
            self.assertNotIn(f'name="action" value="{action}"', detail)
        self.assertNotIn("Solicitar aprobación", detail)
        approvals = admin.get("/approvals").get_data(as_text=True)
        self.assertIn(f'action="{workflow_url}"', approvals)
        self.assertIn('name="action" value="approve"', approvals)
        self.assertIn('name="action" value="reject"', approvals)
        approved = admin.post(workflow_url, data={"csrf": token, "action": "approve"})
        self.assertEqual(approved.status_code, 302)
        self.assertTrue(approved.location.endswith("/approvals"))

        with self.app.app_context(), connection() as database:
            events = database.execute(
                "SELECT user_id,after FROM audit WHERE quote_id=? AND action='flujo' "
                "ORDER BY id",
                (quote_id,),
            ).fetchall()
        self.assertEqual(
            [row["user_id"] for row in events], [self.user_ids["admin"]] * 2
        )
        self.assertEqual(
            [json.loads(row["after"])["workflow_status"] for row in events],
            ["en_revision", "aprobada"],
        )
        reopened = admin.post(workflow_url, data={"csrf": token, "action": "reopen"})
        self.assertTrue(reopened.location.endswith("/approvals"))
        detail = admin.get(detail_url).get_data(as_text=True)
        self.assertIn("Solicitar aprobación", detail)
        review = detail.split('id="milestone-review" role="tooltip" hidden>', 1)[1]
        review = review.split("</div>", 1)[0]
        self.assertIn("Pendiente", review)
        self.assertNotIn("<time datetime=", review)
        self.assertIn("envió la cotización a revisión", detail)
        resubmitted = admin.post(workflow_url, data={"csrf": token, "action": "submit"})
        self.assertEqual(resubmitted.status_code, 302)
        approvals = admin.get("/approvals").get_data(as_text=True)
        self.assertIn(f'popovertarget="return-quote-{quote_id}"', approvals)
        missing_reason = admin.post(
            workflow_url, data={"csrf": token, "action": "return", "reason": " "}
        )
        self.assertEqual(missing_reason.status_code, 400)
        returned = admin.post(
            workflow_url,
            data={"csrf": token, "action": "return", "reason": "Corregir el plazo"},
        )
        self.assertEqual(returned.status_code, 302)
        estimator, _ = self.login("estimator")
        detail = estimator.get(detail_url).get_data(as_text=True)
        self.assertIn("devolvió la cotización al cotizador", detail)
        self.assertIn("Corregir el plazo", detail)
        self.assertIn("Solicitar aprobación", detail)

        resubmitted = admin.post(workflow_url, data={"csrf": token, "action": "submit"})
        self.assertEqual(resubmitted.status_code, 302)
        rejected = admin.post(
            workflow_url,
            data={"csrf": token, "action": "reject", "reason": "Operación no rentable"},
        )
        self.assertEqual(rejected.status_code, 302)
        detail = estimator.get(detail_url).get_data(as_text=True)
        self.assertIn("Cerrada por rechazo", detail)
        self.assertIn("Operación no rentable", detail)
        self.assertNotIn("Solicitar aprobación", detail)
        self.assertNotIn("Entregar oferta al vendedor", detail)
        for path in ("edit", "commercial"):
            for client in (estimator, admin):
                self.assertEqual(client.get(f"{detail_url}/{path}").status_code, 403)
        for action in ("submit", "reopen", "send"):
            response = admin.post(workflow_url, data={"csrf": token, "action": action})
            self.assertEqual(response.status_code, 403)
        with estimator.session_transaction() as session:
            estimator_token = session["csrf"]
        delivery = estimator.post(
            f"{detail_url}/deliver", data={"csrf": estimator_token}
        )
        self.assertEqual(delivery.status_code, 403)

    def test_approval_workflow_locks_and_sends_approved_version(self):
        owner, owner_token = self.login()
        quote_id = self.create_quote(owner, owner_token)
        estimator, estimator_token = self.login("estimator")
        taken = estimator.post(
            f"/quote/{quote_id}/take", data={"csrf": estimator_token}
        )
        self.assertEqual(taken.status_code, 302)
        self.assertEqual(
            self.save_commercial(
                estimator,
                estimator_token,
                quote_id,
                currency="CLP",
                profit_usd="",
            ).status_code,
            302,
        )
        owner_detail = owner.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertNotIn('href="/approvals"', owner_detail)
        self.assertNotIn("Solicitar aprobación", owner_detail)
        forbidden = owner.post(
            f"/quote/{quote_id}/workflow",
            data={"csrf": owner_token, "action": "submit"},
        )
        self.assertEqual(forbidden.status_code, 403)

        estimator_detail = estimator.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertNotIn('href="/approvals"', estimator_detail)
        self.assertIn("Solicitar aprobación", estimator_detail)
        submitted = estimator.post(
            f"/quote/{quote_id}/workflow",
            data={"csrf": estimator_token, "action": "submit"},
        )
        self.assertEqual(submitted.status_code, 302)
        self.assertEqual(owner.get(f"/quote/{quote_id}/edit").status_code, 403)
        self.assertEqual(owner.get(f"/quote/{quote_id}/commercial").status_code, 403)
        self.assertEqual(owner.get("/approvals").status_code, 403)

        admin, admin_token = self.login("admin", "AdminPassword123!")
        approvals = admin.get("/approvals").get_data(as_text=True)
        self.assertIn("Ofertas en revisión y por enviar", approvals)
        self.assertIn(f'id="offer-{quote_id}"', approvals)
        self.assertIn("<span>Acciones</span><button", approvals)
        self.assertIn('popovertarget="approval-help"', approvals)
        self.assertIn("<dt>Devolver</dt>", approvals)
        self.assertIn("<dt>Rechazar</dt>", approvals)
        self.assertIn("Cliente comercial", approvals)
        self.assertIn("1 pendiente(s)", approvals)
        self.assertIn("Aprobaciones", approvals)
        self.assertIn("Plazo de entrega", approvals)
        self.assertIn("4 semanas desde la orden de compra", approvals)
        self.assertIn("Forma de pago / medio", approvals)
        self.assertIn("50% anticipo, saldo contra entrega", approvals)
        self.assertIn("Costo CLP", approvals)
        self.assertIn("Utilidad CLP", approvals)
        self.assertIn("Valor final neto CLP", approvals)
        self.assertIn('data-label="Alcance"', approvals)
        self.assertIn("Suministro de 2 equipos y servicio de instalación", approvals)
        self.assertIn("18,50%", approvals)
        self.assertIn("$ 175", approvals)
        self.assertIn("$ 32", approvals)
        self.assertIn("$ 207", approvals)
        self.assertIn('class="approval-decision-buttons"', approvals)
        self.assertIn(
            f'type="button" popovertarget="reject-quote-{quote_id}"', approvals
        )
        self.assertIn(
            f'id="reject-quote-{quote_id}" class="approval-reject-popover" popover',
            approvals,
        )
        self.assertIn('name="reason" rows="4" maxlength="1000" required', approvals)
        missing_reason = admin.post(
            f"/quote/{quote_id}/workflow",
            data={"csrf": admin_token, "action": "reject", "reason": " "},
        )
        self.assertEqual(missing_reason.status_code, 400)
        approved = admin.post(
            f"/quote/{quote_id}/workflow",
            data={"csrf": admin_token, "action": "approve"},
        )
        self.assertEqual(approved.status_code, 302)
        with self.app.app_context(), connection() as database:
            quote = database.execute(
                """SELECT workflow_status,version,approved_version,data
                FROM quotes WHERE id=?""",
                (quote_id,),
            ).fetchone()
        self.assertEqual(quote["workflow_status"], "aprobada")
        self.assertEqual(quote["approved_version"], quote["version"])
        self.assertEqual(json.loads(quote["data"])["estado"], "Activa")
        approvals = admin.get("/approvals").get_data(as_text=True)
        self.assertIn("0 pendiente(s)", approvals)
        self.assertIn("Cliente comercial", approvals)
        offer = approvals.split(f'id="offer-{quote_id}"', 1)[1].split("</tr>", 1)[0]
        self.assertIn("Marcar enviada", offer)
        self.assertIn("Reabrir borrador", offer)
        self.assertNotIn(">Aprobar<", offer)
        history = approvals.split("Historial de envíos", 1)[1]
        self.assertIn("Sin envíos registrados", history)
        self.assertNotIn(f'href="/quote/{quote_id}"', history)
        record = admin.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertIn('href="/approvals"', record)
        self.assertNotIn("Marcar enviada", record)
        self.assertNotIn("Reabrir borrador", record)
        estimator_approvals = estimator.get("/approvals").get_data(as_text=True)
        self.assertIn("Marcar enviada", estimator_approvals)
        self.assertNotIn("Reabrir borrador", estimator_approvals)

        sent = estimator.post(
            f"/quote/{quote_id}/workflow",
            data={"csrf": estimator_token, "action": "send"},
        )
        self.assertEqual(sent.status_code, 302)
        approvals = admin.get("/approvals").get_data(as_text=True)
        self.assertNotIn(f'id="offer-{quote_id}"', approvals)
        history = approvals.split("Historial de envíos", 1)[1]
        self.assertEqual(history.count(f'href="/quote/{quote_id}"'), 1)
        self.assertIn(f'href="/quote/{quote_id}"', history)
        self.assertIn('<td data-label="Versión">2</td>', history)
        delivered_detail = owner.get(f"/quote/{quote_id}").get_data(as_text=True)
        timeline = delivered_detail.split("data-quote-timeline", 1)[1].split(
            "</section>", 1
        )[0]
        taken = timeline.split('id="milestone-taken"', 1)[1].split("</li>", 1)[0]
        self.assertEqual(taken.count("<time datetime="), 1)
        self.assertEqual(timeline.count('<button class="quote-milestone-trigger"'), 6)
        self.assertEqual(timeline.count('class="quote-milestone-label"'), 6)
        self.assertIn('id="milestone-label-review">Envío a revisión</span>', timeline)
        self.assertEqual(timeline.count('role="tooltip" hidden'), 6)
        self.assertIn("Desde revisión hasta entrega", timeline)
        with self.app.app_context(), connection() as database:
            status = database.execute(
                """SELECT workflow_status,request_status,data
                FROM quotes WHERE id=?""",
                (quote_id,),
            ).fetchone()
            expected_quote_date = local_today().isoformat()
        self.assertEqual(status["workflow_status"], "enviada")
        self.assertEqual(status["request_status"], "entregada")
        self.assertEqual(json.loads(status["data"])["fecha"], expected_quote_date)
        self.assertEqual(json.loads(status["data"])["estado"], "Activa")

    def test_approval_initializes_referential_quote_as_referential(self):
        owner, token = self.login()
        quote_id = self.create_quote(owner, token, "Cliente referencial")
        with self.app.app_context(), connection() as database:
            row = database.execute(
                "SELECT data FROM quotes WHERE id=?", (quote_id,)
            ).fetchone()
            data = json.loads(row["data"])
            data["tipo_cotizacion"] = "Referencial"
            database.execute(
                "UPDATE quotes SET workflow_status='en_revision',data=? WHERE id=?",
                (json.dumps(data, ensure_ascii=False), quote_id),
            )
        admin, admin_token = self.login("admin", "AdminPassword123!")

        approved = admin.post(
            f"/quote/{quote_id}/workflow",
            data={"csrf": admin_token, "action": "approve"},
        )

        self.assertEqual(approved.status_code, 302)
        with self.app.app_context(), connection() as database:
            saved = json.loads(
                database.execute(
                    "SELECT data FROM quotes WHERE id=?", (quote_id,)
                ).fetchone()["data"]
            )
        self.assertEqual(saved["estado"], "Referencial")
        sent = admin.post(
            f"/quote/{quote_id}/workflow",
            data={"csrf": admin_token, "action": "send"},
        )
        self.assertTrue(sent.location.endswith("/approvals"))
        with self.app.app_context(), connection() as database:
            saved = json.loads(
                database.execute(
                    "SELECT data FROM quotes WHERE id=?", (quote_id,)
                ).fetchone()["data"]
            )
        self.assertEqual(saved["tipo_cotizacion"], "Referencial")
        self.assertEqual(saved["estado"], "Activa")

    def test_comments_attachments_permissions_and_dashboard(self):
        owner, owner_token = self.login()
        quote_id = self.create_quote(owner, owner_token, "Cliente tablero")
        self.assign_estimator(quote_id)
        estimator, estimator_token = self.login("estimator")
        comment = estimator.post(
            f"/quote/{quote_id}/comments",
            data={
                "csrf": estimator_token,
                "body": "Validar plazo con operaciones.",
            },
        )
        self.assertEqual(comment.status_code, 302)
        upload = estimator.post(
            f"/quote/{quote_id}/attachments",
            data={
                "csrf": estimator_token,
                "file": (BytesIO(b"%PDF-1.4\n% test attachment"), "respaldo.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(upload.status_code, 302)
        with self.app.app_context(), connection() as database:
            attachment_id = database.execute(
                "SELECT id FROM quote_attachments WHERE quote_id=?", (quote_id,)
            ).fetchone()[0]
        download = owner.get(f"/quote/{quote_id}/attachments/{attachment_id}")
        self.assertEqual(download.status_code, 200)
        download.close()
        other, _ = self.login("user2", "UserPassword123!")
        self.assertEqual(
            other.get(f"/quote/{quote_id}/attachments/{attachment_id}").status_code,
            403,
        )
        detail = owner.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertIn("Validar plazo con operaciones", detail)
        self.assertIn("respaldo.pdf", detail)
        dashboard = owner.get("/dashboard").get_data(as_text=True)
        self.assertIn("Cliente tablero", dashboard)

    def test_pdf_conversion_failure_logs_detail_without_exposing_it(self):
        owner, owner_token = self.login()
        quote_id = self.create_quote(owner, owner_token, "Cliente PDF fallido")
        self.assign_estimator(quote_id)
        estimator, estimator_token = self.login("estimator")
        response = self.save_commercial(estimator, estimator_token, quote_id)
        self.assertEqual(response.status_code, 302)
        technical_detail = (
            "LibreOffice falló en C:\\servidor\\privado con salida técnica única"
        )

        with (
            patch(
                "cotizaciones.commercial.convert_docx_to_pdf",
                side_effect=PdfConversionError(technical_detail),
            ),
            self.assertLogs(self.app.logger, level="ERROR") as captured,
        ):
            pdf = estimator.get(f"/quote/{quote_id}/pdf")

        self.assertEqual(pdf.status_code, 503)
        self.assertIn("No fue posible generar el PDF. Intente nuevamente.", pdf.text)
        self.assertNotIn(technical_detail, pdf.text)
        self.assertIn(technical_detail, "\n".join(captured.output))


if __name__ == "__main__":
    unittest.main()

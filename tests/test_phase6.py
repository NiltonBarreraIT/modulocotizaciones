import hashlib
import json
import os
import tempfile
import unittest
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from werkzeug.security import generate_password_hash

from cotizaciones import create_app
from cotizaciones.db import connection, iso, now
from cotizaciones.deadlines import local_today


class PhaseSixTests(unittest.TestCase):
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
                "SECRET_KEY": "phase-six-test-secret",
            }
        )
        cls.template_path = Path(cls.app.config["COMMERCIAL_OFFER_TEMPLATE"])
        cls.template_content = cls.template_path.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        with self.app.app_context(), connection() as database:
            database.execute("DELETE FROM audit")
            database.execute("DELETE FROM quotes")
            database.execute("DELETE FROM login_attempts")
            database.execute("DELETE FROM users WHERE role!='admin'")
            user_ids = {}
            for username in ("vendedor", "jean"):
                cursor = database.execute(
                    "INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                    (
                        username,
                        generate_password_hash("UserPassword123!"),
                        "usuario",
                    ),
                )
                user_ids[username] = cursor.lastrowid
            database.execute(
                "INSERT INTO quote_estimators(user_id) VALUES(?)",
                (user_ids["jean"],),
            )
        self.user_ids = user_ids
        if os.path.isdir(self.upload_folder):
            for filename in os.listdir(self.upload_folder):
                os.unlink(os.path.join(self.upload_folder, filename))

    def login(self, username, password="UserPassword123!"):
        client = self.app.test_client()
        client.get("/login")
        with client.session_transaction() as current_session:
            token = current_session["csrf"]
        response = client.post(
            "/login",
            data={
                "csrf": token,
                "username": username,
                "password": password,
            },
        )
        self.assertEqual(response.status_code, 302)
        with client.session_transaction() as current_session:
            return client, current_session["csrf"]

    def create_and_take_request(self):
        seller, seller_token = self.login("vendedor")
        response = seller.post(
            "/new",
            data={
                "csrf": seller_token,
                "cliente": "Cliente fase 6",
                "descripcion": "Oferta comercial con el formato corporativo.",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "contacto@cliente.cl",
            },
        )
        quote_id = int(response.headers["Location"].rsplit("/", 1)[-1])
        estimator, estimator_token = self.login("jean")
        taken = estimator.post(
            f"/quote/{quote_id}/take", data={"csrf": estimator_token}
        )
        self.assertEqual(taken.status_code, 302)
        return quote_id, seller, seller_token, estimator, estimator_token

    def test_notification_preferences_and_commercial_followup(self):
        qid, seller, token, estimator, _ = self.create_and_take_request()
        with self.app.app_context(), connection() as db:
            db.execute(
                "UPDATE quotes SET due_date=? WHERE id=?",
                ((local_today() + timedelta(days=5)).isoformat(), qid),
            )

        def center(client, view="all"):
            response = client.get("/notifications?view=" + view)
            self.assertEqual(response.status_code, 200)
            return response.text.split('class="inbox-list"', 1)[1]

        self.assertIn("Plazo próximo", center(seller, "has_deadline"))
        prefs = {"csrf": token, "alert_days": "1", "followup_days": "3"}
        url = "/notifications/preferences"
        self.assertEqual(seller.post(url, data=prefs).status_code, 302)
        self.assertNotIn("Plazo próximo", center(seller, "has_deadline"))
        self.assertIn("Plazo próximo", center(estimator, "has_deadline"))
        self.assertEqual(
            seller.post(url, data=prefs | {"alert_days": "-1"}).status_code, 400
        )
        with self.app.app_context(), connection() as db:
            data = json.loads(
                db.execute("SELECT data FROM quotes WHERE id=?", (qid,)).fetchone()[0]
            )
            db.execute(
                """UPDATE quotes SET workflow_status='enviada',
                request_status='entregada',sent_at=?,data=? WHERE id=?""",
                (
                    iso(now() - timedelta(days=4)),
                    json.dumps(data | {"estado": "Activa"}),
                    qid,
                ),
            )
        self.assertIn("Actualizar estado comercial", center(seller, "followup"))
        self.assertNotIn("Actualizar estado comercial", center(estimator))
        seller.post(url, data=prefs | {"followup_days": "0"})
        self.assertNotIn("Actualizar estado comercial", center(seller, "followup"))

    def test_approval_and_return_alerts_are_scoped_and_readable(self):
        qid, seller, _, estimator, token = self.create_and_take_request()
        with self.app.app_context(), connection() as db:
            db.execute(
                """UPDATE quotes SET workflow_status='aprobada',
                approved_version=version WHERE id=?""",
                (qid,),
            )
        self.assertIn("Revisar envío", estimator.get("/notifications").text)
        self.assertNotIn("Revisar envío", seller.get("/notifications").text)
        with self.app.app_context(), connection() as db:
            db.execute(
                "UPDATE quotes SET workflow_status='borrador' WHERE id=?", (qid,)
            )
            event = db.execute(
                "INSERT INTO audit(quote_id,action,at,after) VALUES(?,?,?,?)",
                (
                    qid,
                    "flujo",
                    iso(),
                    json.dumps({"action": "return", "workflow_status": "borrador"}),
                ),
            ).lastrowid
        label = "Oferta devuelta para corregir"
        self.assertIn(label, estimator.get("/notifications?view=notice_id").text)
        self.assertNotIn(label, seller.get("/notifications").text)
        response = estimator.post(
            f"/alerts/{event}/read", data={"csrf": token, "view": "notice_id"}
        )
        self.assertTrue(response.location.endswith("/notifications?view=notice_id"))
        unread = estimator.get(response.location).text.split('class="inbox-list"', 1)[1]
        self.assertNotIn(label, unread)
        tasks = estimator.get("/notifications?view=actionable").text
        self.assertIn(label, tasks.split('class="inbox-list"', 1)[1])

    def test_list_measures_compliance_at_first_delivery_in_local_time(self):
        quote_id, seller, _, _, _ = self.create_and_take_request()
        with self.app.app_context(), connection() as database:
            database.execute(
                """UPDATE quotes SET request_status='entregada',
                due_date='2026-12-09',sent_at='2026-12-13T12:00:00+00:00'
                WHERE id=?""",
                (quote_id,),
            )
            database.execute(
                """INSERT INTO audit(quote_id,action,at,after)
                VALUES(?, 'flujo', ?, ?)""",
                (
                    quote_id,
                    "2026-12-11T02:00:00+00:00",
                    json.dumps({"workflow_status": "enviada", "action": "send"}),
                ),
            )
            delivery_event = database.execute(
                "SELECT MAX(id) FROM audit WHERE quote_id=?", (quote_id,)
            ).fetchone()[0]
            database.execute(
                """INSERT INTO audit(quote_id,action,at,before)
                VALUES(?, 'actualizar_plazo', ?, ?)""",
                (
                    quote_id,
                    "2026-12-12T12:00:00+00:00",
                    json.dumps({"due_date": "2026-12-10"}),
                ),
            )
        listing = seller.get("/").text
        self.assertIn("Plazo / cumplimiento", listing)
        self.assertIn("En plazo", listing)
        self.assertIn("Entregada el 10-12-2026", listing)
        with self.app.app_context(), connection() as database:
            database.execute(
                "UPDATE audit SET at='2026-12-12T02:00:00+00:00' WHERE id=?",
                (delivery_event,),
            )
        listing = seller.get("/").text
        self.assertIn("Fuera de plazo", listing)
        self.assertIn("1 día de atraso", listing)

    def test_admin_and_estimator_drafts_wait_for_creator_confirmation(self):
        admin, admin_token = self.login("admin", "AdminPassword123!")
        estimator, estimator_token = self.login("jean")
        for creator, token, other, other_token in (
            (admin, admin_token, estimator, estimator_token),
            (estimator, estimator_token, admin, admin_token),
        ):
            self.assertIn("Guardar borrador y revisar", creator.get("/new").text)
            response = creator.post(
                "/new",
                data={
                    "csrf": token,
                    "intent": "review",
                    "cliente": "Cliente en revisión",
                    "descripcion": "Requerimiento pendiente de confirmar",
                    "client_contact_name": "Contacto Cliente",
                    "client_contact_position": "Ingeniero de proyectos",
                    "client_email": "contacto@cliente.cl",
                },
            )
            self.assertEqual(response.status_code, 302)
            url = response.headers["Location"]
            page = creator.get(url).text
            edit_actions, send_actions = page.split('class="quote-record-actions"', 1)[
                1
            ].split('data-action-group="document"', 1)
            self.assertIn("Editar solicitud", edit_actions)
            self.assertNotIn("Confirmar y enviar a cotización", edit_actions)
            self.assertIn(
                "Confirmar y enviar a cotización", send_actions.split("</div>", 1)[0]
            )
            self.assertEqual(page.count("Editar solicitud"), 1)
            self.assertEqual(page.count("Confirmar y enviar a cotización"), 1)
            self.assertEqual(other.get(url).status_code, 403)
            self.assertNotIn(f'href="{url}"', other.get("/").text)
            self.assertEqual(
                other.post(
                    f"{url}/submission",
                    data={"csrf": other_token, "action": "submit", "version": 1},
                ).status_code,
                403,
            )
            self.assertEqual(
                creator.post(
                    f"{url}/submission",
                    data={"csrf": token, "action": "submit", "version": 1},
                ).status_code,
                302,
            )
            self.assertEqual(other.get(url).status_code, 200)
            self.assertIn(f'href="{url}"', estimator.get("/").text)
            confirmed = creator.get(url).text
            self.assertIn("Volver a borrador", confirmed)
            self.assertNotIn("Editar solicitud", confirmed)
            self.assertEqual(admin.get(f"{url}/edit").status_code, 403)
            if creator is admin:
                self.assertEqual(
                    admin.post(
                        f"{url}/reassign",
                        data={
                            "csrf": admin_token,
                            "estimator_id": self.user_ids["jean"],
                        },
                    ).status_code,
                    302,
                )
                milestone = admin.get(url).text.split('id="milestone-taken"', 1)[1]
                milestone = milestone.split("</li>", 1)[0]
                self.assertIn("Cotizador asignado:", milestone)
                self.assertIn("Asignado por admin", milestone)
                self.assertEqual(milestone.count("Asignación actual"), 1)
                self.assertIn("Fecha:", milestone)
            else:
                self.assertEqual(
                    estimator.post(
                        f"{url}/take", data={"csrf": estimator_token}
                    ).status_code,
                    302,
                )
            self.assertEqual(
                admin.post(
                    f"{url}/submission",
                    data={"csrf": admin_token, "action": "withdraw", "version": 2},
                ).status_code,
                302,
            )
            self.assertIn("Confirmar y enviar a cotización", creator.get(url).text)

    def test_comment_alerts_group_by_quote_and_are_read_per_recipient(self):
        quote_id, seller, seller_token, estimator, estimator_token = (
            self.create_and_take_request()
        )

        admin, admin_token = self.login("admin", "AdminPassword123!")
        quote_url = f"/quote/{quote_id}"
        for body in ("Primer comentario", "Segundo comentario"):
            response = seller.post(
                f"{quote_url}/comments", data={"csrf": seller_token, "body": body}
            )
            self.assertEqual(response.status_code, 302)
        self.assertNotIn("Comentario interno (2)", seller.get("/").text)
        for recipient in (admin, estimator):
            self.assertIn("Comentario interno (2) · vendedor", recipient.get("/").text)
            self.assertIn(
                f'href="{quote_url}#comentarios-internos"', recipient.get("/").text
            )
        with self.app.app_context(), connection() as database:
            event = database.execute(
                """SELECT MAX(id) FROM audit
                WHERE quote_id=? AND action='comentar_cotizacion'""",
                (quote_id,),
            ).fetchone()[0]
        self.assertEqual(
            seller.post(
                f"/alerts/{event}/read", data={"csrf": seller_token}
            ).status_code,
            404,
        )
        self.assertEqual(
            estimator.post(
                f"/alerts/{event}/read", data={"csrf": estimator_token}
            ).status_code,
            302,
        )
        self.assertNotIn("Comentario interno ·", estimator.get("/").text)
        self.assertNotIn("Comentario interno (2)", estimator.get("/").text)
        self.assertIn("Comentario interno (2)", admin.get("/").text)
        for author, token in ((admin, admin_token), (estimator, estimator_token)):
            response = author.post(
                f"{quote_url}/comments",
                data={"csrf": token, "body": "Respuesta al vendedor"},
            )
            self.assertEqual(response.status_code, 302)
        self.assertIn("Comentario interno (2) · jean", seller.get("/").text)

    def test_information_delivery_and_correction_cycle(self):
        quote_id, seller, seller_token, estimator, estimator_token = (
            self.create_and_take_request()
        )

        estimator_detail = estimator.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertIn('value="need_info"', estimator_detail)
        self.assertIn('id="information-request"', estimator_detail)
        self.assertIn('href="/commercial-offer-template"', estimator_detail)
        seller_detail = seller.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertNotIn('value="need_info"', seller_detail)

        self.assertEqual(seller.get("/commercial-offer-template").status_code, 403)
        template = estimator.get("/commercial-offer-template")
        self.assertEqual(template.status_code, 200)
        self.assertEqual(
            hashlib.sha256(template.data).hexdigest(),
            "3e48cf219b9f97db814298a4fe68823fd8f89b0b80bfd90d7dada7868d0cc96b",
        )
        template.close()

        information = estimator.post(
            f"/quote/{quote_id}/request-workflow",
            data={
                "csrf": estimator_token,
                "action": "need_info",
                "body": "Indicar dirección final de entrega.",
            },
        )
        self.assertEqual(information.status_code, 302)
        waiting_detail = estimator.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertNotIn('value="need_info"', waiting_detail)
        admin, admin_token = self.login("admin", "AdminPassword123!")
        admin_alerts = admin.get("/").get_data(as_text=True)
        self.assertIn("Información solicitada", admin_alerts)
        self.assertIn(f'href="/quote/{quote_id}#information-response"', admin_alerts)
        response = admin.post(
            f"/quote/{quote_id}/request-workflow",
            data={
                "csrf": admin_token,
                "action": "resume",
                "body": "Entregar en bodega central del cliente.",
            },
        )
        self.assertEqual(response.status_code, 302)
        estimator_alerts = estimator.get("/").get_data(as_text=True)
        self.assertIn("Información recibida", estimator_alerts)
        self.assertIn(f'href="/quote/{quote_id}/commercial"', estimator_alerts)

        invalid = estimator.post(
            f"/quote/{quote_id}/deliver",
            data={
                "csrf": estimator_token,
                "file": (BytesIO(b"%PDF"), "oferta.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(invalid.status_code, 400)
        for client in (seller, admin):
            self.assertNotIn(
                "Pedir modificación",
                client.get(f"/quote/{quote_id}").get_data(as_text=True),
            )

        saved = estimator.post(
            f"/quote/{quote_id}/commercial",
            data={
                "csrf": estimator_token,
                "version": "1",
                "item_kind": "producto",
                "item_description": "Equipo principal",
                "item_details": "",
                "item_quantity": "1",
                "item_unit_price": "100",
                "item_discount": "0",
            },
        )
        self.assertEqual(saved.status_code, 302)
        pdf_url = f"/quote/{quote_id}/pdf"
        self.assertEqual(seller.get(pdf_url).status_code, 403)
        self.assertNotIn(
            "offer-flow-panel", seller.get(f"/quote/{quote_id}").get_data(as_text=True)
        )

        delivered = estimator.post(
            f"/quote/{quote_id}/deliver",
            data={
                "csrf": estimator_token,
                "body": "Oferta preparada según antecedentes recibidos.",
                "file": (BytesIO(self.template_content), "oferta_cliente.docx"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(delivered.status_code, 302)
        delivered.request.environ["wsgi.input"].close()
        delivered.close()

        with self.app.app_context(), connection() as database:
            quote = database.execute(
                "SELECT request_status,data FROM quotes WHERE id=?", (quote_id,)
            ).fetchone()
            first_delivery = database.execute(
                "SELECT * FROM quote_deliveries WHERE quote_id=?", (quote_id,)
            ).fetchone()
            comment_count = database.execute(
                "SELECT count(*) FROM quote_comments WHERE quote_id=?", (quote_id,)
            ).fetchone()[0]
            expected_quote_date = local_today().isoformat()
        self.assertEqual(quote["request_status"], "entregada")
        self.assertEqual(json.loads(quote["data"])["fecha"], expected_quote_date)
        self.assertEqual(json.loads(quote["data"])["estado"], "")
        self.assertEqual(first_delivery["delivered_by"], self.user_ids["jean"])
        self.assertGreaterEqual(comment_count, 3)

        estimator_detail = estimator.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertNotIn(f'href="/quote/{quote_id}/edit"', estimator_detail)
        self.assertNotIn(f'href="/quote/{quote_id}/commercial"', estimator_detail)
        self.assertEqual(estimator.get(f"/quote/{quote_id}/edit").status_code, 403)
        self.assertEqual(
            estimator.get(f"/quote/{quote_id}/commercial").status_code,
            403,
        )

        seller_detail = seller.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertIn("Oferta lista para el vendedor", seller_detail)
        with self.app.app_context(), connection() as database:
            delivery_event_id = database.execute(
                """SELECT MAX(id) FROM audit
                WHERE quote_id=? AND action='entregar_oferta'""",
                (quote_id,),
            ).fetchone()[0]
        read_url = f"/alerts/{delivery_event_id}/read"
        self.assertIn(f'action="{read_url}"', seller_detail)
        self.assertEqual(
            admin.post(read_url, data={"csrf": admin_token}).status_code, 302
        )
        self.assertEqual(
            seller.post(read_url, data={"csrf": seller_token}).status_code, 302
        )
        seller_detail = seller.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertNotIn(f'action="{read_url}"', seller_detail)
        self.assertIn(f'<dialog id="quote-correction-{quote_id}"', seller_detail)
        self.assertIn(f'class="btn" href="{pdf_url}"', seller_detail)
        self.assertNotIn("La oferta está disponible para descarga.", seller_detail)
        self.assertIn("Entregas realizadas", seller_detail)
        seller_list = seller.get("/").get_data(as_text=True)
        self.assertIn("Sin plazo definido", seller_list)
        self.assertIn(f'<dialog id="quote-correction-{quote_id}"', seller_list)
        self.assertIn(f'href="{pdf_url}">Descargar PDF</a>', seller_list)
        self.assertNotIn(
            "Pedir modificación", estimator.get("/").get_data(as_text=True)
        )
        self.assertNotIn("Descargar última oferta Word", seller_detail)
        self.assertIn("oferta_cliente.docx", seller_detail)
        for client in (seller, admin):
            detail = client.get(f"/quote/{quote_id}").get_data(as_text=True)
            self.assertIn("Pedir modificación", detail)
            self.assertIn(f'action="/quote/{quote_id}/request-workflow"', detail)
            self.assertNotIn(
                "Pedir modificación", client.get("/dashboard").get_data(as_text=True)
            )
        self.assertNotIn("Pedir modificación", estimator_detail)
        download = seller.get(
            f"/quote/{quote_id}/attachments/{first_delivery['attachment_id']}"
        )
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.data, self.template_content)
        download.close()

        correction = seller.post(
            f"/quote/{quote_id}/request-workflow",
            data={
                "csrf": seller_token,
                "action": "correction",
                "body": "Corregir plazo de entrega a seis semanas.",
            },
        )
        self.assertEqual(correction.status_code, 302)
        self.assertTrue(correction.location.endswith(f"/quote/{quote_id}"))
        corrected_detail = seller.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertNotIn("Pedir modificación", corrected_detail)
        self.assertNotIn(f'href="{pdf_url}"', corrected_detail)
        self.assertIn("disabled>Descargar oferta PDF", corrected_detail)
        self.assertEqual(seller.get(pdf_url).status_code, 403)
        self.assertEqual(admin.get(pdf_url).status_code, 403)
        self.assertNotIn(f'href="{pdf_url}"', seller.get("/").get_data(as_text=True))
        self.assertIn("Continuar corrección", estimator.get("/").get_data(as_text=True))
        estimator_detail = estimator.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertIn(f'href="/quote/{quote_id}/edit"', estimator_detail)
        self.assertIn("Detalle comercial", estimator_detail)
        self.assertNotIn("Información que falta", estimator_detail)
        self.assertIn("Solicitar información", estimator_detail)
        self.assertIn('id="comentarios-internos"', estimator_detail)
        self.assertIn("Corregir plazo de entrega a seis semanas.", estimator_detail)
        self.assertIn("Corrección solicitada", estimator_detail)
        with self.app.app_context(), connection() as database:
            correction_event_id = database.execute(
                """SELECT MAX(id) FROM audit
                WHERE quote_id=? AND action='solicitar_correccion'""",
                (quote_id,),
            ).fetchone()[0]
        read_correction_url = f"/alerts/{correction_event_id}/read"
        self.assertIn(f'action="{read_correction_url}"', estimator_detail)
        read_correction = estimator.post(
            read_correction_url, data={"csrf": estimator_token}, follow_redirects=True
        )
        self.assertIn("Avisos marcados como leídos", read_correction.text)
        self.assertNotIn(f'action="{read_correction_url}"', read_correction.text)
        self.assertIn("Corrección pendiente", read_correction.text)
        self.assertEqual(estimator.get(f"/quote/{quote_id}/edit").status_code, 200)
        self.assertEqual(
            estimator.get(f"/quote/{quote_id}/commercial").status_code,
            200,
        )
        corrected = estimator.post(
            f"/quote/{quote_id}/deliver",
            data={
                "csrf": estimator_token,
                "body": "Se corrige el plazo solicitado.",
                "file": (BytesIO(self.template_content), "oferta_cliente_rev1.docx"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(corrected.status_code, 409)
        corrected.request.environ["wsgi.input"].close()
        corrected.close()
        for client, token, action in (
            (estimator, estimator_token, "submit"),
            (admin, admin_token, "approve"),
            (estimator, estimator_token, "send"),
        ):
            self.assertEqual(seller.get(pdf_url).status_code, 403)
            if action == "approve":
                self.assertIn("Revisar oferta", admin.get("/").get_data(as_text=True))
                self.assertNotIn(
                    "Revisar oferta", seller.get("/").get_data(as_text=True)
                )
            if action == "send":
                self.assertIn(
                    "Enviar al vendedor", estimator.get("/").get_data(as_text=True)
                )
            step = client.post(
                f"/quote/{quote_id}/workflow",
                data={"csrf": token, "action": action},
            )
            self.assertEqual(step.status_code, 302, step.get_data(as_text=True))
        self.assertIn(
            f'class="btn" href="{pdf_url}"',
            seller.get(f"/quote/{quote_id}").get_data(as_text=True),
        )
        with patch(
            "cotizaciones.commercial.convert_docx_to_pdf",
            return_value=BytesIO(b"%PDF-1.4\n%%EOF"),
        ):
            pdf = seller.get(pdf_url)
            self.assertEqual(pdf.status_code, 200)
            pdf.close()
        with self.app.app_context(), connection() as database:
            status = database.execute(
                "SELECT request_status FROM quotes WHERE id=?", (quote_id,)
            ).fetchone()[0]
            deliveries = database.execute(
                "SELECT count(*) FROM quote_deliveries WHERE quote_id=?", (quote_id,)
            ).fetchone()[0]
        self.assertEqual(status, "entregada")
        self.assertEqual(deliveries, 1)

        with self.app.app_context(), connection() as database:
            expired_at = iso(now() - timedelta(hours=25))
            database.execute(
                "UPDATE quotes SET sent_at=? WHERE id=?", (expired_at, quote_id)
            )
            database.execute(
                """UPDATE quote_deliveries SET delivered_at=?
                WHERE id=(SELECT MAX(id) FROM quote_deliveries WHERE quote_id=?)""",
                (expired_at, quote_id),
            )
        expired_detail = seller.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertNotIn("Pedir modificación", expired_detail)
        expired = seller.post(
            f"/quote/{quote_id}/request-workflow",
            data={
                "csrf": seller_token,
                "action": "correction",
                "body": "Este cambio llegó fuera de plazo.",
            },
        )
        self.assertEqual(expired.status_code, 403)

        # The approval workflow can send an offer without uploading a delivery file.
        with self.app.app_context(), connection() as database:
            database.execute(
                "UPDATE quotes SET sent_at=?,workflow_status='enviada' WHERE id=?",
                (iso(), quote_id),
            )
        self.assertIn(
            "Pedir modificación", admin.get(f"/quote/{quote_id}").get_data(as_text=True)
        )
        admin_correction = admin.post(
            f"/quote/{quote_id}/request-workflow",
            data={
                "csrf": admin_token,
                "action": "correction",
                "body": "Ajustar plazo.",
            },
        )
        self.assertEqual(admin_correction.status_code, 302)


if __name__ == "__main__":
    unittest.main()

import json
import os
import tempfile
import unittest

from werkzeug.security import generate_password_hash

from cotizaciones import create_app
from cotizaciones.db import connection


class PhaseFiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": os.path.join(cls.tmp.name, "test.db"),
                "UPLOAD_FOLDER": os.path.join(cls.tmp.name, "attachments"),
                "ADMIN_PASSWORD": "AdminPassword123!",
                "SECRET_KEY": "phase-five-test-secret",
            }
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        with self.app.app_context(), connection() as database:
            database.execute("DELETE FROM audit")
            database.execute("DELETE FROM quotes")
            database.execute("DELETE FROM client_estimators")
            database.execute("DELETE FROM clients")
            database.execute("DELETE FROM login_attempts")
            database.execute("DELETE FROM users WHERE role!='admin'")
            user_ids = {}
            for username in ("vendedor", "jean", "emilio"):
                cursor = database.execute(
                    "INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                    (
                        username,
                        generate_password_hash("UserPassword123!"),
                        "usuario",
                    ),
                )
                user_ids[username] = cursor.lastrowid
            database.executemany(
                "INSERT INTO quote_estimators(user_id) VALUES(?)",
                [(user_ids["jean"],), (user_ids["emilio"],)],
            )
        self.user_ids = user_ids

    def login(self, username, password="UserPassword123!"):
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

    def create_request(self):
        seller, token = self.login("vendedor")
        response = seller.post(
            "/new",
            data={
                "csrf": token,
                "solicitud": "2026-11-17",
                "cliente": "Cliente asignación",
                "descripcion": "Preparar cotización de instrumentación.",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "contacto@cliente.cl",
            },
        )
        self.assertEqual(response.status_code, 302)
        return int(response.headers["Location"].rsplit("/", 1)[-1])

    def test_estimator_takes_request_atomically_and_admin_reassigns_it(self):
        quote_id = self.create_request()
        jean, jean_token = self.login("jean")
        emilio, emilio_token = self.login("emilio")

        jean_inbox = jean.get("/").get_data(as_text=True)
        self.assertIn("Cliente asignación", jean_inbox)
        actions_trigger = f'popovertarget="quote-actions-{quote_id}"'
        actions_menu = (
            f'id="quote-actions-{quote_id}" class="user-actions-popover" popover'
        )
        self.assertNotIn(actions_trigger, jean_inbox)
        self.assertNotIn(actions_menu, jean_inbox)
        take_form = f'<form method="post" action="/quote/{quote_id}/take"'
        self.assertIn(take_form, jean_inbox)
        taken = jean.post(f"/quote/{quote_id}/take", data={"csrf": jean_token})
        self.assertEqual(taken.status_code, 302)
        assigned_inbox = jean.get("/").get_data(as_text=True)
        self.assertIn(actions_trigger, assigned_inbox)
        self.assertIn(actions_menu, assigned_inbox)
        self.assertIn(
            f'href="/quote/{quote_id}" aria-label="Ver cotización', assigned_inbox
        )
        self.assertNotIn(take_form, assigned_inbox)

        with self.app.app_context(), connection() as database:
            quote = database.execute(
                "SELECT estimator_id,taken_at,request_status FROM quotes WHERE id=?",
                (quote_id,),
            ).fetchone()
            event = database.execute(
                "SELECT action,after FROM audit WHERE quote_id=? ORDER BY id DESC",
                (quote_id,),
            ).fetchone()
        self.assertEqual(quote["estimator_id"], self.user_ids["jean"])
        self.assertIsNotNone(quote["taken_at"])
        self.assertEqual(quote["request_status"], "en_cotizacion")
        self.assertEqual(event["action"], "tomar_solicitud")
        self.assertEqual(json.loads(event["after"])["estimator"], "jean")

        jean_detail = jean.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertIn("Datos generales", jean_detail)
        self.assertIn("Detalle comercial", jean_detail)
        self.assertIn("Edición asignada al cotizador", jean_detail)
        self.assertEqual(jean.get(f"/quote/{quote_id}/edit").status_code, 200)
        self.assertEqual(
            jean.get(f"/quote/{quote_id}/commercial").status_code,
            200,
        )

        conflict = emilio.post(f"/quote/{quote_id}/take", data={"csrf": emilio_token})
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(emilio.get(f"/quote/{quote_id}").status_code, 200)
        self.assertIn("Cliente asignación", emilio.get("/").get_data(as_text=True))

        admin, admin_token = self.login("admin", "AdminPassword123!")
        admin_detail = admin.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertIn("Datos generales", admin_detail)
        self.assertIn("Detalle comercial", admin_detail)
        blocked_role_change = admin.post(
            f"/users/{self.user_ids['jean']}/role",
            data={"csrf": admin_token, "role": "usuario"},
        )
        self.assertEqual(blocked_role_change.status_code, 400)
        reassigned = admin.post(
            f"/quote/{quote_id}/reassign",
            data={
                "csrf": admin_token,
                "estimator_id": str(self.user_ids["emilio"]),
            },
        )
        self.assertEqual(reassigned.status_code, 302)
        self.assertEqual(jean.get(f"/quote/{quote_id}").status_code, 200)
        emilio_detail = emilio.get(f"/quote/{quote_id}")
        self.assertEqual(emilio_detail.status_code, 200)
        self.assertIn("emilio", emilio_detail.get_data(as_text=True))

        unassigned = admin.post(
            f"/quote/{quote_id}/reassign",
            data={"csrf": admin_token, "estimator_id": ""},
        )
        self.assertEqual(unassigned.status_code, 302)
        with self.app.app_context(), connection() as database:
            quote = database.execute(
                "SELECT estimator_id,taken_at,request_status FROM quotes WHERE id=?",
                (quote_id,),
            ).fetchone()
        self.assertIsNone(quote["estimator_id"])
        self.assertIsNone(quote["taken_at"])
        self.assertEqual(quote["request_status"], "pendiente_asignacion")

    def test_admin_can_promote_existing_user_to_estimator_role(self):
        admin, token = self.login("admin", "AdminPassword123!")
        response = admin.post(
            f"/users/{self.user_ids['vendedor']}/role",
            data={"csrf": token, "role": "cotizador"},
        )
        self.assertEqual(response.status_code, 302)
        promoted, _ = self.login("vendedor")
        users_page = promoted.get("/users")
        self.assertEqual(users_page.status_code, 403)
        with self.app.app_context(), connection() as database:
            membership = database.execute(
                "SELECT 1 FROM quote_estimators WHERE user_id=?",
                (self.user_ids["vendedor"],),
            ).fetchone()
        self.assertIsNotNone(membership)

    def test_strategic_client_routes_only_to_primary_and_allows_transfer(self):
        quote_id = self.create_request()
        with self.app.app_context(), connection() as database:
            client_id = database.execute(
                """INSERT INTO clients(name,created_at,updated_at)
                VALUES('Cuenta estratégica','','')"""
            ).lastrowid
            database.execute(
                """INSERT INTO client_estimators(client_id,user_id,is_primary)
                VALUES(?,?,1)""",
                (client_id, self.user_ids["jean"]),
            )
            database.execute(
                "UPDATE quotes SET client_id=?,target_estimator_id=? WHERE id=?",
                (client_id, self.user_ids["jean"], quote_id),
            )
        jean, jean_token = self.login("jean")
        emilio, emilio_token = self.login("emilio")
        jean_list = jean.get("/").get_data(as_text=True)
        self.assertIn(f"/quote/{quote_id}/take", jean_list)
        self.assertIn("Tu cartera", jean_list)
        self.assertIn("Tomar de mi cartera", jean_list)
        self.assertIn(
            "Revisar solicitud de mi cartera",
            jean.get("/notifications").get_data(as_text=True),
        )
        self.assertIn(
            f"/quote/{quote_id}/take",
            jean.get("/?vista=atencion").get_data(as_text=True),
        )
        self.assertNotIn(
            f"/quote/{quote_id}/take", emilio.get("/").get_data(as_text=True)
        )
        self.assertEqual(emilio.get(f"/quote/{quote_id}").status_code, 403)
        self.assertEqual(
            emilio.post(
                f"/quote/{quote_id}/take", data={"csrf": emilio_token}
            ).status_code,
            403,
        )
        transfer = jean.post(
            f"/quote/{quote_id}/transfer",
            data={"csrf": jean_token, "estimator_id": self.user_ids["emilio"]},
        )
        self.assertEqual(transfer.status_code, 302)
        self.assertEqual(jean.get(f"/quote/{quote_id}").status_code, 403)
        pending_detail = emilio.get(f"/quote/{quote_id}")
        self.assertEqual(pending_detail.status_code, 200)
        pending_html = pending_detail.get_data(as_text=True)
        self.assertIn("Dirigida a: <b>emilio</b>", pending_html)
        self.assertIn("Derivado por <b>jean</b> a <b>emilio</b>", pending_html)
        notifications = emilio.get("/notifications").get_data(as_text=True)
        self.assertIn("Solicitud dirigida a ti", notifications)
        self.assertIn("Solicitud derivada para tomar", notifications)
        self.assertEqual(
            emilio.post(
                f"/quote/{quote_id}/take", data={"csrf": emilio_token}
            ).status_code,
            302,
        )
        taken_html = emilio.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertIn("Cotizador asignado: <b>emilio</b>", taken_html)
        self.assertIn("Derivado por <b>jean</b> a <b>emilio</b>", taken_html)
        self.assertEqual(
            emilio.post(
                f"/quote/{quote_id}/transfer",
                data={"csrf": emilio_token, "estimator_id": self.user_ids["jean"]},
            ).status_code,
            302,
        )
        returned_html = jean.get(f"/quote/{quote_id}").get_data(as_text=True)
        self.assertIn("Cotizador anterior: <b>emilio</b>", returned_html)
        self.assertIn("Derivado por <b>emilio</b> a <b>jean</b>", returned_html)
        with self.app.app_context(), connection() as database:
            quote = database.execute(
                """SELECT estimator_id,target_estimator_id,request_status
                FROM quotes WHERE id=?""",
                (quote_id,),
            ).fetchone()
        self.assertIsNone(quote["estimator_id"])
        self.assertEqual(quote["target_estimator_id"], self.user_ids["jean"])
        self.assertEqual(quote["request_status"], "pendiente_asignacion")

    def test_client_without_primary_is_available_to_both_estimators(self):
        with self.app.app_context(), connection() as database:
            client_id = database.execute(
                """INSERT INTO clients(name,created_at,updated_at)
                VALUES('Cuenta abierta','','')"""
            ).lastrowid
            database.execute(
                "INSERT INTO client_sellers(client_id,user_id) VALUES(?,?)",
                (client_id, self.user_ids["vendedor"]),
            )
        seller, seller_token = self.login("vendedor")
        created = seller.post(
            "/new",
            data={
                "csrf": seller_token,
                "client_id": str(client_id),
                "solicitud": "2026-11-17",
                "descripcion": "Preparar una oferta para la cuenta abierta.",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Compras",
                "client_email": "contacto@cliente.cl",
                "business_shared": "no",
            },
        )
        self.assertEqual(created.status_code, 302)
        quote_id = int(created.headers["Location"].rsplit("/", 1)[-1])
        jean, jean_token = self.login("jean")
        emilio, emilio_token = self.login("emilio")
        for estimator in (jean, emilio):
            listing = estimator.get("/").get_data(as_text=True)
            self.assertIn(f"/quote/{quote_id}/take", listing)
            self.assertIn("Disponible para ambos", listing)
            self.assertNotIn("Tomar de mi cartera", listing)
            self.assertIn(
                f"/quote/{quote_id}/take",
                estimator.get("/?vista=atencion").get_data(as_text=True),
            )
            detail = estimator.get(f"/quote/{quote_id}").get_data(as_text=True)
            self.assertIn("Disponible para ambos", detail)
            notices = estimator.get("/notifications").get_data(as_text=True)
            self.assertIn("Solicitud disponible para cotizadores", notices)
            self.assertIn("Revisar solicitud disponible", notices)
        self.assertEqual(
            jean.post(f"/quote/{quote_id}/take", data={"csrf": jean_token}).status_code,
            302,
        )
        self.assertEqual(emilio.get(f"/quote/{quote_id}").status_code, 403)
        self.assertEqual(
            emilio.post(
                f"/quote/{quote_id}/take", data={"csrf": emilio_token}
            ).status_code,
            409,
        )

    def test_admin_can_return_derived_pending_request_to_client_primary(self):
        quote_id = self.create_request()
        with self.app.app_context(), connection() as database:
            client_id = database.execute(
                """INSERT INTO clients(name,created_at,updated_at)
                VALUES('Cuenta para reasignar','','')"""
            ).lastrowid
            database.execute(
                """INSERT INTO client_estimators(client_id,user_id,is_primary)
                VALUES(?,?,1)""",
                (client_id, self.user_ids["jean"]),
            )
            database.execute(
                "UPDATE quotes SET client_id=?,target_estimator_id=? WHERE id=?",
                (client_id, self.user_ids["emilio"], quote_id),
            )
        admin, token = self.login("admin", "AdminPassword123!")
        response = admin.post(
            f"/quote/{quote_id}/reassign",
            data={"csrf": token, "estimator_id": ""},
        )
        self.assertEqual(response.status_code, 302)
        with self.app.app_context(), connection() as database:
            quote = database.execute(
                "SELECT target_estimator_id FROM quotes WHERE id=?", (quote_id,)
            ).fetchone()
        self.assertEqual(quote["target_estimator_id"], self.user_ids["jean"])


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
from pathlib import Path

from cotizaciones import create_app
from cotizaciones import whatsapp as wa
from cotizaciones.db import connection


class WhatsAppTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = create_app(
            dict(
                TESTING=True,
                DATABASE_PATH=str(Path(tmp.name) / "test.db"),
                ADMIN_PASSWORD="TestAdmin1234!",
                SECRET_KEY="test",
            )
        )
        ctx = app.app_context()
        ctx.push()
        self.addCleanup(ctx.pop)
        self.app = app
        with connection() as db:
            admin = db.execute(
                "SELECT id FROM users WHERE access_role='superadmin'"
            ).fetchone()[0]
            for uid, phone in [(81, "+56 9 1234 5678"), (82, "987654321")]:
                db.execute(
                    """INSERT INTO users
                    (id,username,password_hash,role,access_role,phone)
                           VALUES(?,?,'hash','usuario','vendedor',?)""",
                    (uid, str(uid), phone),
                )
        self.admin = self.client(admin)
        self.seller = self.client(81)
        self.url = "/users/81/whatsapp"
        self.assertEqual(
            self.admin.post(
                self.url, data=dict(action="save", csrf="csrf", read="on")
            ).status_code,
            302,
        )

    def client(self, uid):
        client = self.app.test_client()
        with client.session_transaction() as s:
            s.update(user_id=uid, csrf="csrf")
        return client

    def verify(self):
        code = wa.issue_code("56912345678")
        self.assertTrue(code)
        self.assertIsNone(wa.issue_code("912345678"))
        self.assertIn(b"one-time-code", self.seller.get("/mi-whatsapp").data)
        self.assertEqual(
            self.seller.post(
                "/mi-whatsapp", data=dict(csrf="csrf", code=code)
            ).status_code,
            302,
        )
        with connection() as db:
            self.assertEqual(wa.resolve_sender(db, "912345678", "read"), 81)
            self.assertIsNone(wa.resolve_sender(db, "912345678", "create"))
            self.assertFalse(wa.confirm(db, 81, code))
            self.assertIsNone(wa.get_link(db, 81)["code_hash"])

    def test_verification_and_permissions(self):
        self.assertIn(b"WhatsApp", self.admin.get("/users/81/edit").data)
        with connection() as db:
            self.assertIsNone(wa.resolve_sender(db, "912345678", "read"))
        self.verify()
        self.admin.post(self.url, data=dict(action="save", csrf="csrf", create="on"))
        with connection() as db:
            self.assertEqual(wa.resolve_sender(db, "912345678", "create"), 81)
            self.assertIsNone(wa.resolve_sender(db, "912345678", "read"))
            self.assertIsNone(wa.resolve_sender(db, "987654321", "create"))
        self.seller.post("/mi-whatsapp", data=dict(csrf="csrf", action="revoke"))
        with connection() as db:
            self.assertIsNone(wa.get_link(db, 81))
            self.assertTrue(
                db.execute(
                    "SELECT 1 FROM whatsapp_events WHERE action='revoked'"
                ).fetchone()
            )

    def test_invalid_ambiguous_and_access(self):
        for phone in ("", "12345678", "+56 2 1234 5678", "bad"):
            self.assertIsNone(wa.issue_code(phone))
        self.assertEqual(
            self.seller.post(
                self.url, data=dict(csrf="csrf", action="revoke")
            ).status_code,
            403,
        )
        self.assertEqual(
            self.admin.post(self.url, data=dict(action="revoke")).status_code, 400
        )
        self.verify()
        with connection() as db:
            db.execute("UPDATE users SET phone='912345678' WHERE id=82")
            self.assertIsNone(wa.resolve_sender(db, "912345678", "read"))
        self.assertEqual(
            self.admin.post(
                "/users/82/whatsapp", data=dict(action="save", csrf="csrf", read="on")
            ).status_code,
            400,
        )

    def test_expiry_and_limit(self):
        code = wa.issue_code("912345678")
        with connection() as db:
            for _ in range(5):
                self.assertFalse(wa.confirm(db, 81, "wrong"))
            self.assertFalse(wa.confirm(db, 81, code))
            db.execute("UPDATE whatsapp_links SET expires_at=1")
        code = wa.issue_code("912345678")
        with connection() as db:
            db.execute("UPDATE whatsapp_links SET expires_at=1")
            self.assertFalse(wa.confirm(db, 81, code))

    def test_deactivation(self):
        self.verify()
        self.assertEqual(
            self.admin.post(
                "/users/81/access/disable", data=dict(csrf="csrf")
            ).status_code,
            302,
        )
        with connection() as db:
            self.assertIsNone(wa.get_link(db, 81))

    def test_phone_change(self):
        self.verify()
        self.assertEqual(
            self.admin.post(
                "/users/81/profile",
                data=dict(
                    csrf="csrf",
                    first_name="A",
                    last_name="B",
                    email="ab@example.org",
                    phone="912345679",
                    role="vendedor",
                ),
            ).status_code,
            302,
        )
        with connection() as db:
            self.assertIsNone(wa.get_link(db, 81))

    def test_change_role(self):
        self.verify()
        response = self.admin.post(
            "/users/81/role", data=dict(csrf="csrf", role="cotizador")
        )
        self.assertEqual(response.status_code, 302)
        with connection() as db:
            self.assertIsNone(wa.get_link(db, 81))

    def test_other_seller_cannot_confirm(self):
        code = wa.issue_code("912345678")
        self.client(82).post("/mi-whatsapp", data=dict(csrf="csrf", code=code))
        with connection() as db:
            self.assertIsNone(wa.resolve_sender(db, "912345678", "read"))
            self.assertIsNone(wa.resolve_sender(db, "987654321", "read"))

    def ask(self, client, message, **kwargs):
        response = client.post(
            "/whatsapp/simulador", data=dict(csrf="csrf", message=message, **kwargs)
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        return (
            response.get_data(as_text=True)
            .split('role="log">')[1]
            .split('class="wa-compose"')[0]
            .split("</div>")[-3]
        )

    def test_simulator_profiles(self):
        self.assertIn(
            "En cotización", self.ask(self.admin, "ITS-SOL-000458", profile="ana")
        )
        self.assertEqual(
            self.ask(self.admin, "ITS-SOL-000458", profile="leo"),
            self.ask(self.admin, "ITS-SOL-999999", profile="leo"),
        )
        self.assertIn(
            "Emitida", self.ask(self.admin, "Cotizaciones listas", profile="leo")
        )
        self.assertIn(
            "Requiere información", self.ask(self.admin, "Cliente Clinica Norte")
        )
        self.assertNotIn("000444", self.ask(self.admin, "Esta semana"))
        self.assertIn(
            "000458", self.ask(self.admin, "¿Qué tengo pendiente de Banco Sur?")
        )

    def test_simulator_guards(self):
        url = "/whatsapp/simulador"
        self.assertEqual(self.seller.get(url).status_code, 403)
        self.assertEqual(self.admin.post(url, data=dict(message="x")).status_code, 400)
        self.verify()
        self.assertEqual(
            self.seller.post(url, data=dict(csrf="csrf", profile="leo")).status_code,
            403,
        )
        self.admin.post(self.url, data=dict(action="save", csrf="csrf", create="on"))
        self.assertEqual(self.seller.get(url).status_code, 403)

    def test_real_scope_and_changes(self):
        from cotizaciones.db import iso

        self.verify()
        with connection() as db:
            for num, uid, state in [
                ("ITS-COT-000111", 81, "registrada"),
                ("ITS-SOL-000222", 82, "registrada"),
                ("ITS-LEG-000333", 81, "registrada"),
                ("ITS-SOL-000444", 81, "borrador_solicitud"),
                ("ITS-SOL-000555", 82, "registrada"),
            ]:
                db.execute(
                    """INSERT INTO quotes(number,owner_id,request_status,
                data,created_at,last_user_edit_at) VALUES(?,?,?,?,?,?)""",
                    (
                        num,
                        uid,
                        state,
                        '{"cliente":"Banco Sur","vendedor":"81"}',
                        iso(),
                        iso(),
                    ),
                )
        answer = self.ask(self.seller, "Cliente Banco Sur")
        self.assertIn("ITS-COT-000111", answer)
        for number in ("000222", "000333", "000444", "000555"):
            self.assertNotIn(number, answer)
        self.assertEqual(
            self.ask(self.seller, "ITS-SOL-000222"),
            self.ask(self.seller, "ITS-SOL-999999"),
        )
        with connection() as db:
            db.execute("UPDATE quotes SET request_status='entregada' WHERE owner_id=81")
        self.assertIn("Entregada", self.ask(self.seller, "ITS-COT-000111"))
        self.assertNotIn("000111", self.ask(self.seller, "Mis pendientes"))

    def test_paging_and_status_precedence(self):
        from cotizaciones.whatsapp_queries import demo_rows, reply

        rows = demo_rows("ana") * 2
        self.assertTrue(reply(rows, "Mis solicitudes")[1])
        self.assertIn("6–6 de 6", reply(rows, "Mis solicitudes", 1)[0])
        rows[0].update(workflow_status="rechazada", request_status="cancelada")
        self.assertIn("Rechazada", reply(rows, "ITS-SOL-000458")[0])
        self.assertNotIn("000458", reply(rows, "Mis pendientes")[0])

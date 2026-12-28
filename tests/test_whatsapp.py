import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from cotizaciones import create_app
from cotizaciones import whatsapp as wa
from cotizaciones.advance_notifications import enqueue_advance_notification
from cotizaciones.db import connection, iso
from cotizaciones.whatsapp_advance_delivery import (
    _template_payload,
    deliver_pending_advances,
)


class WhatsAppTests(unittest.TestCase):
    def test_mobile_normalizes_common_chilean_formats(self):
        for value in (
            "912345678",
            "09 1234 5678",
            "+56 9 1234 5678",
            "00569-1234-5678",
        ):
            self.assertEqual(wa.mobile(value), "+56912345678")
        for value in ("12345678", "+56 2 1234 5678", "not a phone"):
            self.assertIsNone(wa.mobile(value))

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

    def test_estimator_can_open_account_from_menu(self):
        with connection() as db:
            db.execute("UPDATE users SET access_role='cotizador' WHERE id=82")
        client = self.client(82)
        self.assertIn(b'href="/mi-whatsapp"', client.get("/biblioteca/").data)
        page = client.get("/mi-whatsapp")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Vincula el móvil", page.get_data(as_text=True))
        self.assertEqual(
            client.post(
                "/mi-whatsapp", data={"csrf": "csrf", "action": "revoke"}
            ).status_code,
            302,
        )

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

    def test_all_profiles_can_link_phone_and_manage_advance_preference(self):
        with connection() as db:
            db.execute("UPDATE users SET access_role='cotizador' WHERE id=82")
        client = self.client(82)
        page = client.get("/mi-whatsapp").get_data(as_text=True)
        self.assertIn("Vincular móvil y activar avisos", page)
        response = client.post(
            "/mi-whatsapp",
            data={
                "csrf": "csrf",
                "action": "notifications",
                "notify_advances": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        with connection() as db:
            link = db.execute(
                "SELECT * FROM whatsapp_links WHERE user_id=82"
            ).fetchone()
            self.assertEqual(link["mobile"], "+56987654321")
            self.assertEqual(link["notify_advances"], 1)
            self.assertEqual((link["can_read"], link["can_create"]), (0, 0))
        code = wa.issue_code("56987654321")
        self.assertIsNotNone(code)
        response = client.post(
            "/mi-whatsapp",
            data={"csrf": "csrf", "action": "confirm", "code": code},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("checked", client.get("/mi-whatsapp").get_data(as_text=True))
        client.post("/mi-whatsapp", data={"csrf": "csrf", "action": "notifications"})
        with connection() as db:
            link = db.execute(
                "SELECT notify_advances FROM whatsapp_links WHERE user_id=82"
            ).fetchone()
            self.assertEqual(link[0], 0)

    def test_advance_notification_queue_is_opted_in_and_deduplicated(self):
        with connection() as db:
            db.execute(
                "UPDATE whatsapp_links SET verified_at=?,notify_advances=1 "
                "WHERE user_id=81",
                ("2026-12-17T12:00:00+00:00",),
            )
            quote_id = db.execute(
                """INSERT INTO quotes(number,owner_id,created_at,last_user_edit_at,
                data,request_status) VALUES('ITS-SOL-000081',81,'now','now',?,?)""",
                ('{"cliente":"Cliente","vendedor":"81"}', "pendiente_asignacion"),
            ).lastrowid
            self.assertTrue(
                enqueue_advance_notification(
                    db,
                    quote_id,
                    "transition-1",
                    "request_received",
                    "Solicitud recibida",
                )
            )
            self.assertTrue(
                enqueue_advance_notification(
                    db,
                    quote_id,
                    "transition-1",
                    "request_received",
                    "Solicitud recibida",
                )
            )
            row = db.execute(
                "SELECT * FROM whatsapp_advance_outbox WHERE quote_id=?", (quote_id,)
            ).fetchone()
            self.assertEqual(row["recipient"], "+56912345678")
            self.assertEqual(row["state"], "pending")
            self.assertEqual(
                db.execute("SELECT count(*) FROM whatsapp_advance_outbox").fetchone()[
                    0
                ],
                1,
            )

    def test_new_submitted_quote_is_enqueued_for_advance_notification(self):
        with connection() as db:
            db.execute(
                "UPDATE whatsapp_links SET verified_at=?,notify_advances=1 "
                "WHERE user_id=81",
                (iso(),),
            )
        response = self.seller.post(
            "/new",
            data={
                "csrf": "csrf",
                "cliente": "Cliente aviso automático",
                "descripcion": "Solicitud nueva para validar el aviso.",
                "tipo_cotizacion": "Comercial",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "contacto.avisos@cliente.cl",
            },
        )
        self.assertEqual(response.status_code, 302)
        quote_id = int(response.headers["Location"].rsplit("/", 1)[-1])
        with connection() as db:
            row = db.execute(
                "SELECT * FROM whatsapp_advance_outbox WHERE quote_id=?", (quote_id,)
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["event_type"], "request_received")
            self.assertEqual(row["status"], "Solicitud recibida")
            self.assertEqual(row["state"], "pending")
            self.assertEqual(row["recipient"], "+56912345678")

    def test_reassigning_cotizador_while_in_cotizacion_enqueues_seller_notice(self):
        with connection() as db:
            db.execute(
                "UPDATE whatsapp_links SET verified_at=?,notify_advances=1 "
                "WHERE user_id=81",
                (iso(),),
            )
            db.execute(
                """INSERT INTO users(
                id,username,password_hash,role,access_role,phone
                ) VALUES(83,'new-estimator','hash','usuario','cotizador','912345678')"""
            )
            db.execute("INSERT INTO quote_estimators(user_id) VALUES(82),(83)")
            quote_id = db.execute(
                """INSERT INTO quotes(
                number,owner_id,created_at,last_user_edit_at,data,request_status,
                estimator_id,taken_at
                ) VALUES('ITS-SOL-REASSIGN',81,?,?,?,'en_cotizacion',82,?)""",
                (iso(), iso(), '{"cliente":"Cliente"}', iso()),
            ).lastrowid
        response = self.admin.post(
            f"/quote/{quote_id}/reassign",
            data={"csrf": "csrf", "estimator_id": "83"},
        )
        self.assertEqual(response.status_code, 302)
        with connection() as db:
            row = db.execute(
                "SELECT * FROM whatsapp_advance_outbox WHERE quote_id=?", (quote_id,)
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["event_type"], "request_assignment_changed")
            self.assertEqual(row["status"], "en_cotizacion")
            self.assertEqual(row["user_id"], 81)

    def test_advance_dispatch_records_meta_acceptance_and_obeys_global_gate(self):
        with connection() as db:
            db.execute(
                "UPDATE whatsapp_links SET verified_at=?,notify_advances=1 "
                "WHERE user_id=81",
                ("2026-12-17T12:00:00+00:00",),
            )
            quote_id = db.execute(
                """INSERT INTO quotes(number,owner_id,created_at,last_user_edit_at,
                data,request_status) VALUES('ITS-SOL-000082',81,'now','now',?,?)""",
                ('{"cliente":"Cliente","vendedor":"81"}', "pendiente_asignacion"),
            ).lastrowid
            enqueue_advance_notification(
                db, quote_id, "transition-2", "request_received", "Solicitud recibida"
            )
        self.assertEqual(deliver_pending_advances(), 0)
        self.app.config.update(
            WHATSAPP_ADVANCE_NOTIFICATIONS_ENABLED=True,
            WHATSAPP_ADVANCE_ALLOWED_USER_IDS=frozenset({81}),
            WHATSAPP_ADVANCE_TEMPLATE="its_avance_solicitud",
            WHATSAPP_ADVANCE_TEMPLATE_LANGUAGE="es_CL",
            QUOTES_PUBLIC_BASE_URL="https://cotizaciones.example.test",
            WHATSAPP_ACCESS_TOKEN="test-token",
            WHATSAPP_PHONE_NUMBER_ID="123456",
        )
        with patch(
            "cotizaciones.whatsapp_advance_delivery._send", return_value="wamid.test-1"
        ):
            self.assertEqual(deliver_pending_advances(), 1)
        with connection() as db:
            row = db.execute(
                "SELECT * FROM whatsapp_advance_outbox WHERE quote_id=?", (quote_id,)
            ).fetchone()
            self.assertEqual(row["state"], "sent")
            self.assertEqual(row["message_id"], "wamid.test-1")
            self.assertIsNotNone(row["accepted_at"])

    def test_simulated_pilot_retries_once_then_deduplicates_and_opens_quote(self):
        with connection() as db:
            db.execute(
                "UPDATE whatsapp_links SET verified_at=?,notify_advances=1 "
                "WHERE user_id=81",
                (iso(),),
            )
            quote_id = db.execute(
                """INSERT INTO quotes(number,owner_id,created_at,last_user_edit_at,
                data,request_status) VALUES('ITS-SOL-PILOT',81,'now','now',?,?)""",
                (
                    '{"cliente":"Cliente piloto","vendedor":"81"}',
                    "en_cotizacion",
                ),
            ).lastrowid
            db.execute(
                "UPDATE quotes SET created_at=?,last_user_edit_at=? WHERE id=?",
                (iso(), iso(), quote_id),
            )
            enqueue_advance_notification(
                db, quote_id, "pilot-transition-1", "assigned", "En cotización"
            )
        self.app.config.update(
            WHATSAPP_ADVANCE_NOTIFICATIONS_ENABLED=True,
            WHATSAPP_ADVANCE_ALLOWED_USER_IDS=frozenset({81}),
            WHATSAPP_ADVANCE_TEMPLATE="its_avance_solicitud",
            WHATSAPP_ADVANCE_TEMPLATE_LANGUAGE="es_CL",
            QUOTES_PUBLIC_BASE_URL="https://cotizaciones.example.test",
            WHATSAPP_ACCESS_TOKEN="test-token",
            WHATSAPP_PHONE_NUMBER_ID="123456",
        )
        transient_error = HTTPError(
            "https://graph.facebook.com/messages", 503, "unavailable", {}, None
        )
        with patch(
            "cotizaciones.whatsapp_advance_delivery._send",
            side_effect=[transient_error, "wamid.pilot-1"],
        ) as send:
            self.assertEqual(deliver_pending_advances(), 0)
            with connection() as db:
                row = db.execute(
                    "SELECT * FROM whatsapp_advance_outbox WHERE quote_id=?",
                    (quote_id,),
                ).fetchone()
                self.assertEqual((row["state"], row["attempts"]), ("pending", 1))
                db.execute(
                    "UPDATE whatsapp_advance_outbox SET next_attempt_at=? WHERE id=?",
                    (iso(), row["id"]),
                )
            self.assertEqual(deliver_pending_advances(), 1)
            self.assertEqual(deliver_pending_advances(), 0)
            self.assertEqual(send.call_count, 2)
        self.assertEqual(self.seller.get(f"/quote/{quote_id}").status_code, 200)
        with connection() as db:
            row = db.execute(
                "SELECT * FROM whatsapp_advance_outbox WHERE quote_id=?", (quote_id,)
            ).fetchone()
            self.assertEqual(row["state"], "sent")
            self.assertEqual(row["attempts"], 2)
            self.assertEqual(row["message_id"], "wamid.pilot-1")

    def test_simulated_pilot_skips_if_seller_disables_notifications(self):
        with connection() as db:
            db.execute(
                "UPDATE whatsapp_links SET verified_at=?,notify_advances=1 "
                "WHERE user_id=81",
                (iso(),),
            )
            quote_id = db.execute(
                """INSERT INTO quotes(number,owner_id,created_at,last_user_edit_at,
                data,request_status) VALUES('ITS-SOL-PAUSED',81,'now','now',?,?)""",
                (
                    '{"cliente":"Cliente piloto","vendedor":"81"}',
                    "en_cotizacion",
                ),
            ).lastrowid
            enqueue_advance_notification(
                db, quote_id, "pilot-transition-paused", "assigned", "En cotización"
            )
            db.execute("UPDATE whatsapp_links SET notify_advances=0 WHERE user_id=81")
        self.app.config.update(
            WHATSAPP_ADVANCE_NOTIFICATIONS_ENABLED=True,
            WHATSAPP_ADVANCE_ALLOWED_USER_IDS=frozenset({81}),
            WHATSAPP_ADVANCE_TEMPLATE="its_avance_solicitud",
            WHATSAPP_ADVANCE_TEMPLATE_LANGUAGE="es_CL",
            QUOTES_PUBLIC_BASE_URL="https://cotizaciones.example.test",
            WHATSAPP_ACCESS_TOKEN="test-token",
            WHATSAPP_PHONE_NUMBER_ID="123456",
        )
        with patch("cotizaciones.whatsapp_advance_delivery._send") as send:
            self.assertEqual(deliver_pending_advances(), 0)
            send.assert_not_called()
        with connection() as db:
            row = db.execute(
                "SELECT state FROM whatsapp_advance_outbox WHERE quote_id=?",
                (quote_id,),
            ).fetchone()
            self.assertEqual(row["state"], "skipped")

    def test_template_payload_contains_only_pilot_fields_and_quote_link_parameter(self):
        payload = _template_payload(
            {
                "recipient": "+56912345678",
                "folio": "ITS-SOL-000081",
                "status": "En cotización",
                "quote_id": 81,
            },
            {
                "WHATSAPP_ADVANCE_TEMPLATE": "its_avance_solicitud",
                "WHATSAPP_ADVANCE_TEMPLATE_LANGUAGE": "es_CL",
            },
        )
        self.assertEqual(payload["to"], "56912345678")
        body_parameters = payload["template"]["components"][0]["parameters"]
        self.assertEqual(
            [item["text"] for item in body_parameters],
            ["ITS-SOL-000081", "En cotización"],
        )
        self.assertEqual(
            payload["template"]["components"][1]["parameters"][0]["text"], "81"
        )
        self.assertNotIn("Cliente piloto", str(payload))

    def test_report_counts_queue_and_meta_status_without_recipient_data(self):
        from cotizaciones.whatsapp_advance_delivery import advance_delivery_report

        with connection() as db:
            quote_id = db.execute(
                """INSERT INTO quotes(number,owner_id,created_at,last_user_edit_at,
                data,request_status) VALUES('ITS-SOL-REPORT',81,?,?,?,?)""",
                (iso(), iso(), '{"cliente":"Privado"}', "en_cotizacion"),
            ).lastrowid
            stamp = iso()
            db.execute(
                """INSERT INTO whatsapp_advance_outbox(
                event_key,quote_id,user_id,recipient,folio,event_type,status,payload,
                state,attempts,next_attempt_at,message_id,accepted_at,created_at,updated_at,
                meta_status,meta_status_at,meta_error_code
                ) VALUES(?,?,?,?,?,?,?,?,'sent',1,?,?,?,?,?,?,?,?)""",
                (
                    "pilot-report-event",
                    quote_id,
                    81,
                    "+56912345678",
                    "ITS-SOL-REPORT",
                    "assigned",
                    "En cotización",
                    "{}",
                    stamp,
                    "wamid.report",
                    stamp,
                    stamp,
                    stamp,
                    "delivered",
                    stamp,
                    None,
                ),
            )
        report = advance_delivery_report()
        self.assertEqual(report["queue"]["sent"], 1)
        self.assertEqual(report["meta_status"]["delivered"], 1)
        self.assertNotIn("recipient", str(report))
        result = self.app.test_cli_runner().invoke(args=["whatsapp-advance-report"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('"delivered": 1', result.output)

    def test_empty_rollout_allowlist_does_not_claim_pending_notifications(self):
        self.app.config.update(
            WHATSAPP_ADVANCE_NOTIFICATIONS_ENABLED=True,
            WHATSAPP_ADVANCE_ALLOWED_USER_IDS=frozenset(),
        )
        self.assertEqual(deliver_pending_advances(), 0)

    def test_rollout_allowlist_leaves_other_sellers_pending(self):
        with connection() as db:
            db.execute(
                """INSERT INTO whatsapp_links(
                user_id,mobile,can_read,can_create,verified_at,notify_advances
                ) VALUES(82,'+56987654321',0,0,?,1)""",
                (iso(),),
            )
            quote_id = db.execute(
                """INSERT INTO quotes(number,owner_id,created_at,last_user_edit_at,
                data,request_status) VALUES('ITS-SOL-ROLLOUT',82,?,?,?,?)""",
                (iso(), iso(), '{"cliente":"Cliente"}', "en_cotizacion"),
            ).lastrowid
            enqueue_advance_notification(
                db, quote_id, "rollout-event", "assigned", "En cotización"
            )
        self.app.config.update(
            WHATSAPP_ADVANCE_NOTIFICATIONS_ENABLED=True,
            WHATSAPP_ADVANCE_ALLOWED_USER_IDS=frozenset({81}),
            WHATSAPP_ADVANCE_TEMPLATE="its_avance_solicitud",
            WHATSAPP_ADVANCE_TEMPLATE_LANGUAGE="es_CL",
            QUOTES_PUBLIC_BASE_URL="https://cotizaciones.example.test",
            WHATSAPP_ACCESS_TOKEN="test-token",
            WHATSAPP_PHONE_NUMBER_ID="123456",
        )
        with patch("cotizaciones.whatsapp_advance_delivery._send") as send:
            self.assertEqual(deliver_pending_advances(), 0)
            send.assert_not_called()
        with connection() as db:
            state = db.execute(
                "SELECT state FROM whatsapp_advance_outbox WHERE quote_id=?",
                (quote_id,),
            ).fetchone()["state"]
        self.assertEqual(state, "pending")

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

    def start_request(self, demo=False, linked=False):
        import re

        self.path = "/whatsapp/solicitud"
        self.browser = self.admin if demo else self.seller
        self.fields = dict(csrf="csrf")
        if demo:
            self.fields["profile"] = "ana"
        else:
            self.verify()
            self.admin.post(
                self.url, data=dict(csrf="csrf", action="save", read="on", create="on")
            )
            with connection() as db:
                db.execute("""INSERT INTO clients
                 (id,name,tax_id,active,created_at,updated_at)
                 VALUES(1,'Banco Sur','',1,'','')""")
                db.execute("INSERT INTO client_sellers(client_id,user_id) VALUES(1,81)")
                db.execute("""INSERT INTO client_contacts(id,client_id,full_name,
                  position,email,created_at,updated_at)
                  VALUES(1,1,'Ana Test','TI','ana@example.org','','')""")
                kind = db.execute("""SELECT id FROM catalog_entries
                WHERE kind='tipo_cotizacion' AND value='Comercial'""").fetchone()[0]
            if linked:
                self.app.config["INTEGRATION_API_TOKEN"] = "test-token"
                result = self.admin.put(
                    "/api/integration/v1/whatsapp/opportunities/101",
                    json=dict(active=True, clientId=1, sellerId=81),
                    headers={"Authorization": "Bearer test-token"},
                )
                self.assertEqual(result.status_code, 204)
        page = self.browser.post(self.path, data=dict(self.fields, action="start"))
        self.assertEqual(page.status_code, 200)
        self.fields.update(
            token=re.search(r'name="token" value="(\w+)"', page.text)[1], revision=0
        )
        for value in (
            "1",
            "101" if linked else "0",
            "1",
            "10 equipos",
            "1" if demo else str(kind),
            "",
            "no",
            "0",
        ):
            page = self.turn("answer", value=value)
        self.assertIn('value="confirm"', page.text)
        return page

    def turn(self, action, **extra):
        response = self.browser.post(
            self.path, data=dict(self.fields, action=action, **extra)
        )
        self.assertEqual(response.status_code, 200)
        self.fields["revision"] += 1
        return response

    def test_demo_request(self):
        self.start_request(demo=True, linked=True)
        self.assertIn("DEMO-", self.turn("confirm").text)
        with connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM quotes").fetchone()[0], 0)

    def test_real_request(self):
        self.start_request(linked=True)
        self.turn("edit", field="description")
        self.turn("answer", value="20 pantallas")
        before = dict(self.fields, action="confirm")
        self.assertIn("ITS-SOL-", self.turn("confirm").text)
        self.assertIn("ITS-SOL-", self.seller.post(self.path, data=before).text)
        with connection() as db:
            rows = db.execute("""SELECT q.*,w.opportunity_id FROM quotes q
                JOIN whatsapp_requests w ON q.id=w.quote_id""").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["opportunity_id"], 101)
            self.assertIn("20 pantallas", rows[0]["data"])
            self.assertEqual(rows[0]["owner_id"], 81)
            self.assertEqual(rows[0]["request_status"], "pendiente_asignacion")
            self.assertEqual(
                db.execute("SELECT count(*) FROM quote_versions").fetchone()[0], 1
            )

    def test_request_collaboration_and_client_primary_estimator(self):
        self.start_request()
        with connection() as db:
            db.execute("UPDATE users SET access_role='cotizador' WHERE id=82")
            db.execute("INSERT INTO quote_estimators(user_id) VALUES(82)")
            db.execute(
                """INSERT INTO client_estimators(client_id,user_id,is_primary)
                VALUES(1,82,1)"""
            )
            db.execute("""INSERT INTO users(id,username,password_hash,role,access_role,
                is_active) VALUES(83,'seller-83','hash','usuario','vendedor',1)""")
        self.turn("edit", field="business_shared")
        self.turn("answer", value="yes")
        self.turn("answer", value="83")
        percent_page = self.turn("answer", value="50,5")
        self.assertIn("Apoyo técnico PM", percent_page.text)
        self.turn("answer", value="82")
        self.assertIn("ITS-SOL-", self.turn("confirm").text)
        with connection() as db:
            quote = db.execute(
                "SELECT id,target_estimator_id FROM quotes WHERE owner_id=81"
            ).fetchone()
            commercial = db.execute(
                "SELECT shared_user_id,shared_percent,technical_support_user_id "
                "FROM quote_commercial WHERE quote_id=?",
                (quote["id"],),
            ).fetchone()
        self.assertEqual(quote["target_estimator_id"], 82)
        self.assertEqual(commercial["shared_user_id"], 83)
        self.assertEqual(commercial["shared_percent"], "50.50")
        self.assertEqual(commercial["technical_support_user_id"], 82)

    def test_lost_portfolio(self):
        self.start_request()
        with connection() as db:
            db.execute("DELETE FROM client_sellers")
        self.assertNotIn("ITS-SOL-", self.turn("confirm").text)
        self.turn("cancel")
        with connection() as db:
            self.assertFalse(db.execute("SELECT 1 FROM quotes").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM whatsapp_drafts").fetchone())

    def test_direct_and_stale(self):
        self.start_request()
        stale = dict(self.fields, revision=0, action="confirm")
        self.assertNotIn("ITS-SOL-", self.seller.post(self.path, data=stale).text)
        self.assertIn("ITS-SOL-", self.turn("confirm").text)
        with connection() as db:
            self.assertIsNone(
                db.execute("SELECT opportunity_id FROM whatsapp_requests").fetchone()[0]
            )
            self.assertFalse(
                db.execute("SELECT 1 FROM integration_quote_requests").fetchone()
            )

    def test_expired_draft(self):
        self.start_request(demo=True)
        with connection() as db:
            db.execute("UPDATE whatsapp_drafts SET expires=1")
        self.assertEqual(
            self.browser.post(
                self.path, data=dict(self.fields, action="confirm")
            ).status_code,
            410,
        )

    def test_withdrawn_opportunity(self):
        self.start_request(linked=True)
        url = "/api/integration/v1/whatsapp/opportunities/101"
        self.assertEqual(self.admin.put(url, json={"active": False}).status_code, 401)
        self.assertEqual(
            self.admin.put(
                url,
                json={"active": False},
                headers={"Authorization": "Bearer test-token"},
            ).status_code,
            204,
        )
        self.assertNotIn("ITS-SOL-", self.turn("confirm").text)
        with connection() as db:
            self.assertFalse(db.execute("SELECT 1 FROM quotes").fetchone())

    def test_ai_only_suggests(self):
        import io
        import json
        from unittest.mock import patch

        self.start_request(demo=True)
        self.turn("edit", field="description")
        self.app.config.update(WHATSAPP_AI_KEY="test", WHATSAPP_AI_MODEL="test")
        body = {
            "status": "completed",
            "output": [{"content": [{"type": "output_text", "text": "Diez equipos"}]}],
        }
        with patch(
            "urllib.request.urlopen", return_value=io.BytesIO(json.dumps(body).encode())
        ) as call:
            response = self.admin.post(
                "/whatsapp/redactar", data=dict(self.fields, value="10 equipos")
            )
            self.assertEqual(response.json["suggestion"], "Diez equipos")
            sent = json.loads(call.call_args.args[0].data)
            self.assertEqual(sent["input"], "10 equipos")
            self.assertNotIn("Banco Sur", str(sent))
        with connection() as db:
            self.assertFalse(db.execute("SELECT 1 FROM quotes").fetchone())

    def test_parallel_confirmations(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        self.start_request()
        barrier = Barrier(2)

        def confirm(_):
            browser = self.client(81)
            barrier.wait(timeout=10)
            result = browser.post(self.path, data=dict(self.fields, action="confirm"))
            self.assertEqual(result.status_code, 200)
            return result.text

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(confirm, range(2)))
        with connection() as db:
            numbers = db.execute("SELECT number FROM quotes").fetchall()
            self.assertEqual(len(numbers), 1)
            for result in results:
                self.assertIn(numbers[0][0], result)

    def test_create_permission_revoked(self):
        self.start_request()
        self.admin.post(self.url, data=dict(csrf="csrf", action="save", read="on"))
        response = self.seller.post(self.path, data=dict(self.fields, action="confirm"))
        self.assertEqual(response.status_code, 403)
        with connection() as db:
            self.assertFalse(db.execute("SELECT 1 FROM whatsapp_drafts").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM quotes").fetchone())

import hmac
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cotizaciones import create_app
from cotizaciones.db import connection, iso


class ChatTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = create_app(
            dict(
                TESTING=True,
                SECRET_KEY="test",
                UPLOAD_FOLDER=str(Path(tmp.name) / "uploads"),
                DATABASE_PATH=str(Path(tmp.name) / "chat.db"),
                ADMIN_PASSWORD="AdminPassword123!",
                WHATSAPP_VERIFY_TOKEN="verify",
                WHATSAPP_PHONE_NUMBER_ID="123",
                WHATSAPP_APP_SECRET="secret",
                WHATSAPP_PILOT_EMAIL="pilot@example.org",
                WHATSAPP_ACCESS_TOKEN="token",
            )
        )
        self.app = app
        ctx = app.app_context()
        ctx.push()
        self.addCleanup(ctx.pop)
        self.client = app.test_client()
        self.n = 0
        mock = patch("cotizaciones.whatsapp_delivery.send", return_value=True)
        self.transport = mock
        self.send = mock.start()
        self.addCleanup(mock.stop)
        with connection() as db:
            db.execute("""
                UPDATE users SET email='pilot@example.org',phone='+56 9 1111 2222'
                WHERE access_role='superadmin'""")
            uid = db.execute(
                "SELECT id FROM users WHERE access_role='superadmin'"
            ).fetchone()[0]
            db.execute("""
                INSERT INTO users(id,username,password_hash,role,access_role,phone)
                VALUES(81,'user','hash','usuario','vendedor','912345678')""")
            db.execute(
                """INSERT INTO quotes(number,owner_id,created_at,last_user_edit_at,
                data,request_status) VALUES('ITS-SOL-000777',?,?,?,?,'registrada')""",
                (
                    uid,
                    iso(),
                    iso(),
                    '{"cliente":"Cliente global","vendedor":"Ana Rios"}',
                ),
            )
        self.uid = uid
        self.sender = "56911112222"
        self.login(uid)

    def login(self, uid):
        with self.client.session_transaction() as s:
            s.update(user_id=uid, csrf="test")

    def enable(self, uid):
        return self.client.post(
            f"/users/{uid}/whatsapp",
            data=dict(action="save", read="on", create="on", csrf="test"),
        )

    def post(self, text, mid=None, status=200):
        self.n += 1
        value = {
            "metadata": {"phone_number_id": "123"},
            "messages": [
                {
                    "from": self.sender,
                    "type": "text",
                    "id": mid or str(self.n),
                    "text": {"body": text},
                }
            ],
        }
        if isinstance(text, dict):
            value["messages"][0].update(type="image", image=text)
        data = json.dumps(
            {
                "object": "whatsapp_business_account",
                "entry": [{"changes": [{"field": "messages", "value": value}]}],
            }
        ).encode()
        sig = hmac.digest(b"secret", data, "sha256").hex()
        count = self.send.call_count
        result = self.client.post(
            "/api/whatsapp/webhook",
            data=data,
            content_type="application/json",
            headers={"X-Hub-Signature-256": "sha256=" + sig},
        )
        self.assertEqual(result.status_code, status)
        if self.send.call_count > count:
            return self.send.call_args.args[1]

    def verify(self, uid):
        self.assertEqual(self.enable(uid).status_code, 302)
        self.login(uid)
        message = self.post("Hola")
        code = re.search(r"\d{6}", message)[0]
        self.assertNotIn("Cliente global", self.post("ITS-SOL-000777"))
        self.assertIn("one-time-code", self.client.get("/mi-whatsapp").text)
        self.client.post("/mi-whatsapp", data=dict(csrf="test", code=code))

    def test_admin(self):
        self.assertIsNone(self.post("hola"))
        self.verify(self.uid)
        self.assertIn("6. 👤 Buscar por vendedor", self.post("hola"))
        self.assertIn("Cliente global", self.post("ITS-SOL-000777"))
        self.assertIn("Cliente global", self.post("vendedor Ana"))
        self.assertIn("Cliente global", self.post("3"))
        self.app.config["WHATSAPP_PILOT_EMAIL"] = "other@example.org"
        self.assertIsNone(self.post("3"))

    def test_seller(self):
        self.sender = "56912345678"
        self.assertEqual(self.enable(81).status_code, 302)
        self.assertIsNone(self.post("hola"))
        self.app.config["WHATSAPP_PILOT_ONLY"] = False
        self.verify(81)
        self.assertNotIn("Cliente global", self.post("ITS-SOL-000777"))
        self.assertNotIn("Cliente global", self.post("vendedor Ana"))
        with connection() as db:
            db.execute("""
                INSERT INTO clients(id,name,tax_id,active,created_at,updated_at)
                VALUES(1,'Banco Sur','',1,'','')""")
            db.execute("INSERT INTO client_sellers(client_id,user_id) VALUES(1,81)")
            db.execute("""INSERT INTO client_contacts(id,client_id,full_name,
              position,email,created_at,updated_at)
              VALUES(1,1,'Ana Test','TI','ana@example.org','','')""")
            kind = db.execute("""SELECT id FROM catalog_entries
            WHERE kind='tipo_cotizacion' AND value='Comercial'""").fetchone()[0]
        for text in ["1", "1", "Sí", str(kind), "sin fecha", "1", "10 equipos"]:
            result = self.post(text)
        self.assertIn("SALTAR", result)
        self.assertIn("SALTAR", self.post("confirmar"))
        self.assertIn("negocio compartido", self.post("saltar").lower())
        self.assertIn("apoyo técnico", self.post("no").lower())
        self.assertIn("CONFIRMAR", self.post("0"))
        self.assertIn("ITS-SOL-", self.post("confirmar", "final"))
        self.assertIsNone(self.post("confirmar", "final"))
        with connection() as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM whatsapp_requests").fetchone()[0], 1
            )

    def test_seller_can_report_shared_business_in_chat(self):
        self.sender = "56912345678"
        self.enable(81)
        self.app.config["WHATSAPP_PILOT_ONLY"] = False
        self.verify(81)
        with connection() as db:
            db.execute("""INSERT INTO clients(
                id,name,tax_id,active,created_at,updated_at)
                VALUES(1,'Banco Sur','',1,'','')""")
            db.execute("INSERT INTO client_sellers(client_id,user_id) VALUES(1,81)")
            db.execute("""INSERT INTO client_contacts(id,client_id,full_name,
                position,email,created_at,updated_at)
                VALUES(1,1,'Ana Test','TI','ana@example.org','','')""")
            db.execute("""INSERT INTO users(id,username,password_hash,role,access_role,
                is_active) VALUES(83,'seller-83','hash','usuario','vendedor',1)""")
            kind = db.execute(
                """SELECT id FROM catalog_entries
                WHERE kind='tipo_cotizacion' AND value='Comercial'"""
            ).fetchone()[0]
        for value in (
            "1",
            "1",
            "sí",
            str(kind),
            "sin fecha",
            "1",
            "10 equipos",
            "saltar",
            "sí",
            "83",
        ):
            result = self.post(value)
        self.assertIn("porcentaje", result.lower())
        self.assertIn("porcentaje", self.post("120").lower())
        self.assertIn("apoyo técnico", self.post("50").lower())
        self.assertIn("CONFIRMAR", self.post("0"))
        self.assertIn("ITS-SOL-", self.post("confirmar"))
        with connection() as db:
            row = db.execute(
                "SELECT shared_user_id,shared_percent FROM quote_commercial"
            ).fetchone()
            self.assertEqual(
                (row["shared_user_id"], row["shared_percent"]), (83, "50.00")
            )

    def test_graph_error_logs_only_codes(self):
        from io import BytesIO
        from urllib.error import HTTPError

        self.verify(self.uid)
        for data, expected in [
            (
                b'{"error":{"code":131,"error_subcode":42,"message":"private"}}',
                "code=131 subcode=42",
            ),
            (b"private", "code=- subcode=-"),
        ]:
            self.send.side_effect = HTTPError("url", 400, "", {}, BytesIO(data))
            with self.assertLogs(self.app.logger, level="WARNING") as logs:
                self.post("hola")
            self.assertIn("WhatsApp Cloud HTTP 400 " + expected, logs.output[-1])
            self.assertNotIn("private", str(logs.output))

    def test_retry(self):
        self.verify(self.uid)
        self.send.side_effect = TimeoutError()
        self.post("7", "retry", 503)
        self.send.side_effect = None
        self.assertIn("Simulación", self.post("7", "retry"))
        self.assertIsNone(self.post("7", "retry"))
        with connection() as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM whatsapp_drafts").fetchone()[0], 1
            )

    def test_graph_contract(self):
        self.transport.stop()
        from io import BytesIO

        from cotizaciones.whatsapp_delivery import send

        response = BytesIO(b'{"messages":[{"id":"test"}]}')
        with patch(
            "cotizaciones.whatsapp_delivery.urlopen", return_value=response
        ) as api:
            self.assertTrue(send(self.sender, "hola"))
            req = api.call_args.args[0]
            self.assertEqual(
                req.full_url, "https://graph.facebook.com/v27.0/123/messages"
            )
            self.assertEqual(json.loads(req.data)["to"], self.sender)
            self.assertEqual(req.get_header("Authorization"), "Bearer token")

    def test_revoked_and_wrong_pilot(self):
        self.app.config["WHATSAPP_PILOT_EMAIL"] = "different@example.org"
        self.assertEqual(self.enable(self.uid).status_code, 400)
        self.app.config["WHATSAPP_PILOT_EMAIL"] = "pilot@example.org"
        self.verify(self.uid)
        self.client.post("/mi-whatsapp", data={"action": "revoke", "csrf": "test"})
        self.assertIsNone(self.post("hola"))

    def test_admin_history_and_demo(self):
        self.verify(self.uid)
        with connection() as db:
            db.execute("UPDATE quotes SET number='ITS-LEG-001111'")
        self.assertIn("Cliente global", self.post("ITS-LEG-001111"))
        self.assertIn("Simulación", self.post("7"))
        self.assertNotIn("no está disponible", self.post("Siguiente"))
        for answer in [
            "1",
            "sí",
            "1",
            "sin fecha",
            "0",
            "1",
            "15 notebooks",
            "saltar",
            "no",
            "0",
            "confirmar",
        ]:
            result = self.post(answer)
        self.assertIn("DEMO-", result)
        with connection() as db:
            self.assertFalse(db.execute("SELECT 1 FROM whatsapp_requests").fetchone())

    def seed_portfolios(self):
        with connection() as db:
            db.execute("""INSERT INTO users(id,username,password_hash,role,access_role)
                VALUES(82,'otro','hash','usuario','vendedor')""")
            for cid, name in [
                (31, "Clínica Norte"),
                (34, "Clínica Sur"),
                (36, "Sin cartera"),
            ]:
                db.execute(
                    """INSERT INTO clients(id,name,tax_id,active,created_at,updated_at)
                    VALUES(?,?,?,1,'','')""",
                    (cid, name, f"12.345.6{cid}-K"),
                )
            db.executemany(
                "INSERT INTO client_sellers(client_id,user_id) VALUES(?,?)",
                [(31, 81), (31, 82), (34, 82)],
            )

    def test_pilot_portfolios(self):
        self.seed_portfolios()
        self.verify(self.uid)
        first = self.post("1")
        self.assertEqual(first.count("Clínica Norte"), 1)
        self.assertIn("Clínica Sur", first)
        self.assertNotIn("Sin cartera", first)
        self.assertIn("2. Clínica Sur", self.post("clinica"))
        self.assertIn("¿Confirmas", self.post("2"))
        self.assertIn("Clínica Norte", self.post("No"))
        self.assertIn("¿Confirmas", self.post("12345631k"))
        self.assertIn("tipo de cotización", self.post("Si"))
        with connection() as db:
            db.execute("""INSERT INTO client_contacts(id,client_id,full_name,
                position,email,created_at,updated_at)
                VALUES(1,31,'Ana Test','TI','ana@example.org','','')""")
            kind = db.execute("""SELECT id FROM catalog_entries
                WHERE kind='tipo_cotizacion' AND value='Comercial'""").fetchone()[0]
        for value in [
            str(kind),
            "sin fecha",
            "1",
            "10 equipos",
            "saltar",
            "no",
            "0",
            "confirmar",
        ]:
            result = self.post(value)
        self.assertIn("registrada", result)
        with connection() as db:
            row = db.execute(
                "SELECT owner_id FROM quotes WHERE client_id=31"
            ).fetchone()
            self.assertEqual(row[0], self.uid)

    def test_seller_search_scope(self):
        self.seed_portfolios()
        self.app.config["WHATSAPP_PILOT_ONLY"] = False
        self.sender = "56912345678"
        self.verify(81)
        self.assertNotIn("Clínica Sur", self.post("1"))
        self.assertIn("Sin coincidencias", self.post("Sur"))
        self.assertIn("¿Confirmas", self.post("clinica norte"))
        with connection() as db:
            db.execute("DELETE FROM client_sellers WHERE user_id=81")
        self.assertIn("No hay clientes", self.post("sí"))

    def test_guided_manual_contact(self):
        self.seed_portfolios()
        self.verify(self.uid)
        with connection() as db:
            kind = db.execute("""SELECT id FROM catalog_entries
                WHERE kind='tipo_cotizacion' AND value='Comercial'""").fetchone()[0]
        for value in ("1", "clinica norte", "si", str(kind)):
            result = self.post(value)
        self.assertIn("Fecha límite", result)
        self.assertIn("inválida", self.post("31/02/2028"))
        prompt = self.post("mañana")
        self.assertIn("¿Con quién estás cotizando en la empresa del cliente?", prompt)
        self.assertIn("contacto nuevo", prompt)
        self.assertIn("nombre y apellido", self.post("Nuevo"))
        self.assertIn("nombre y apellido", self.post("María"))
        self.post("María López")
        self.post("Compras")
        self.assertIn("correo válido", self.post("mal"))
        self.post("maria@example.org")
        self.assertIn("Requerimiento", self.post("omitir"))
        self.assertIn("SALTAR", self.post("5 equipos"))
        result = self.post("saltar")
        self.assertIn("negocio compartido", result.lower())
        self.post("no")
        result = self.post("0")
        self.assertIn("María López", result)
        self.assertIn("Fecha de solicitud", result)
        self.assertIn("Vendedor", result)
        with connection() as db:
            self.assertFalse(db.execute("SELECT 1 FROM client_contacts").fetchone())
        self.assertIn("ITS-SOL-", self.post("confirmar"))
        with connection() as db:
            self.assertTrue(
                db.execute("""SELECT 1 FROM client_contacts c
              JOIN quotes q ON q.client_contact_id=c.id
              WHERE c.client_id=31 AND c.email='maria@example.org'""").fetchone()
            )

    def test_resume_legacy_opportunity_and_cancel(self):
        self.seed_portfolios()
        self.verify(self.uid)
        for text in ("1", "clinica norte", "si"):
            self.post(text)
        with connection() as db:
            state = json.loads(
                db.execute("SELECT context FROM whatsapp_chat").fetchone()[0]
            )
            state.pop("guided")
            state["field"] = "opportunity"
            db.execute("UPDATE whatsapp_chat SET context=?", (json.dumps(state),))
        self.assertIn("tipo de cotización", self.post("0"))
        self.assertIn("cancelada", self.post("Cancelar"))
        with connection() as db:
            self.assertFalse(db.execute("SELECT 1 FROM whatsapp_requests").fetchone())

    def photo_step(self):
        self.seed_portfolios()
        self.verify(self.uid)
        with connection() as db:
            db.execute("""INSERT INTO client_contacts(id,client_id,full_name,
                position,email,created_at,updated_at)
                VALUES(1,31,'Ana Test','TI','ana@example.org','','')""")
            kind = db.execute("""SELECT id FROM catalog_entries
                WHERE kind='tipo_cotizacion' AND value='Comercial'""").fetchone()[0]
        for msg in (
            "1",
            "clinica norte",
            "si",
            str(kind),
            "sin fecha",
            "1",
            "10 equipos",
        ):
            result = self.post(msg)
        self.assertIn("foto de referencia", result)

    def send_photo(self):
        import io

        from PIL import Image

        data = io.BytesIO()
        Image.new("RGB", (4, 4)).save(data, "JPEG")
        info = {
            "url": "https://lookaside.fbsbx.com/whatsapp_business/attachments/",
            "mime_type": "image/jpeg",
        }
        with patch(
            "cotizaciones.whatsapp_photo.fetch",
            side_effect=[json.dumps(info).encode(), data.getvalue()],
        ) as fetch:
            answer = self.post({"id": "123456"}, "photo")
            self.assertIn("negocio compartido", answer.lower())
            self.assertIsNone(self.post({"id": "123456"}, "photo"))
            self.assertEqual(fetch.call_count, 2)
        return data.getvalue()

    def test_whatsapp_photo_attachment(self):
        self.photo_step()
        with patch("cotizaciones.whatsapp_photo.fetch", side_effect=TimeoutError):
            self.assertIn("SALTAR", self.post({"id": "456"}))
        data = self.send_photo()
        self.post("no")
        self.post("0")
        with connection() as db:
            self.assertFalse(db.execute("SELECT 1 FROM quote_attachments").fetchone())
        result = self.post("confirmar", "save")
        self.assertIsNone(self.post("confirmar", "save"))
        with connection() as db:
            rows = db.execute("""SELECT a.*,q.number FROM quote_attachments a
                JOIN quotes q ON q.id=a.quote_id""").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertIn(rows[0]["number"], result)
            self.assertEqual(rows[0]["user_id"], self.uid)
            file = Path(self.app.config["UPLOAD_FOLDER"]) / rows[0]["stored_name"]
            self.assertEqual(file.read_bytes(), data)

    def test_cancel_photo(self):
        self.photo_step()
        self.send_photo()
        self.assertIn("cancelada", self.post("cancelar"))
        self.assertFalse(Path(self.app.config["UPLOAD_FOLDER"]).exists())
        with connection() as db:
            self.assertFalse(db.execute("SELECT 1 FROM whatsapp_drafts").fetchone())

    def test_skip_photo(self):
        self.photo_step()
        self.assertIn("negocio compartido", self.post("SALTAR").lower())
        self.post("no")
        self.post("0")
        self.assertIn("registrada", self.post("confirmar"))
        with connection() as db:
            self.assertFalse(db.execute("SELECT 1 FROM quote_attachments").fetchone())

    def test_short_folios(self):
        self.verify(self.uid)
        with connection() as db:
            db.execute("UPDATE quotes SET number='ITS-SOL-004018'")
        for msg in (
            "Como va mi cotización 4018",
            "¿Cómo va mi cotización número 4018?",
            "Solicitud N° 004018",
            "folio #4018",
            "4018",
            "004018",
        ):
            self.assertIn(
                "🟡 Registrada\n📄 ITS-SOL-004018\n🏢 Cliente global", self.post(msg)
            )
        self.assertNotIn("Cliente global", self.post("cotización 418"))
        self.post("2")
        self.assertIn("ITS-SOL-004018", self.post("4018"))
        with connection() as db:
            db.execute(
                """INSERT INTO quotes(number,owner_id,created_at,last_user_edit_at,
                data,request_status) VALUES('ITS-COT-004018',81,?,?,?,'registrada')""",
                (iso(), iso(), '{"cliente":"Otro cliente"}'),
            )
        self.assertIn("dos coincidencias", self.post("4018"))
        self.assertIn("Otro cliente", self.post("ITS-COT-004018"))
        self.app.config["WHATSAPP_PILOT_ONLY"] = False
        self.sender = "56912345678"
        self.verify(81)
        result = self.post("4018")
        self.assertIn("Otro cliente", result)
        self.assertNotIn("ITS-SOL", result)

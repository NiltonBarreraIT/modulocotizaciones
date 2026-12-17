import hmac
import json
import tempfile
import unittest
from pathlib import Path

from cotizaciones import create_app
from cotizaciones.db import connection, iso


class WebhookTests(unittest.TestCase):
    url = "/api/whatsapp/webhook"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = create_app(
            dict(
                TESTING=True,
                DATABASE_PATH=str(Path(tmp.name) / "test.db"),
                ADMIN_PASSWORD="AdminPassword123!",
                WHATSAPP_VERIFY_TOKEN="test-token",
                WHATSAPP_APP_SECRET="test-secret",
                WHATSAPP_PHONE_NUMBER_ID="123",
            )
        )
        self.client = self.app.test_client()

    def test_verify(self):
        query = {
            "hub.mode": "subscribe",
            "hub.challenge": "0012",
            "hub.verify_token": "test-token",
        }
        response = self.client.get(self.url, query_string=query)
        self.assertEqual(response.data, b"0012")
        self.assertEqual(response.status_code, 200)
        query["hub.verify_token"] = "wrong"
        self.assertEqual(self.client.get(self.url, query_string=query).status_code, 403)
        self.app.config["WHATSAPP_APP_SECRET"] = None
        self.assertEqual(self.client.get(self.url, query_string=query).status_code, 503)

    def post(self, phone="123", valid=True, status=False):
        value = {"metadata": {"phone_number_id": phone}}
        if status:
            value["statuses"] = [{"id": "event"}]
        else:
            value["messages"] = [{"id": "message", "text": {"body": "hola"}}]
        data = json.dumps(
            {
                "object": "whatsapp_business_account",
                "entry": [{"changes": [{"field": "messages", "value": value}]}],
            }
        ).encode()
        sig = hmac.digest(b"test-secret", data, "sha256").hex()
        return self.client.post(
            self.url,
            data=data if valid else data + b" ",
            content_type="application/json",
            headers={"X-Hub-Signature-256": "sha256=" + sig},
        )

    def post_status(self, message_id, status, code=None):
        item = {"id": message_id, "status": status, "timestamp": "1797530000"}
        if code is not None:
            item["errors"] = [{"code": code, "title": "delivery error"}]
        data = json.dumps(
            {
                "object": "whatsapp_business_account",
                "entry": [
                    {
                        "changes": [
                            {
                                "field": "messages",
                                "value": {
                                    "metadata": {"phone_number_id": "123"},
                                    "statuses": [item],
                                },
                            }
                        ]
                    }
                ],
            }
        ).encode()
        signature = hmac.digest(b"test-secret", data, "sha256").hex()
        return self.client.post(
            self.url,
            data=data,
            content_type="application/json",
            headers={"X-Hub-Signature-256": "sha256=" + signature},
        )

    def test_receipts(self):
        self.assertEqual(self.client.post(self.url).status_code, 403)
        self.assertEqual(self.post(valid=False).status_code, 403)
        self.assertEqual(self.post("other").status_code, 200)
        self.assertEqual(self.post(status=True).status_code, 200)
        with self.app.app_context(), connection() as db:
            self.assertFalse(db.execute("SELECT 1 FROM whatsapp_receipts").fetchone())
        for _ in range(2):
            self.assertEqual(self.post().status_code, 200)
        with self.app.app_context(), connection() as db:
            rows = db.execute("SELECT message_hash FROM whatsapp_receipts").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(len(rows[0][0]), 64)
        self.assertEqual(self.client.post("/mi-whatsapp").status_code, 400)

    def test_advance_delivery_statuses_are_stored_monotonically(self):
        with self.app.app_context(), connection() as db:
            quote_id = db.execute(
                """INSERT INTO quotes(number,owner_id,created_at,last_user_edit_at,
                data,request_status) VALUES('ITS-WEBHOOK-STATUS',1,?,?,?,?)""",
                (iso(), iso(), "{}", "en_cotizacion"),
            ).lastrowid
            stamp = iso()
            db.execute(
                """INSERT INTO whatsapp_advance_outbox(
                event_key,quote_id,user_id,recipient,folio,event_type,status,payload,
                state,attempts,next_attempt_at,message_id,accepted_at,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,'sent',1,?,?,?,?,?)""",
                (
                    "webhook-status-event",
                    quote_id,
                    1,
                    "+56912345678",
                    "ITS-WEBHOOK-STATUS",
                    "assigned",
                    "En cotización",
                    "{}",
                    stamp,
                    "wamid.status-test",
                    stamp,
                    stamp,
                    stamp,
                ),
            )
        self.assertEqual(
            self.post_status("wamid.status-test", "delivered").status_code, 200
        )
        self.assertEqual(self.post_status("wamid.status-test", "sent").status_code, 200)
        with self.app.app_context(), connection() as db:
            row = db.execute(
                """SELECT meta_status,meta_status_at,meta_error_code
                FROM whatsapp_advance_outbox WHERE message_id=?""",
                ("wamid.status-test",),
            ).fetchone()
            self.assertEqual(row["meta_status"], "delivered")
            self.assertEqual(row["meta_error_code"], None)
        self.assertEqual(
            self.post_status("wamid.status-test", "failed", code=131026).status_code,
            200,
        )
        with self.app.app_context(), connection() as db:
            row = db.execute(
                "SELECT meta_status,meta_error_code FROM whatsapp_advance_outbox "
                "WHERE message_id=?",
                ("wamid.status-test",),
            ).fetchone()
            self.assertEqual(
                (row["meta_status"], row["meta_error_code"]), ("failed", "131026")
            )

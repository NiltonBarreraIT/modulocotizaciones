import hmac
import json
import tempfile
import unittest
from pathlib import Path

from cotizaciones import create_app
from cotizaciones.db import connection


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

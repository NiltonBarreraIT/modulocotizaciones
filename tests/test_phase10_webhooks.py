import hashlib
import hmac
import json
import os
import tempfile
import unittest

from cotizaciones import create_app
from cotizaciones.db import connection
from cotizaciones.status_webhooks import (
    deliver_pending_status_events,
    enqueue_quote_status_event,
)


class PhaseTenWebhookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": os.path.join(self.tmp.name, "webhooks.db"),
                "ADMIN_PASSWORD": "AdminPassword123!",
                "SECRET_KEY": "phase10-webhooks",
                "INTEGRATION_API_TOKEN": "integration-secret",
                "QUOTE_STATUS_WEBHOOK_URL": "https://opportunities.test/api/integration/v1/quote-status-events",
                "QUOTE_STATUS_WEBHOOK_SECRET": "webhook-secret",
                "QUOTES_PUBLIC_BASE_URL": "https://quotes.test",
            }
        )
        with self.app.app_context(), connection() as database:
            owner_id = database.execute(
                "SELECT id FROM users WHERE username='admin'"
            ).fetchone()[0]
            self.quote_id = database.execute(
                """INSERT INTO quotes(
                number,owner_id,created_at,last_user_edit_at,data,
                request_status,workflow_status,version
                ) VALUES(?,?,?,?,?,?,?,?)""",
                (
                    "ITS-SOL-001234",
                    owner_id,
                    "2026-12-13T10:00:00+00:00",
                    "2026-12-13T10:05:00+00:00",
                    "{}",
                    "requiere_informacion",
                    "borrador",
                    7,
                ),
            ).lastrowid
            database.execute(
                """INSERT INTO integration_quote_requests(
                source,idempotency_key,request_hash,quote_id,correlation_id,received_at
                ) VALUES(?,?,?,?,?,?)""",
                (
                    "opportunities-portal",
                    "opportunity-44-v1",
                    "digest",
                    self.quote_id,
                    "correlation-44",
                    "2026-12-13T10:00:00+00:00",
                ),
            )

    def tearDown(self):
        self.tmp.cleanup()

    def test_enqueues_one_monotonic_event_for_integrated_quote(self):
        with self.app.app_context(), connection() as database:
            first = enqueue_quote_status_event(database, self.quote_id, "Falta plano")
            second = enqueue_quote_status_event(database, self.quote_id, "Falta plano")
            rows = database.execute(
                "SELECT * FROM quote_status_webhook_outbox ORDER BY id"
            ).fetchall()

        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(len(rows), 1)
        payload = json.loads(rows[0]["payload"])
        self.assertEqual(payload["status"], "requires_information")
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["reason"], "Falta plano")

    def test_delivers_exact_bytes_with_hmac_and_marks_event_sent(self):
        captured = {}

        def sender(url, body, headers, timeout):
            captured.update(url=url, body=body, headers=headers, timeout=timeout)
            return 204

        with self.app.app_context(), connection() as database:
            enqueue_quote_status_event(database, self.quote_id, "Falta plano")
        with self.app.app_context():
            delivered = deliver_pending_status_events(sender=sender)
            with connection() as database:
                row = database.execute(
                    "SELECT * FROM quote_status_webhook_outbox"
                ).fetchone()

        expected = hmac.new(
            b"webhook-secret", captured["body"], hashlib.sha256
        ).hexdigest()
        self.assertEqual(delivered, 1)
        self.assertEqual(captured["headers"]["X-Webhook-Signature"], expected)
        self.assertIn("X-Webhook-Timestamp", captured["headers"])
        self.assertIsNotNone(row["delivered_at"])

    def test_temporary_failure_is_recorded_without_raising(self):
        def unavailable(*_args):
            raise OSError("portal no disponible")

        with self.app.app_context(), connection() as database:
            enqueue_quote_status_event(database, self.quote_id)
        with self.app.app_context():
            delivered = deliver_pending_status_events(sender=unavailable)
            with connection() as database:
                row = database.execute(
                    "SELECT * FROM quote_status_webhook_outbox"
                ).fetchone()

        self.assertEqual(delivered, 0)
        self.assertEqual(row["attempts"], 1)
        self.assertIn("portal no disponible", row["last_error"])
        self.assertIsNotNone(row["next_attempt_at"])

    def test_internal_workflow_changes_do_not_duplicate_external_status(self):
        with self.app.app_context(), connection() as database:
            database.execute(
                "UPDATE quotes SET request_status='en_cotizacion', "
                "workflow_status='borrador' WHERE id=?",
                (self.quote_id,),
            )
            first = enqueue_quote_status_event(database, self.quote_id)
            database.execute(
                "UPDATE quotes SET workflow_status='en_revision' WHERE id=?",
                (self.quote_id,),
            )
            duplicate = enqueue_quote_status_event(database, self.quote_id)
            rows = database.execute(
                "SELECT payload FROM quote_status_webhook_outbox WHERE quote_id=?",
                (self.quote_id,),
            ).fetchall()

        self.assertTrue(first)
        self.assertFalse(duplicate)
        self.assertEqual(len(rows), 1)
        self.assertEqual(json.loads(rows[0]["payload"])["status"], "in_preparation")


if __name__ == "__main__":
    unittest.main()

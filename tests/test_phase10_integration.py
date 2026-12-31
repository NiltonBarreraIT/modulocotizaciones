import json
import os
import tempfile
import unittest

from cotizaciones import create_app
from cotizaciones.db import connection
from cotizaciones.integration import normalize_quote_status


class PhaseTenStatusContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": os.path.join(self.tmp.name, "phase10.db"),
                "ADMIN_PASSWORD": "AdminPassword123!",
                "SECRET_KEY": "phase10-secret",
                "INTEGRATION_API_TOKEN": "integration-secret",
                "QUOTES_PUBLIC_BASE_URL": "https://cotizaciones.example.test",
            }
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_normalizes_every_supported_quote_state(self):
        cases = {
            ("registrada", "borrador"): "received",
            ("pendiente_asignacion", "borrador"): "received",
            ("en_cotizacion", "borrador"): "in_preparation",
            ("en_correccion", "borrador"): "in_preparation",
            ("requiere_informacion", "borrador"): "requires_information",
            ("entregada", "borrador"): "in_preparation",
            ("entregada", "en_revision"): "in_preparation",
            ("entregada", "aprobada"): "in_preparation",
            ("entregada", "enviada"): "issued",
            ("en_cotizacion", "enviada"): "issued",
            ("en_cotizacion", "rechazada"): "rejected",
            ("cancelada", "borrador"): "cancelled",
        }

        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(normalize_quote_status(*source), expected)

    def test_rejects_unknown_source_state(self):
        with self.assertRaisesRegex(ValueError, "Estado de cotización no soportado"):
            normalize_quote_status("desconocido", "borrador")

    def test_returns_authenticated_current_status_for_integrated_request(self):
        with self.app.app_context(), connection() as database:
            owner_id = database.execute(
                "SELECT id FROM users WHERE username='admin'"
            ).fetchone()[0]
            quote_id = database.execute(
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
                    "en_cotizacion",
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
                    quote_id,
                    "correlation-44",
                    "2026-12-13T10:00:00+00:00",
                ),
            )
            status_payload = {
                "version": 3,
                "changedAt": "2026-12-13T10:07:00+00:00",
                "reason": "Cotizador asignado",
                "url": f"https://cotizaciones.example.test/quote/{quote_id}",
            }
            database.execute(
                """INSERT INTO quote_status_webhook_outbox(
                event_id,quote_id,remote_version,payload,next_attempt_at,created_at
                ) VALUES(?,?,?,?,?,?)""",
                (
                    "event-status-3",
                    quote_id,
                    3,
                    json.dumps(status_payload),
                    "2026-12-13T10:07:00+00:00",
                    "2026-12-13T10:07:00+00:00",
                ),
            )

        lookup = self.app.test_client().get(
            "/api/integration/v1/quote-requests/by-key?key=opportunity-44-v1",
            headers={"Authorization": "Bearer integration-secret"},
        )
        self.assertEqual(lookup.status_code, 200)
        self.assertEqual(lookup.get_json()["internalId"], quote_id)
        missing = self.app.test_client().get(
            "/api/integration/v1/quote-requests/by-key?key=opportunity-5-v1",
            headers={"Authorization": "Bearer integration-secret"},
        )
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.get_json()["code"], "quote_request_not_found")

        response = self.app.test_client().get(
            f"/api/integration/v1/quote-requests/{quote_id}/status",
            headers={"Authorization": "Bearer integration-secret"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json(),
            {
                "contractVersion": "1.0",
                "internalId": quote_id,
                "number": "ITS-SOL-001234",
                "status": "in_preparation",
                "sourceStatus": "en_cotizacion/borrador",
                "version": 3,
                "changedAt": "2026-12-13T10:07:00+00:00",
                "reason": "Cotizador asignado",
                "url": f"https://cotizaciones.example.test/quote/{quote_id}",
            },
        )

    def test_status_query_requires_authentication_and_known_integration(self):
        client = self.app.test_client()
        self.assertEqual(
            client.get("/api/integration/v1/quote-requests/999/status").status_code,
            401,
        )
        self.assertEqual(
            client.get(
                "/api/integration/v1/quote-requests/999/status",
                headers={"Authorization": "Bearer integration-secret"},
            ).status_code,
            404,
        )

    def test_status_without_published_event_starts_at_remote_version_zero(self):
        with self.app.app_context(), connection() as database:
            owner_id = database.execute(
                "SELECT id FROM users WHERE username='admin'"
            ).fetchone()[0]
            quote_id = database.execute(
                """INSERT INTO quotes(
                number,owner_id,created_at,last_user_edit_at,data,
                request_status,workflow_status,version
                ) VALUES(?,?,?,?,?,?,?,?)""",
                (
                    "ITS-SOL-009999",
                    owner_id,
                    "2026-12-13T10:00:00+00:00",
                    "2026-12-13T10:05:00+00:00",
                    "{}",
                    "pendiente_asignacion",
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
                    "legacy-quote",
                    "digest",
                    quote_id,
                    "legacy-correlation",
                    "2026-12-13T10:00:00+00:00",
                ),
            )

        response = self.app.test_client().get(
            f"/api/integration/v1/quote-requests/{quote_id}/status",
            headers={"Authorization": "Bearer integration-secret"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["version"], 0)


if __name__ == "__main__":
    unittest.main()

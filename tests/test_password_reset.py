import hashlib
import os
import tempfile
import unittest
from unittest.mock import patch

from werkzeug.security import check_password_hash, generate_password_hash

from cotizaciones import create_app
from cotizaciones.db import connection
from cotizaciones.password_reset import MailDeliveryError, send_password_reset_email


class PasswordResetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": os.path.join(cls.tmp.name, "test.db"),
                "UPLOAD_FOLDER": os.path.join(cls.tmp.name, "attachments"),
                "ADMIN_PASSWORD": "AdminPassword123!",
                "SECRET_KEY": "password-reset-test-secret",
                "PASSWORD_RESET_BASE_URL": "https://cotizaciones.example",
            }
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        with self.app.app_context(), connection() as database:
            database.execute("DELETE FROM password_reset_requests")
            database.execute("DELETE FROM password_reset_tokens")
            database.execute("DELETE FROM audit")
            database.execute(
                """UPDATE users SET email=?,password_hash=?,auth_version=0
                WHERE username='admin'""",
                (
                    "admin@i-tsolutions.cl",
                    generate_password_hash("AdminPassword123!"),
                ),
            )

    def csrf(self, client, path="/forgot-password"):
        client.get(path)
        with client.session_transaction() as current_session:
            return current_session["csrf"]

    def test_request_uses_generic_response_and_stores_only_token_hash(self):
        client = self.app.test_client()
        csrf = self.csrf(client)
        with patch("cotizaciones.auth.send_password_reset_email") as send:
            response = client.post(
                "/forgot-password",
                data={"csrf": csrf, "email": "ADMIN@I-TSOLUTIONS.CL"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Si el correo está registrado", response.text)
        reset_url = send.call_args.args[1]
        token = reset_url.rsplit("/", 1)[1]
        with self.app.app_context(), connection() as database:
            stored = database.execute(
                "SELECT token_hash,used_at FROM password_reset_tokens"
            ).fetchone()
        self.assertEqual(
            stored["token_hash"], hashlib.sha256(token.encode()).hexdigest()
        )
        self.assertNotEqual(stored["token_hash"], token)
        self.assertIsNone(stored["used_at"])

    def test_unknown_email_has_same_response_without_sending(self):
        client = self.app.test_client()
        csrf = self.csrf(client)
        with patch("cotizaciones.auth.send_password_reset_email") as send:
            response = client.post(
                "/forgot-password",
                data={"csrf": csrf, "email": "unknown@i-tsolutions.cl"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Si el correo está registrado", response.text)
        send.assert_not_called()

    def test_token_resets_password_once_and_invalidates_sessions(self):
        old_session = self.app.test_client()
        old_csrf = self.csrf(old_session, "/login")
        old_session.post(
            "/login",
            data={
                "csrf": old_csrf,
                "username": "admin",
                "password": "AdminPassword123!",
            },
        )
        client = self.app.test_client()
        csrf = self.csrf(client)
        with patch("cotizaciones.auth.send_password_reset_email") as send:
            client.post(
                "/forgot-password",
                data={"csrf": csrf, "email": "admin@i-tsolutions.cl"},
            )
        reset_path = send.call_args.args[1].removeprefix("https://cotizaciones.example")
        response = client.get(reset_path)
        self.assertEqual(response.status_code, 200)
        with client.session_transaction() as current_session:
            csrf = current_session["csrf"]
        response = client.post(
            reset_path,
            data={
                "csrf": csrf,
                "password": "NewPassword123!",
                "password_confirmation": "NewPassword123!",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/login")
        with self.app.app_context(), connection() as database:
            user = database.execute(
                "SELECT password_hash,auth_version FROM users WHERE username='admin'"
            ).fetchone()
            token = database.execute(
                "SELECT used_at FROM password_reset_tokens"
            ).fetchone()
            audit = database.execute(
                """SELECT action FROM audit
                WHERE user_id=(SELECT id FROM users WHERE username='admin')"""
            ).fetchone()
        self.assertTrue(check_password_hash(user["password_hash"], "NewPassword123!"))
        self.assertEqual(user["auth_version"], 1)
        self.assertIsNotNone(token["used_at"])
        self.assertEqual(audit["action"], "restablecer_contrasena")
        self.assertEqual(client.get(reset_path).status_code, 302)
        self.assertEqual(old_session.get("/dashboard").location, "/login")

    def test_mail_requires_complete_graph_configuration(self):
        with self.app.app_context(), self.assertRaises(MailDeliveryError):
            send_password_reset_email(
                "admin@i-tsolutions.cl",
                "https://cotizaciones.example/reset-password/token",
                15,
            )


if __name__ == "__main__":
    unittest.main()

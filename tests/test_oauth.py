import os
import tempfile
import unittest
from unittest.mock import patch

from cotizaciones import create_app
from cotizaciones.db import connection


class FakeOAuthClient:
    def __init__(self, userinfo):
        self.userinfo = userinfo

    def authorize_access_token(self):
        return {"userinfo": self.userinfo}


class OAuthLoginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": os.path.join(cls.tmp.name, "test.db"),
                "UPLOAD_FOLDER": os.path.join(cls.tmp.name, "attachments"),
                "ADMIN_PASSWORD": "AdminPassword123!",
                "SECRET_KEY": "oauth-test-secret",
            }
        )
        with cls.app.app_context(), connection() as database:
            database.execute(
                "UPDATE users SET email=? WHERE username='admin'",
                ("admin@i-tsolutions.cl",),
            )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_login_shows_only_microsoft_action(self):
        page = self.app.test_client().get("/login").get_data(as_text=True)

        self.assertIn("O ingresa con tu cuenta Microsoft", page)
        self.assertNotIn('href="/login/google"', page)
        self.assertIn('href="/login/microsoft"', page)
        self.assertIn("Ingresar con Microsoft", page)
        self.assertIn('placeholder="Correo electrónico"', page)
        self.assertIn('data-password-toggle', page)
        self.assertIn('aria-label="Mostrar contraseña"', page)
        self.assertIn('href="/forgot-password"', page)

    def test_microsoft_email_logs_in_existing_user(self):
        fake = FakeOAuthClient(
            {
                "sub": "microsoft-user-id",
                "preferred_username": "ADMIN@I-TSOLUTIONS.CL",
            }
        )
        with patch("cotizaciones.auth.oauth.create_client", return_value=fake):
            response = self.app.test_client().get("/login/microsoft/callback")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/dashboard")

    def test_unknown_corporate_account_is_rejected(self):
        fake = FakeOAuthClient(
            {
                "sub": "microsoft-user-id",
                "preferred_username": "unknown@i-tsolutions.cl",
            }
        )
        client = self.app.test_client()
        with patch("cotizaciones.auth.oauth.create_client", return_value=fake):
            response = client.get("/login/microsoft/callback", follow_redirects=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn("La cuenta no está registrada en el portal", response.text)


if __name__ == "__main__":
    unittest.main()

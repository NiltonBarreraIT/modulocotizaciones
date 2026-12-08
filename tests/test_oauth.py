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

    def test_login_shows_google_and_microsoft_actions(self):
        page = self.app.test_client().get("/login").get_data(as_text=True)

        self.assertIn("O ingresa con tu cuenta corporativa", page)
        self.assertIn('href="/login/google"', page)
        self.assertIn('href="/login/microsoft"', page)
        self.assertIn("Ingresar con Google", page)
        self.assertIn("Ingresar con Microsoft", page)

    def test_verified_google_email_logs_in_existing_user(self):
        fake = FakeOAuthClient(
            {
                "sub": "google-user-id",
                "email": "ADMIN@I-TSOLUTIONS.CL",
                "email_verified": True,
            }
        )
        with patch("cotizaciones.auth.oauth.create_client", return_value=fake):
            response = self.app.test_client().get("/login/google/callback")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/dashboard")

    def test_unknown_corporate_account_is_rejected(self):
        fake = FakeOAuthClient(
            {
                "sub": "google-user-id",
                "email": "unknown@i-tsolutions.cl",
                "email_verified": True,
            }
        )
        client = self.app.test_client()
        with patch("cotizaciones.auth.oauth.create_client", return_value=fake):
            response = client.get("/login/google/callback", follow_redirects=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn("La cuenta no está registrada en el portal", response.text)


if __name__ == "__main__":
    unittest.main()

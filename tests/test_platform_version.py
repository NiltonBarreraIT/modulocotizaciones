import os
import tempfile
import unittest

from cotizaciones import create_app


class PlatformVersionTests(unittest.TestCase):
    def test_version_is_visible_and_endpoint_is_not_cached(self):
        with tempfile.TemporaryDirectory() as temporary:
            app = create_app(
                {
                    "TESTING": True,
                    "DATABASE_PATH": os.path.join(temporary, "test.db"),
                    "ADMIN_PASSWORD": "AdminPassword123!",
                    "SECRET_KEY": "platform-version-test-secret",
                    "PLATFORM_VERSION": "v-test-123",
                }
            )
            client = app.test_client()

            response = client.get("/platform/version")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json, {"version": "v-test-123"})
            self.assertEqual(response.headers["Cache-Control"], "no-store")

            login = client.get("/login").get_data(as_text=True)
            self.assertIn("Versión de la plataforma: v-test-123", login)
            self.assertIn("platform-version.js?v=v-test-123", login)


if __name__ == "__main__":
    unittest.main()

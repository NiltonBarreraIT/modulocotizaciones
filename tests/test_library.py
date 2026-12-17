import io
import tempfile
import unittest
from pathlib import Path

from cotizaciones import create_app
from cotizaciones.db import connection


class LibraryTests(unittest.TestCase):
    def test_admin_publishes_and_seller_downloads(self):
        with tempfile.TemporaryDirectory() as temp:
            app = create_app(
                {
                    "TESTING": True,
                    "SECRET_KEY": "test",
                    "DATABASE_PATH": str(Path(temp) / "library.db"),
                    "UPLOAD_FOLDER": temp,
                    "ADMIN_PASSWORD": "TestingPassword123!",
                }
            )
            client = app.test_client()
            self.assertEqual(client.get("/biblioteca/").status_code, 302)
            with app.app_context(), connection() as db:
                admin = db.execute(
                    "SELECT id FROM users WHERE username='admin'"
                ).fetchone()[0]
                seller = db.execute(
                    "INSERT INTO users(username,password_hash,role) "
                    "VALUES('seller','x','usuario')"
                ).lastrowid

            def login(uid):
                with client.session_transaction() as session:
                    session["user_id"] = uid
                    session["csrf"] = "test"

            def upload():
                return client.post(
                    "/biblioteca/formularios",
                    data={
                        "csrf": "test",
                        "title": "Ficha ABB",
                        "file": (io.BytesIO(b"test"), "ABB.xlsx"),
                    },
                )

            login(admin)
            self.assertEqual(upload().status_code, 302)
            login(seller)
            page = client.get("/biblioteca/").get_data(as_text=True)
            self.assertIn("Ficha ABB", page)
            self.assertNotIn("Publicar formulario", page)
            self.assertEqual(upload().status_code, 403)
            with client.get("/biblioteca/formularios/1") as response:
                self.assertEqual(response.data, b"test")
                self.assertIn("attachment", response.headers["Content-Disposition"])
            self.assertNotIn(
                "application-sheets", client.get("/new").get_data(as_text=True)
            )

import os
import tempfile
import unittest

from werkzeug.security import generate_password_hash

from cotizaciones import create_app
from cotizaciones.db import connection


class ClientPortfolioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": os.path.join(cls.tmp.name, "clients.db"),
                "ADMIN_PASSWORD": "AdminPassword123!",
                "SECRET_KEY": "client-portfolio-tests",
            }
        )
        with cls.app.app_context(), connection() as database:
            test_sellers = (
                ("seller1@its.cl", "Ana"),
                ("seller2@its.cl", "Luis"),
            )
            for username, first_name in test_sellers:
                database.execute(
                    """INSERT INTO users(
                    username,password_hash,role,first_name,last_name,email,phone
                    ) VALUES(?,?,?,?,?,?,?)""",
                    (
                        username,
                        generate_password_hash("UserPassword123!"),
                        "usuario",
                        first_name,
                        "Vendedor",
                        username,
                        "+56912345678",
                    ),
                )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def login(self, username, password):
        client = self.app.test_client()
        client.get("/login")
        with client.session_transaction() as session:
            csrf = session["csrf"]
        response = client.post(
            "/login",
            data={"csrf": csrf, "username": username, "password": password},
        )
        self.assertEqual(response.status_code, 302)
        with client.session_transaction() as session:
            return client, session["csrf"]

    def setUp(self):
        with self.app.app_context(), connection() as database:
            database.execute("DELETE FROM audit")
            database.execute("DELETE FROM quotes")
            database.execute("DELETE FROM client_sellers")
            database.execute("DELETE FROM clients")

    def test_client_coverage_filter_ignores_disabled_sellers(self):
        admin, _ = self.login("admin", "AdminPassword123!")
        with self.app.app_context(), connection() as database:
            database.execute(
                """INSERT INTO clients(name,active,created_at,updated_at)
                VALUES ('Cobertura pendiente',1,'',''), ('Cobertura vigente',1,'',''),
                       ('Cliente archivado',0,'','')"""
            )
            seller_id = database.execute(
                """INSERT INTO users(username,password_hash,role,is_active)
                VALUES ('disabled-coverage','hash','usuario',0)"""
            ).lastrowid
            database.execute(
                """INSERT INTO client_sellers(client_id,user_id)
                SELECT id,? FROM clients WHERE name='Cobertura pendiente'""",
                (seller_id,),
            )
            database.execute(
                """INSERT INTO client_sellers(client_id,user_id)
                SELECT clients.id,users.id FROM clients CROSS JOIN users
                WHERE clients.name='Cobertura vigente'
                  AND users.username='seller1@its.cl'"""
            )

        try:
            page = admin.get("/clients?status=active&coverage=none").get_data(
                as_text=True
            )
            self.assertIn("Cobertura pendiente", page)
            self.assertNotIn("Cobertura vigente", page)
            self.assertNotIn("Cliente archivado", page)
            self.assertIn("Sin vendedor activo</span>", page)
        finally:
            with self.app.app_context(), connection() as database:
                database.execute("DELETE FROM users WHERE id=?", (seller_id,))

    def test_clients_paginate_filtered_results_and_keep_edit_context(self):
        admin, token = self.login("admin", "AdminPassword123!")
        with self.app.app_context(), connection() as database:
            database.executemany(
                "INSERT INTO clients(name,tax_id,active,created_at,updated_at) "
                "VALUES(?,'',1,'2026-12-08','2026-12-08')",
                [(f"Cartera {index:02d}",) for index in range(1, 28)],
            )
            client_id = database.execute(
                "SELECT id FROM clients WHERE name='Cartera 26'"
            ).fetchone()[0]
        first = admin.get("/clients?q=Cartera&status=active").get_data(as_text=True)
        self.assertIn("Mostrando 1–25 de 27 clientes", first)
        self.assertNotIn("Cartera 26", first)
        query = "q=Cartera&status=active&page=2"
        second = admin.get(f"/clients?{query}").get_data(as_text=True)
        self.assertIn("Mostrando 26–27 de 27 clientes", second)
        self.assertIn("Cartera 26", second)
        self.assertNotIn("Cartera 25", second)
        edit_url = f"/clients/{client_id}/edit?{query}"
        edit = admin.get(edit_url).get_data(as_text=True)
        self.assertIn('href="/clients?q=Cartera&amp;status=active&amp;page=2"', edit)
        saved = admin.post(
            edit_url,
            data={"csrf": token, "name": "Cartera 26", "active": "1"},
        )
        self.assertTrue(saved.location.endswith(f"/clients?{query}"))

    def test_admin_assigns_clients_and_server_enforces_portfolio(self):
        admin, token = self.login("admin", "AdminPassword123!")
        listing = admin.get("/clients").get_data(as_text=True)
        self.assertIn('href="/clients/new">Agregar cliente</a>', listing)
        self.assertNotIn('name="seller_ids"', listing)
        form = admin.get("/clients/new").get_data(as_text=True)
        self.assertIn('name="seller_ids"', form)
        self.assertIn('href="/clients">Volver</a>', form)
        with self.app.app_context(), connection() as database:
            sellers = database.execute(
                "SELECT id,username FROM users WHERE username LIKE 'seller%'"
            ).fetchall()
            seller_ids = {row["username"]: row["id"] for row in sellers}

        created = admin.post(
            "/clients",
            data={
                "csrf": token,
                "name": "Cliente Norte",
                "tax_id": "76.111.111-1",
                "seller_ids": str(seller_ids["seller1@its.cl"]),
            },
        )
        self.assertEqual(created.status_code, 302)
        admin.post(
            "/clients",
            data={
                "csrf": token,
                "name": "Cliente Sur",
                "tax_id": "76.222.222-2",
                "seller_ids": str(seller_ids["seller2@its.cl"]),
            },
        )

        with self.app.app_context(), connection() as database:
            rows = database.execute(
                "SELECT id,name FROM clients ORDER BY name"
            ).fetchall()
            client_ids = {row["name"]: row["id"] for row in rows}

        seller, seller_token = self.login("seller1@its.cl", "UserPassword123!")
        filtered = admin.get(
            "/clients",
            query_string={
                "q": "761111111",
                "status": "active",
                "seller_id": seller_ids["seller1@its.cl"],
            },
        ).get_data(as_text=True)
        self.assertIn("Cliente Norte", filtered)
        self.assertNotIn("Cliente Sur", filtered)
        self.assertIn("Limpiar filtros", filtered)
        empty = admin.get("/clients?q=norte&status=inactive").get_data(as_text=True)
        self.assertIn("No se encontraron clientes con esos filtros", empty)
        form = seller.get("/new").get_data(as_text=True)
        self.assertIn("Cliente Norte", form)
        self.assertNotIn("Cliente Sur", form)

        allowed = seller.post(
            "/new",
            data={
                "csrf": seller_token,
                "client_id": client_ids["Cliente Norte"],
                "descripcion": "Solicitud autorizada",
                "intent": "review",
                "client_contact_name": "María Compras",
                "client_contact_position": "Compras",
                "client_email": "compras@norte.cl",
                "client_phone": "+56 2 2345 6789",
            },
        )
        self.assertEqual(allowed.status_code, 302)
        with self.app.app_context(), connection() as database:
            quote = database.execute(
                """SELECT id,version,client_id,data,client_contact_name,
                client_email,client_phone FROM quotes"""
            ).fetchone()
            self.assertEqual(quote["client_id"], client_ids["Cliente Norte"])
            self.assertIn("Cliente Norte", quote["data"])
            self.assertEqual(quote["client_contact_name"], "María Compras")
            self.assertEqual(quote["client_email"], "compras@norte.cl")
            self.assertEqual(quote["client_phone"], "+56 2 2345 6789")

        edited = seller.post(
            f"/quote/{quote['id']}/edit",
            data={
                "csrf": seller_token,
                "version": quote["version"],
                "client_id": client_ids["Cliente Norte"],
                "solicitud": "2026-11-26",
                "descripcion": "Solicitud autorizada actualizada",
                "client_contact_name": "pEDRO   PROYECTOS",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "proyectos@norte.cl",
                "client_phone": "",
            },
        )
        self.assertEqual(edited.status_code, 302)
        with self.app.app_context(), connection() as database:
            updated = database.execute(
                """SELECT client_contact_name,client_email,client_phone
                FROM quotes WHERE id=?""",
                (quote["id"],),
            ).fetchone()
        self.assertEqual(updated["client_contact_name"], "Pedro Proyectos")
        self.assertEqual(updated["client_email"], "proyectos@norte.cl")
        self.assertEqual(updated["client_phone"], "")
        admin, _ = self.login("admin", "AdminPassword123!")
        contacts = admin.get(f"/clients/{client_ids['Cliente Norte']}/edit").text
        self.assertIn("María Compras", contacts)
        self.assertIn("Ingeniero de proyectos", contacts)
        self.assertIn("Pedro Proyectos", contacts)

        rejected = seller.post(
            "/new",
            data={
                "csrf": seller_token,
                "client_id": client_ids["Cliente Sur"],
                "descripcion": "Intento fuera de cartera",
                "client_contact_name": "Contacto Sur",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "contacto@sur.cl",
            },
        )
        self.assertEqual(rejected.status_code, 403)

    def test_only_admin_can_manage_clients(self):
        seller, _ = self.login("seller1@its.cl", "UserPassword123!")
        self.assertEqual(seller.get("/clients").status_code, 403)


if __name__ == "__main__":
    unittest.main()

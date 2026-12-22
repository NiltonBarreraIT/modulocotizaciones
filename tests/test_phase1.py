import json
import os
import sqlite3
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from werkzeug.security import generate_password_hash

from cotizaciones import create_app
from cotizaciones.db import connection, iso, now


class PhaseOneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.database_path = os.path.join(cls.tmp.name, "test.db")
        cls.config = {
            "TESTING": True,
            "DATABASE_PATH": cls.database_path,
            "ADMIN_PASSWORD": "AdminPassword123!",
            "SECRET_KEY": "phase-one-test-secret",
        }
        cls.app = create_app(cls.config)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        with self.app.app_context(), connection() as database:
            database.execute("DELETE FROM import_batches")
            database.execute("DELETE FROM audit")
            database.execute("DELETE FROM quotes")
            database.execute("DELETE FROM clients")
            database.execute("DELETE FROM login_attempts")
            database.execute("DELETE FROM users WHERE role!='admin'")
            database.execute(
                "INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                ("user1", generate_password_hash("UserPassword123!"), "usuario"),
            )
            database.execute(
                "INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                ("user2", generate_password_hash("UserPassword123!"), "usuario"),
            )

    def login(self, username, password):
        client = self.app.test_client()
        client.get("/login")
        with client.session_transaction() as current_session:
            token = current_session["csrf"]
        response = client.post(
            "/login",
            data={"csrf": token, "username": username, "password": password},
        )
        self.assertEqual(response.status_code, 302)
        with client.session_transaction() as current_session:
            return client, current_session["csrf"]

    def test_factory_applies_migrations_without_losing_users(self):
        with self.app.app_context(), connection() as database:
            versions = database.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            ).fetchall()
            users_before = database.execute("SELECT count(*) FROM users").fetchone()[0]
        self.assertEqual(
            [row["version"] for row in versions],
            [
                "001_initial",
                "002_login_attempts",
                "003_integrity_and_import_preview",
                "004_commercial_workflow",
                "005_request_intake",
                "006_assignment_workflow",
                "007_offer_delivery",
                "008_deadlines_and_overdue",
                "009_net_commercial_values",
                "010_sync_sent_requests",
                "011_open_initial_commercial_status",
                "012_commercial_delivery_time",
                "013_quote_item_details",
                "014_commercial_supply_scope",
                "015_commercial_profit_fields",
                "016_quote_correlative",
                "017_commercial_status_after_delivery",
                "018_commercial_collaboration",
                "019_user_profiles",
                "020_master_catalogs",
                "021_password_change_required",
                "022_clients_and_portfolios",
                "023_quote_client_contact",
                "024_quote_client_contact_name",
                "025_quote_types_catalog",
                "026_seller_commercial_statuses",
                "027_password_resets",
                "028_system_roles",
                "029_user_active",
                "030_commercial_delivery_location",
                "031_quote_alert_reads",
                "032_request_submission",
                "033_client_contacts",
                "034_audit_lookup_indexes",
                "035_integration_quote_requests",
                "036_integration_quote_attachments",
                "037_quote_status_webhook_outbox",
                "038_form_recovery",
                "039_notification_preferences",
                "040_help_tour",
                "041_whatsapp",
                "042_whatsapp_requests",
                "043_whatsapp_receipts",
                "044_whatsapp_chat",
                "045_library_forms",
                "046_whatsapp_advance_preference",
                "047_whatsapp_advance_outbox",
                "048_whatsapp_advance_lease",
                "049_whatsapp_advance_receipts",
                "050_client_estimators",
            ],
        )

        second_app = create_app(self.config)
        with second_app.app_context(), connection() as database:
            users_after = database.execute("SELECT count(*) FROM users").fetchone()[0]
        self.assertEqual(users_after, users_before)

    def test_commercial_status_migration_normalizes_legacy_values(self):
        database = sqlite3.connect(":memory:")
        database.row_factory = sqlite3.Row
        database.execute(
            "CREATE TABLE quotes(id INTEGER PRIMARY KEY,data TEXT NOT NULL)"
        )
        legacy_statuses = {
            "Referencial": "Referencial",
            "Elaborando cotización": "Activa",
            "Abierta": "Activa",
            "Enviada": "Activa",
            "Postergada": "Activa",
            "Adjudicada": "Ganada",
            "Perdida": "Perdida",
            "Anulada": "Anulada",
        }
        for status in legacy_statuses:
            database.execute(
                "INSERT INTO quotes(data) VALUES(?)",
                (json.dumps({"estado": status}, ensure_ascii=False),),
            )
        migration = (
            Path(__file__).resolve().parents[1]
            / "migrations"
            / "026_seller_commercial_statuses.sql"
        )

        database.executescript(migration.read_text(encoding="utf-8"))

        migrated = [
            json.loads(row["data"])["estado"]
            for row in database.execute("SELECT data FROM quotes ORDER BY id")
        ]
        self.assertEqual(migrated, list(legacy_statuses.values()))
        database.close()

    def test_users_cannot_access_each_others_quotes(self):
        timestamp = iso(now())
        with self.app.app_context(), connection() as database:
            client_id = database.execute(
                "INSERT INTO clients(name,created_at,updated_at) VALUES(?,?,?)",
                ("Cliente privado", timestamp, timestamp),
            ).lastrowid
            database.execute(
                """INSERT INTO client_sellers(client_id,user_id)
                SELECT ?,id FROM users WHERE username=?""",
                (client_id, "user1"),
            )

        owner, owner_csrf = self.login("user1", "UserPassword123!")
        other, _ = self.login("user2", "UserPassword123!")
        admin, _ = self.login("admin", "AdminPassword123!")

        response = owner.post(
            "/new",
            data={
                "csrf": owner_csrf,
                "client_id": str(client_id),
                "descripcion": "Descripción",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "contacto@cliente.cl",
            },
        )
        self.assertEqual(response.status_code, 302)
        quote_path = response.headers["Location"]
        self.assertEqual(owner.get(quote_path).status_code, 200)
        self.assertEqual(other.get(quote_path).status_code, 403)
        self.assertEqual(admin.get(quote_path).status_code, 200)
        self.assertEqual(other.get("/users").status_code, 403)

    def test_user_deletion_protects_account_and_history(self):
        admin, token = self.login("admin", "AdminPassword123!")
        with self.app.app_context(), connection() as database:
            admin_id = database.execute(
                "SELECT id FROM users WHERE username='admin'"
            ).fetchone()[0]
            free_id = database.execute(
                "INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                ("nuevo", "hash", "usuario"),
            ).lastrowid
            linked_id = database.execute(
                "INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                ("vinculado", "hash", "usuario"),
            ).lastrowid
            database.execute(
                "INSERT INTO audit(user_id,action,at) VALUES(?,?,?)",
                (linked_id, "actividad", iso()),
            )
        page = admin.get("/users").get_data(as_text=True)
        self.assertIn(f'popovertarget="delete-user-{free_id}"', page)
        self.assertNotIn(f'popovertarget="delete-user-{admin_id}"', page)
        self.assertEqual(
            admin.post(f"/users/{admin_id}/delete", data={"csrf": token}).status_code,
            403,
        )
        blocked = admin.post(
            f"/users/{linked_id}/delete", data={"csrf": token}, follow_redirects=True
        )
        self.assertIn(
            "actividad registrada en el historial", blocked.get_data(as_text=True)
        )
        removed = admin.post(f"/users/{free_id}/delete", data={"csrf": token})
        self.assertEqual(removed.status_code, 302)
        with self.app.app_context(), connection() as database:
            self.assertIsNone(
                database.execute(
                    "SELECT id FROM users WHERE id=?", (free_id,)
                ).fetchone()
            )
            self.assertIsNotNone(
                database.execute(
                    "SELECT id FROM users WHERE id=?", (linked_id,)
                ).fetchone()
            )
            self.assertEqual(
                database.execute(
                    "SELECT user_id FROM audit WHERE action='eliminar_usuario'"
                ).fetchone()[0],
                admin_id,
            )

    def test_user_deletion_unassigns_clients_even_without_replacement(self):
        admin, token = self.login("admin", "AdminPassword123!")
        with self.app.app_context(), connection() as database:
            seller_id = database.execute(
                "SELECT id FROM users WHERE username='user1'"
            ).fetchone()["id"]
            client_id = database.execute(
                "INSERT INTO clients(name,created_at,updated_at) VALUES(?,?,?)",
                ("Cliente con cartera", iso(), iso()),
            ).lastrowid
            database.execute(
                "INSERT INTO client_sellers(client_id,user_id) VALUES(?,?)",
                (client_id, seller_id),
            )

        removed = admin.post(
            f"/users/{seller_id}/delete", data={"csrf": token}, follow_redirects=True
        )
        self.assertIn("Usuario eliminado", removed.get_data(as_text=True))
        with self.app.app_context(), connection() as database:
            client = database.execute(
                """SELECT clients.active, count(client_sellers.user_id) AS sellers
                FROM clients
                LEFT JOIN client_sellers ON client_sellers.client_id=clients.id
                WHERE clients.id=? GROUP BY clients.id, clients.active""",
                (client_id,),
            ).fetchone()
        self.assertEqual((client["active"], client["sellers"]), (1, 0))

    def test_user_deactivation_revokes_sessions_and_preserves_activity(self):
        admin, token = self.login("admin", "AdminPassword123!")
        seller, seller_token = self.login("user1", "UserPassword123!")
        with self.app.app_context(), connection() as database:
            user_id = database.execute(
                "SELECT id FROM users WHERE username='user1'"
            ).fetchone()[0]
            database.execute(
                "INSERT INTO audit(user_id,action,at) VALUES(?,?,?)",
                (user_id, "actividad", iso()),
            )

        path = f"/users/{user_id}/access"
        self.assertEqual(
            seller.post(f"{path}/disable", data={"csrf": seller_token}).status_code, 403
        )
        self.assertEqual(
            admin.post(f"{path}/disable", data={"csrf": token}).status_code, 302
        )
        self.assertIn("Desactivado", admin.get("/users").get_data(as_text=True))
        blocked = self.app.test_client()
        blocked.get("/login")
        with blocked.session_transaction() as session:
            blocked_token = session["csrf"]
        blocked.post(
            "/login",
            data={
                "csrf": blocked_token,
                "username": "user1",
                "password": "UserPassword123!",
            },
        )
        with blocked.session_transaction() as session:
            self.assertNotIn("user_id", session)
        self.assertEqual(
            admin.post(f"{path}/enable", data={"csrf": token}).status_code, 302
        )
        self.assertEqual(seller.get("/").status_code, 302)
        restored, _ = self.login("user1", "UserPassword123!")
        with restored.session_transaction() as session:
            self.assertEqual(session["user_id"], user_id)
        with self.app.app_context(), connection() as database:
            self.assertIsNotNone(
                database.execute(
                    "SELECT id FROM audit WHERE user_id=? AND action='actividad'",
                    (user_id,),
                ).fetchone()
            )

    def test_commercial_manager_has_approvals_but_no_system_administration(self):
        admin, token = self.login("admin", "AdminPassword123!")
        created_role = admin.post(
            "/catalogs/roles",
            data={"csrf": token, "name": "Jefatura comercial", "profile": "admin"},
        )
        self.assertEqual(created_role.status_code, 302)
        with self.app.app_context(), connection() as database:
            role_code = database.execute(
                "SELECT code FROM system_roles WHERE name=?", ("Jefatura comercial",)
            ).fetchone()[0]
            database.execute(
                "INSERT INTO users(username,password_hash,role,access_role) "
                "VALUES(?,?,?,?)",
                (
                    "gerente@i-tsolutions.cl",
                    generate_password_hash("ManagerPassword123!"),
                    "admin",
                    role_code,
                ),
            )
        manager, manager_token = self.login(
            "gerente@i-tsolutions.cl", "ManagerPassword123!"
        )
        approvals = manager.get("/approvals")
        self.assertEqual(approvals.status_code, 200)
        self.assertIn("Jefatura comercial", approvals.get_data(as_text=True))
        for path in ("/users", "/clients", "/catalogs", "/catalogs/roles"):
            self.assertEqual(manager.get(path).status_code, 403)
        denied = manager.post(
            "/catalogs/roles",
            data={"csrf": manager_token, "code": "superadmin", "name": "Cambio"},
        )
        self.assertEqual(denied.status_code, 403)
        denied = manager.post("/users/1/delete", data={"csrf": manager_token})
        self.assertEqual(denied.status_code, 403)

    def test_admin_creates_and_updates_complete_user_profile(self):
        admin, token = self.login("admin", "AdminPassword123!")
        listing = admin.get("/users").get_data(as_text=True)
        self.assertIn('href="/users/new">Crear usuario</a>', listing)
        self.assertNotIn('name="password"', listing)
        form = admin.get("/users/new").get_data(as_text=True)
        self.assertIn('name="password"', form)
        self.assertIn('href="/users">Volver</a>', form)
        created = admin.post(
            "/users",
            data={
                "csrf": token,
                "first_name": "María",
                "last_name": "González",
                "email": "maria.gonzalez@i-tsolutions.cl",
                "phone": "+56 9 1234 5678",
                "password": "ProfilePassword123!",
                "role": "usuario",
            },
        )
        self.assertEqual(created.status_code, 200)
        self.assertIn("María", created.get_data(as_text=True))
        with self.app.app_context(), connection() as database:
            profile = database.execute(
                "SELECT * FROM users WHERE email=?",
                ("maria.gonzalez@i-tsolutions.cl",),
            ).fetchone()
        self.assertEqual(profile["first_name"], "María")
        self.assertEqual(profile["last_name"], "González")
        self.assertEqual(profile["phone"], "+56912345678")
        self.assertEqual(profile["must_change_password"], 1)

        updated = admin.post(
            f"/users/{profile['id']}/profile",
            data={
                "csrf": token,
                "first_name": "María José",
                "last_name": "González",
                "email": "maria.gonzalez@i-tsolutions.cl",
                "phone": "09 8765 4321",
                "role": "usuario",
            },
        )
        self.assertEqual(updated.status_code, 302)
        with self.app.app_context(), connection() as database:
            profile = database.execute(
                "SELECT * FROM users WHERE id=?", (profile["id"],)
            ).fetchone()
        self.assertEqual(profile["first_name"], "María José")
        self.assertEqual(profile["phone"], "+56987654321")

        user, user_token = self.login(
            "maria.gonzalez@i-tsolutions.cl", "ProfilePassword123!"
        )
        forced = user.get("/")
        self.assertEqual(forced.status_code, 302)
        self.assertTrue(forced.headers["Location"].endswith("/change-password"))
        unchanged = user.post(
            "/change-password",
            data={
                "csrf": user_token,
                "password": "ProfilePassword123!",
                "password_confirmation": "ProfilePassword123!",
            },
        )
        self.assertEqual(unchanged.status_code, 400)
        changed = user.post(
            "/change-password",
            data={
                "csrf": user_token,
                "password": "PersonalPassword456!",
                "password_confirmation": "PersonalPassword456!",
            },
        )
        self.assertEqual(changed.status_code, 302)
        self.assertEqual(user.get("/").status_code, 200)

        admin_reset = admin.post(
            f"/users/{profile['id']}/password",
            data={
                "csrf": token,
                "password": "TemporaryPassword789!",
                "password_confirmation": "TemporaryPassword789!",
            },
        )
        self.assertEqual(admin_reset.status_code, 302)
        with self.app.app_context(), connection() as database:
            reset_profile = database.execute(
                "SELECT must_change_password FROM users WHERE id=?", (profile["id"],)
            ).fetchone()
        self.assertEqual(reset_profile["must_change_password"], 1)

    def test_pending_request_blocks_editing_until_taken(self):
        owner, owner_csrf = self.login("user1", "UserPassword123!")
        response = owner.post(
            "/new",
            data={
                "csrf": owner_csrf,
                "cliente": "Cliente",
                "descripcion": "Descripción",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "contacto@cliente.cl",
            },
        )
        quote_id = int(response.headers["Location"].rsplit("/", 1)[-1])
        with self.app.app_context(), connection() as database:
            database.execute(
                "UPDATE quotes SET last_user_edit_at=? WHERE id=?",
                (iso(now() - timedelta(hours=25)), quote_id),
            )

        self.assertEqual(owner.get(f"/quote/{quote_id}/edit").status_code, 403)
        admin, _ = self.login("admin", "AdminPassword123!")
        self.assertEqual(admin.get(f"/quote/{quote_id}/edit").status_code, 403)
        with self.app.app_context(), connection() as database:
            database.execute(
                "UPDATE quotes SET request_status='en_cotizacion' WHERE id=?",
                (quote_id,),
            )
        self.assertEqual(admin.get(f"/quote/{quote_id}/edit").status_code, 200)


if __name__ == "__main__":
    unittest.main()

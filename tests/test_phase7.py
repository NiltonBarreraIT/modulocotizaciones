import json
import os
import tempfile
import unittest
from datetime import timedelta
from html import unescape

from werkzeug.security import generate_password_hash

from cotizaciones import create_app
from cotizaciones.catalog_service import validate_catalog_selections
from cotizaciones.db import connection, iso, now
from cotizaciones.deadlines import local_today


class PhaseSevenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": os.path.join(cls.tmp.name, "test.db"),
                "UPLOAD_FOLDER": os.path.join(cls.tmp.name, "attachments"),
                "ADMIN_PASSWORD": "AdminPassword123!",
                "SECRET_KEY": "phase-seven-test-secret",
                "ASSIGNMENT_TARGET_HOURS": 1,
            }
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        with self.app.app_context(), connection() as database:
            database.execute("DELETE FROM catalog_entries")
            database.execute("DELETE FROM audit")
            database.execute("DELETE FROM quotes")
            database.execute("DELETE FROM login_attempts")
            database.execute("DELETE FROM users WHERE role!='admin'")
            seller = database.execute(
                "INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                (
                    "vendedor",
                    generate_password_hash("UserPassword123!"),
                    "usuario",
                ),
            ).lastrowid
            estimator = database.execute(
                "INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                (
                    "jean",
                    generate_password_hash("UserPassword123!"),
                    "usuario",
                ),
            ).lastrowid
            database.execute(
                "INSERT INTO quote_estimators(user_id) VALUES(?)", (estimator,)
            )
        self.seller_id = seller
        self.estimator_id = estimator

    def test_admin_manages_master_catalogs_used_in_general_data(self):
        seller, _ = self.login("vendedor")
        self.assertEqual(seller.get("/catalogs").status_code, 403)

        admin, csrf = self.login("admin")
        page = admin.get("/catalogs").get_data(as_text=True)
        self.assertIn("Catálogos maestros", page)
        self.assertIn("Áreas", page)
        self.assertIn("Marcas", page)

        area = admin.post(
            "/catalogs",
            data={"csrf": csrf, "kind": "area", "value": "Instrumentación"},
        )
        factory = admin.post(
            "/catalogs",
            data={"csrf": csrf, "kind": "fabrica", "value": "ABB"},
        )
        quote_type = admin.post(
            "/catalogs",
            data={
                "csrf": csrf,
                "kind": "tipo_cotizacion",
                "value": "Propuesta especial",
            },
        )
        self.assertEqual(area.status_code, 302)
        self.assertEqual(factory.status_code, 302)
        self.assertEqual(quote_type.status_code, 302)
        catalog_page = admin.get("/catalogs").get_data(as_text=True)
        self.assertIn("data-catalog-edit", catalog_page)
        self.assertIn("data-catalog-cancel", catalog_page)
        self.assertIn("data-catalog-menu", catalog_page)
        self.assertIn("data-catalog-delete", catalog_page)
        self.assertIn(">Acciones</summary>", catalog_page)
        self.assertIn(">Borrar</button>", catalog_page)
        self.assertIn("disabled data-catalog-field", catalog_page)
        self.assertIn('class="catalog-status-toggle"', catalog_page)
        self.assertIn('type="checkbox"', catalog_page)
        self.assertNotIn('<select form="catalog-', catalog_page)
        self.assertIn(">Instrumentación</span>", catalog_page)
        self.assertIn("Propuesta especial", catalog_page)

        request_form = seller.get("/new").get_data(as_text=True)
        self.assertIn('value="Propuesta especial"', request_form)

        seller, seller_csrf = self.login("vendedor")
        quote_id = self.create_request(
            seller, seller_csrf, "Cliente catálogo", "2026-11-18"
        )
        with self.app.app_context(), connection() as database:
            database.execute(
                "UPDATE quotes SET request_status='en_cotizacion' WHERE id=?",
                (quote_id,),
            )
            area_id = database.execute(
                "SELECT id FROM catalog_entries WHERE kind='area'"
            ).fetchone()[0]

        form = admin.get(f"/quote/{quote_id}/edit").get_data(as_text=True)
        self.assertIn('<select id="area" name="area">', form)
        self.assertIn('<select id="fabrica" name="fabrica">', form)
        self.assertIn('<label for="fabrica">Marca</label>', form)
        self.assertIn("Instrumentación", form)
        self.assertIn("ABB", form)

        deactivated = admin.post(
            f"/catalogs/{area_id}",
            data={"csrf": csrf, "value": "Instrumentación", "active": "0"},
        )
        self.assertEqual(deactivated.status_code, 302)
        form = admin.get(f"/quote/{quote_id}/edit").get_data(as_text=True)
        self.assertNotIn('<option value="Instrumentación"', form)

        deleted = admin.post(
            f"/catalogs/{area_id}/delete",
            data={"csrf": csrf},
        )
        self.assertEqual(deleted.status_code, 302)
        with self.app.app_context(), connection() as database:
            self.assertIsNone(
                database.execute(
                    "SELECT id FROM catalog_entries WHERE id=?", (area_id,)
                ).fetchone()
            )
            audit = database.execute(
                """SELECT action,before FROM audit
                WHERE quote_id IS NULL AND action='eliminar_catalogo'
                ORDER BY id DESC LIMIT 1"""
            ).fetchone()
        self.assertEqual(audit["action"], "eliminar_catalogo")
        self.assertIn("Instrumentación", audit["before"])

    def test_master_catalogs_reject_unknown_values_but_preserve_history(self):
        with self.app.app_context(), connection() as database:
            database.execute(
                """INSERT INTO catalog_entries(
                kind,value,active,created_at,updated_at
                ) VALUES(?,?,1,?,?)""",
                ("fabrica", "ABB", iso(), iso()),
            )

        with self.app.app_context():
            validate_catalog_selections({"fabrica": "ABB", "area": ""})
            validate_catalog_selections(
                {"fabrica": "Marca histórica", "area": ""},
                {"fabrica": "Marca histórica", "area": ""},
            )
            with self.assertRaisesRegex(ValueError, "Marca inválida"):
                validate_catalog_selections({"fabrica": "No registrada", "area": ""})

    def test_master_catalogs_paginate_areas_and_brands_independently(self):
        with self.app.app_context(), connection() as database:
            for kind, prefix in (("area", "Área"), ("fabrica", "Marca")):
                for index in range(12):
                    database.execute(
                        """INSERT INTO catalog_entries(
                        kind,value,active,created_at,updated_at
                        ) VALUES(?,?,1,?,?)""",
                        (kind, f"{prefix} {index:02d}", iso(), iso()),
                    )

        admin, _ = self.login("admin")
        first_page = admin.get("/catalogs").get_data(as_text=True)
        self.assertIn("Página 1 de 2 · 12 registro(s)", first_page)
        self.assertNotIn("Área 10", first_page)
        self.assertNotIn("Marca 10", first_page)

        area_page_two = admin.get("/catalogs?area_page=2&fabrica_page=1").get_data(
            as_text=True
        )
        self.assertIn("Área 10", area_page_two)
        self.assertNotIn("Área 00", area_page_two)
        self.assertIn("Marca 00", area_page_two)
        self.assertNotIn("Marca 10", area_page_two)
        self.assertIn("area_page=2&amp;fabrica_page=2", area_page_two)

    def test_admin_panel_groups_restricted_management_tools(self):
        seller, _ = self.login("vendedor")
        self.assertEqual(seller.get("/admin").status_code, 403)

        admin, _ = self.login("admin")
        response = admin.get("/admin")
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn("Panel de administración", page)
        for module in ("Catálogos", "Usuarios", "Importar", "Exportar"):
            self.assertIn(module, page)
        self.assertIn('href="/admin"', page)

    def login(self, username, password="UserPassword123!"):
        if username == "admin":
            password = "AdminPassword123!"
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

    def create_request(self, client, csrf, name, request_date, due_date=""):
        response = client.post(
            "/new",
            data={
                "csrf": csrf,
                "solicitud": request_date,
                "cliente": name,
                "descripcion": f"Solicitud para {name}",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "contacto@cliente.cl",
            },
        )
        self.assertEqual(response.status_code, 302)
        quote_id = int(response.headers["Location"].rsplit("/", 1)[-1])
        # This helper seeds historical scenarios directly; the public form always
        # assigns today's request date and does not allow users to change it.
        with self.app.app_context(), connection() as database:
            row = database.execute(
                "SELECT data FROM quotes WHERE id=?", (quote_id,)
            ).fetchone()
            data = json.loads(row["data"])
            data["solicitud"] = request_date
            database.execute(
                "UPDATE quotes SET data=?,due_date=? WHERE id=?",
                (json.dumps(data, ensure_ascii=False), due_date or None, quote_id),
            )
        return quote_id

    def test_deadline_age_overdue_dashboard_and_filters(self):
        with self.app.app_context():
            today = local_today()
        yesterday = (today - timedelta(days=1)).isoformat()
        seller, seller_csrf = self.login("vendedor")
        old_pending = self.create_request(
            seller, seller_csrf, "Pendiente atrasada", yesterday
        )
        active_overdue = self.create_request(
            seller, seller_csrf, "Cotización atrasada", yesterday, yesterday
        )
        fresh = self.create_request(
            seller, seller_csrf, "Solicitud vigente", today.isoformat()
        )

        with self.app.app_context(), connection() as database:
            database.execute(
                "UPDATE quotes SET created_at=? WHERE id=?",
                (iso(now() - timedelta(hours=2)), old_pending),
            )
            database.execute(
                """UPDATE quotes SET request_status='en_cotizacion',
                estimator_id=?,taken_at=? WHERE id=?""",
                (self.estimator_id, iso(), active_overdue),
            )
            saved_due = database.execute(
                "SELECT due_date FROM quotes WHERE id=?", (active_overdue,)
            ).fetchone()[0]
        self.assertEqual(saved_due, yesterday)

        admin, _ = self.login("admin")
        dashboard = admin.get("/dashboard").get_data(as_text=True)
        self.assertIn("Pendiente atrasada", dashboard)
        self.assertIn("Cotización atrasada", dashboard)
        self.assertIn("Pendiente de tomar fuera de plazo", dashboard)
        self.assertIn("Fecha límite vencida", dashboard)
        self.assertIn("Trabajo de hoy", dashboard)
        self.assertIn("Prioridades", dashboard)
        self.assertNotIn("today-status", dashboard)
        self.assertIn("1 de 2 fuera de plazo", dashboard)
        self.assertIn("Ver 2 solicitudes fuera de plazo", dashboard)
        self.assertNotIn("Hay atrasos", dashboard)

        estimator, _ = self.login("jean")
        for client in (admin, seller, estimator):
            page = client.get("/").get_data(as_text=True)
            alerts = page.split('class="deadline-alerts-panel"', 1)[1].split(
                "</details>", 1
            )[0]
            self.assertIn(f'href="/quote/{old_pending}"', alerts)
            self.assertIn(f'href="/quote/{active_overdue}"', alerts)
            self.assertIn(f'href="/quote/{fresh}"', alerts)
            self.assertIn("Atrasada ·", alerts)
            self.assertIn("Por vencer ·", alerts)

        overdue = (
            admin.get("/?timing=atrasadas").get_data(as_text=True).split("<main", 1)[1]
        )
        self.assertIn("Pendiente atrasada", overdue)
        self.assertIn("Cotización atrasada", overdue)
        self.assertNotIn("Solicitud vigente", overdue)
        self.assertIn("Atrasada", overdue)

        estimator_filter = (
            admin.get("/?cotizador=jean").get_data(as_text=True).split("<main", 1)[1]
        )
        self.assertIn("Cotización atrasada", estimator_filter)
        self.assertNotIn("Solicitud vigente", estimator_filter)

        detail = admin.get(f"/quote/{active_overdue}").get_data(as_text=True)
        self.assertIn("Fecha límite", detail)
        self.assertIn("Antigüedad", detail)
        self.assertIn("Atrasada", detail)

        self.assertNotEqual(fresh, old_pending)

    def test_home_tasks_respect_roles_and_private_drafts(self):
        seller, csrf = self.login("vendedor")
        estimator, _ = self.login("jean")
        admin, _ = self.login("admin")
        with self.app.app_context():
            today = local_today().isoformat()
        draft = self.create_request(seller, csrf, "Borrador privado", today)
        active = self.create_request(seller, csrf, "Pedido en curso", today)
        self.create_request(seller, csrf, "Pedido disponible", today)
        with self.app.app_context(), connection() as db:
            db.execute(
                "UPDATE quotes SET request_status='borrador_solicitud' WHERE id=?",
                (draft,),
            )
            db.execute(
                """UPDATE quotes SET request_status='en_cotizacion',
                estimator_id=? WHERE id=?""",
                (self.estimator_id, active),
            )

        def tasks(client):
            page = client.get("/dashboard").get_data(as_text=True)
            return page.split('class="home-tasks"', 1)[1].split("</section>", 1)[0]

        mine = tasks(seller)
        self.assertIn("Borrador privado", mine)
        self.assertIn('data-task="tracking"', mine)
        self.assertNotIn("Asignar cotizador", mine)
        work = tasks(estimator)
        self.assertIn("Continuar cotización", work)
        self.assertIn('data-task="available"', work)
        self.assertNotIn("Borrador privado", work)
        management = tasks(admin)
        self.assertIn("Cotizaciones en preparación", management)
        self.assertEqual(management.count(f'href="/quote/{active}"'), 1)
        self.assertIn("Asignar cotizador", management)
        self.assertNotIn("Borrador privado", management)

        with self.app.app_context(), connection() as db:
            db.execute(
                "UPDATE quotes SET workflow_status='en_revision' WHERE id=?",
                (active,),
            )
        self.assertIn(f"/approvals#offer-{active}", tasks(admin))
        self.assertNotIn('data-task="in_progress"', tasks(admin))
        self.assertNotIn("Revisar oferta", tasks(estimator))
        self.assertNotIn("Revisar oferta", tasks(seller))

    def test_list_search_by_rut_and_visible_client_names(self):
        seller, csrf = self.login("vendedor")
        admin, _ = self.login("admin")
        with self.app.app_context():
            today = local_today().isoformat()
        visible = self.create_request(seller, csrf, "Minera Norte", today)
        private = self.create_request(seller, csrf, "Minera Sur", today)
        with self.app.app_context(), connection() as db:
            client_id = db.execute(
                """INSERT INTO clients(name,tax_id,created_at,updated_at)
                VALUES(?,?,?,?)""",
                ("Minera Norte", "76.123.456-K", iso(), iso()),
            ).lastrowid
            db.execute("UPDATE quotes SET client_id=? WHERE id=?", (client_id, visible))
            db.execute(
                "UPDATE quotes SET request_status='borrador_solicitud' WHERE id=?",
                (private,),
            )
            self.addCleanup(self.remove_search_client, client_id)
        for rut in ("76.123.456-K", "76123456k", "76123456-K"):
            page = admin.get("/", query_string={"q": rut}).get_data(as_text=True)
            self.assertIn("Minera Norte", page)
        names = "/solicitudes/clientes?q=minera"
        self.assertEqual(admin.get(names).get_json(), ["Minera Norte"])
        self.assertEqual(seller.get(names).get_json(), ["Minera Norte", "Minera Sur"])
        self.assertEqual(seller.get("/solicitudes/clientes?q=m").get_json(), [])

    def remove_search_client(self, client_id):
        with self.app.app_context(), connection() as db:
            db.execute(
                "UPDATE quotes SET client_id=NULL WHERE client_id=?", (client_id,)
            )
            db.execute("DELETE FROM clients WHERE id=?", (client_id,))

    def test_list_attention_and_return_link(self):
        seller, csrf = self.login("vendedor")
        estimator, _ = self.login("jean")
        admin, _ = self.login("admin")
        with self.app.app_context():
            today = local_today().isoformat()
        active = self.create_request(seller, csrf, "Trabajo asignado", today)
        self.create_request(seller, csrf, "Trabajo disponible", today)
        with self.app.app_context(), connection() as db:
            db.execute(
                """UPDATE quotes SET request_status='en_cotizacion',
                estimator_id=? WHERE id=?""",
                (self.estimator_id, active),
            )

        def results(client):
            page = client.get("/?vista=atencion&q=Trabajo").get_data(as_text=True)
            return page.split('id="request-table"', 1)[1]

        self.assertIn("Trabajo disponible", results(admin))
        self.assertNotIn("Trabajo asignado", results(admin))
        self.assertIn("Trabajo asignado", results(estimator))
        self.assertNotIn("Trabajo disponible", results(estimator))
        self.assertIn("Sin coincidencias", results(seller))
        detail = estimator.get(
            f"/quote/{active}?vista=atencion&q=Trabajo&page=2"
        ).get_data(as_text=True)
        self.assertIn('href="/?q=Trabajo&vista=atencion&page=2"', unescape(detail))
        self.assertEqual(admin.get("/?vista=desconocida").status_code, 400)

    def test_quote_guide_follows_assignment_and_permissions(self):
        seller, csrf = self.login("vendedor")
        estimator, _ = self.login("jean")
        admin, _ = self.login("admin")
        with self.app.app_context():
            today = local_today().isoformat()
        quote_id = self.create_request(seller, csrf, "Proyecto Sur", today)
        url = f"/quote/{quote_id}"

        def guide(client):
            page = client.get(url).get_data(as_text=True)
            self.assertIn('id="quote-history"', page)
            return page.split('class="quote-guide"', 1)[1].split("</section>", 1)[0]

        self.assertIn("Solicitud recibida", guide(seller))
        self.assertIn('href="#estimator_id"', guide(admin))
        self.assertNotIn('href="#estimator_id"', guide(estimator))
        with self.app.app_context(), connection() as db:
            db.execute(
                """UPDATE quotes SET request_status='en_cotizacion',
                estimator_id=? WHERE id=?""",
                (self.estimator_id, quote_id),
            )
        self.assertIn("<strong>jean</strong>", guide(seller))
        self.assertIn("Preparar oferta", guide(estimator))
        self.assertNotIn("Preparar oferta", guide(seller))
        with self.app.app_context(), connection() as db:
            db.execute(
                "UPDATE quotes SET request_status='requiere_informacion' WHERE id=?",
                (quote_id,),
            )
        self.assertIn('href="#information-response"', guide(admin))
        self.assertNotIn('href="#information-response"', guide(seller))
        with self.app.app_context(), connection() as db:
            db.execute(
                """UPDATE quotes SET request_status='en_correccion' WHERE id=?""",
                (quote_id,),
            )
        self.assertIn("Corrección solicitada", guide(estimator))
        with self.app.app_context(), connection() as db:
            db.execute(
                "UPDATE quotes SET workflow_status='en_revision' WHERE id=?",
                (quote_id,),
            )
        self.assertIn(f"/approvals#offer-{quote_id}", guide(admin))
        self.assertNotIn("/approvals", guide(estimator))

    def test_help_topics_and_tour_follow_the_current_profile(self):
        guest = self.app.test_client()
        self.assertEqual(guest.get("/help").status_code, 302)
        seller, csrf = self.login("vendedor")
        estimator, _ = self.login("jean")
        admin, _ = self.login("admin")
        seller_help = seller.get("/help").text
        self.assertIn('data-topic="files"', seller_help)
        self.assertIn('data-topic="follow"', seller_help)
        self.assertNotIn('data-topic="approve"', seller_help)
        self.assertNotIn('data-topic="offer"', seller_help)
        self.assertIn('data-topic="take"', estimator.get("/help").text)
        fragment = admin.get("/help?panel=1").text
        self.assertIn('data-topic="admin"', fragment)
        self.assertIn('data-topic="approve"', fragment)
        self.assertNotIn("<html", fragment)
        self.assertIn('data-welcome="yes"', seller.get("/dashboard").text)
        self.assertEqual(seller.post("/help/tour").status_code, 400)
        result = seller.post("/help/tour", data={"csrf": csrf})
        self.assertTrue(result.get_json()["saved"])
        self.assertIn('data-welcome="no"', seller.get("/dashboard").text)
        self.assertIn('data-welcome="yes"', estimator.get("/dashboard").text)
        with self.app.app_context(), connection() as db:
            db.execute(
                "UPDATE users SET access_role='cotizador' WHERE id=?",
                (self.seller_id,),
            )
        self.assertIn('data-welcome="yes"', seller.get("/dashboard").text)

    def test_dashboard_is_the_home_after_login(self):
        client = self.app.test_client()
        client.get("/login")
        with client.session_transaction() as session:
            csrf = session["csrf"]
        response = client.post(
            "/login",
            data={
                "csrf": csrf,
                "username": "admin",
                "password": "AdminPassword123!",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/dashboard"))
        page = client.get(response.headers["Location"]).get_data(as_text=True)
        self.assertIn(">Inicio</a>", page)
        self.assertNotIn(">Tablero</a>", page)

    def test_dashboard_uses_historical_clp_when_commercial_total_is_missing(self):
        seller, csrf = self.login("vendedor")
        quote_id = self.create_request(
            seller, csrf, "Cliente con monto histórico", "2026-11-23"
        )
        older_quote_id = self.create_request(
            seller, csrf, "Cliente del año anterior", "2025-06-10"
        )
        with self.app.app_context(), connection() as database:
            quote = database.execute(
                "SELECT data FROM quotes WHERE id=?", (quote_id,)
            ).fetchone()
            data = json.loads(quote["data"])
            data["clp"] = "585000000"
            data["usd"] = "650000"
            data["estado"] = "Activa"
            data["vendedor"] = "Mario Ahumada"
            database.execute(
                "UPDATE quotes SET data=?,request_status='registrada' WHERE id=?",
                (json.dumps(data, ensure_ascii=False), quote_id),
            )
            older_quote = database.execute(
                "SELECT data FROM quotes WHERE id=?", (older_quote_id,)
            ).fetchone()
            older_data = json.loads(older_quote["data"])
            older_data["fecha"] = "2025-06-10"
            older_data["clp"] = "1000000"
            older_data["estado"] = "Activa"
            database.execute(
                "UPDATE quotes SET data=?,request_status='registrada' WHERE id=?",
                (json.dumps(older_data, ensure_ascii=False), older_quote_id),
            )

        dashboard = seller.get("/dashboard").get_data(as_text=True)
        recent = dashboard.split('<section class="panel home-recent-panel">', 1)[1]
        self.assertIn("CLP 585.000.000", unescape(recent).replace("\xa0", " "))
        self.assertNotIn("USD 650.000,00", dashboard)
        self.assertIn("Indicadores comerciales · 2026", dashboard)
        self.assertIn("Cotizaciones del año", dashboard)
        self.assertIn("Tasa de adjudicación", dashboard)
        self.assertIn("Negocios abiertos", dashboard)
        self.assertIn("Distribución comercial · 2026", dashboard)
        self.assertNotIn("Cartera activa", dashboard)
        self.assertNotIn("Pulso de solicitudes", dashboard)
        self.assertNotIn("Operación interna", dashboard)
        self.assertNotIn("Prioridades", dashboard)
        self.assertIn('name="year"', dashboard)
        self.assertIn('value="2026" selected', dashboard)
        self.assertIn("<th>Vendedor</th>", dashboard)
        self.assertIn("Mario Ahumada", dashboard)
        self.assertIn("<th>Etapa</th>", dashboard)
        self.assertIn("<th>Estado comercial</th>", dashboard)
        self.assertIn("Activa", dashboard)
        self.assertNotIn("<th>Responsable</th>", dashboard)

        older_dashboard = seller.get("/dashboard?year=2025").get_data(as_text=True)
        self.assertIn("Indicadores comerciales · 2025", older_dashboard)
        self.assertIn('value="2025" selected', older_dashboard)
        self.assertNotIn("Cartera activa", older_dashboard)

    def test_seller_can_follow_up_only_assigned_legacy_quotes(self):
        seller, csrf = self.login("vendedor")
        assigned = self.create_request(seller, csrf, "Legado asignado", "2025-06-10")
        other = self.create_request(seller, csrf, "Legado de otro", "2025-06-10")
        with self.app.app_context(), connection() as database:
            for quote_id, number, salesperson in (
                (assigned, "ITS-LEG-000101", " VENDEDOR "),
                (other, "ITS-LEG-000102", "otro"),
            ):
                row = database.execute(
                    "SELECT data FROM quotes WHERE id=?", (quote_id,)
                ).fetchone()
                data = json.loads(row["data"]) | {
                    "estado": "Activa",
                    "vendedor": salesperson,
                }
                database.execute(
                    "UPDATE quotes SET number=?,data=?,request_status='registrada' "
                    "WHERE id=?",
                    (number, json.dumps(data), quote_id),
                )

        dashboard = seller.get("/dashboard").get_data(as_text=True)
        self.assertIn("Mis cotizaciones del Legado", dashboard)
        self.assertIn("ITS-LEG-000101", dashboard)
        self.assertNotIn("ITS-LEG-000102", dashboard)
        listing = seller.get("/?origen=legado").get_data(as_text=True)
        self.assertIn("ITS-LEG-000101", listing)
        self.assertNotIn("ITS-LEG-000102", listing)

        detail = seller.get(f"/quote/{assigned}").get_data(as_text=True)
        self.assertIn("Actualizar estado", detail)
        self.assertIn("Respaldo del Legado", detail)
        self.assertNotIn("Solicitar aprobación", detail)
        admin, admin_csrf = self.login("admin")
        admin_detail = admin.get(f"/quote/{assigned}").get_data(as_text=True)
        self.assertNotIn("Solicitar aprobación", admin_detail)
        for endpoint in ("edit", "commercial"):
            self.assertEqual(
                admin.get(f"/quote/{assigned}/{endpoint}").status_code, 200
            )
        self.assertEqual(
            admin.post(
                f"/quote/{assigned}/workflow",
                data={"csrf": admin_csrf, "action": "submit"},
            ).status_code,
            403,
        )
        form = {"csrf": csrf, "estado": "Perdida", "justificacion": "Proceso cerrado"}
        self.assertEqual(
            seller.post(f"/quote/{other}/commercial-status", data=form).status_code,
            403,
        )
        self.assertEqual(
            seller.post(f"/quote/{assigned}/commercial-status", data=form).status_code,
            302,
        )
        self.assertIn("Perdida", seller.get("/dashboard").get_data(as_text=True))
        detail = admin.get(f"/quote/{assigned}").get_data(as_text=True)
        self.assertIn("Edición bloqueada", detail)
        for endpoint in ("edit", "commercial"):
            url = f"/quote/{assigned}/{endpoint}"
            self.assertNotIn(f'href="{url}"', detail)
            self.assertEqual(admin.get(url).status_code, 403)
            self.assertEqual(
                admin.post(url, data={"csrf": admin_csrf}).status_code, 403
            )

    def test_dashboard_ranks_adjudicated_sellers_for_selected_year(self):
        seller, csrf = self.login("vendedor")
        ranked_quotes = [
            (
                self.create_request(seller, csrf, "Adjudicada Ana 1", "2026-03-01"),
                "Ana Comercial",
                "2026-03-01",
                {"clp": "1000000"},
            ),
            (
                self.create_request(seller, csrf, "Adjudicada Ana 2", "2026-04-01"),
                "ana comercial",
                "2026-04-01",
                {"clp": "2500000"},
            ),
            (
                self.create_request(seller, csrf, "Adjudicada Mario", "2026-05-01"),
                "Mario Ahumada",
                "2026-05-01",
                {"usd": "1500"},
            ),
            (
                self.create_request(seller, csrf, "Adjudicada 2025", "2025-05-01"),
                "Hector Martinez",
                "2025-05-01",
                {"clp": "900000"},
            ),
        ]
        with self.app.app_context(), connection() as database:
            for quote_id, seller_name, quote_date, amounts in ranked_quotes:
                quote = database.execute(
                    "SELECT data FROM quotes WHERE id=?", (quote_id,)
                ).fetchone()
                data = json.loads(quote["data"])
                data["fecha"] = quote_date
                data["estado"] = "Ganada"
                data["vendedor"] = seller_name
                data.update(amounts)
                database.execute(
                    "UPDATE quotes SET data=?,request_status='registrada' WHERE id=?",
                    (json.dumps(data, ensure_ascii=False), quote_id),
                )

        dashboard = seller.get("/dashboard?year=2026").get_data(as_text=True)
        seller_panel = dashboard.split(
            '<section class="panel dashboard-seller-panel">', 1
        )[1].split("</section>", 1)[0]
        self.assertIn("Top vendedores · 2026", seller_panel)
        self.assertIn('data-seller="Ana Comercial"', seller_panel)
        self.assertIn('class="dashboard-seller-count">2</strong>', seller_panel)
        self.assertIn("CLP 3.500.000", seller_panel)
        self.assertIn('data-seller="Mario Ahumada"', seller_panel)
        self.assertIn("USD 1.500,00", seller_panel)
        self.assertNotIn("Hector Martinez", seller_panel)
        self.assertLess(
            seller_panel.index("Ana Comercial"), seller_panel.index("Mario Ahumada")
        )

        older_dashboard = seller.get("/dashboard?year=2025").get_data(as_text=True)
        older_seller_panel = older_dashboard.split(
            '<section class="panel dashboard-seller-panel">', 1
        )[1].split("</section>", 1)[0]
        self.assertIn("Top vendedores · 2025", older_seller_panel)
        self.assertIn('data-seller="Hector Martinez"', older_seller_panel)
        self.assertNotIn("Ana Comercial", older_seller_panel)

    def test_dashboard_award_rate_excludes_referential_quotes(self):
        seller, csrf = self.login("vendedor")
        quote_ids = [
            self.create_request(seller, csrf, f"Cotización {index}", "2026-06-01")
            for index in range(1, 5)
        ]
        statuses = ["Ganada", "Ganada", "Referencial", "Perdida"]
        with self.app.app_context(), connection() as database:
            for quote_id, status in zip(quote_ids, statuses, strict=True):
                quote = database.execute(
                    "SELECT data FROM quotes WHERE id=?", (quote_id,)
                ).fetchone()
                data = json.loads(quote["data"])
                data["estado"] = status
                data["vendedor"] = "Vendedor Prueba"
                database.execute(
                    "UPDATE quotes SET data=?,request_status='registrada' WHERE id=?",
                    (json.dumps(data, ensure_ascii=False), quote_id),
                )

        dashboard = seller.get("/dashboard?year=2026").get_data(as_text=True)
        rate_card = dashboard.split("Tasa de adjudicación", 1)[1].split("</div>", 1)[0]
        self.assertIn("67%", rate_card)
        self.assertIn("Sobre todas las cotizaciones menos referenciales", rate_card)

    def test_dashboard_excludes_annulled_quotes_from_every_kpi(self):
        seller, csrf = self.login("vendedor")
        quote_ids = [
            self.create_request(seller, csrf, f"Indicador {index}", "2026-06-15")
            for index in range(1, 6)
        ]
        statuses = ["Ganada", "Referencial", "Perdida", "Activa", "Anulada"]
        with self.app.app_context(), connection() as database:
            for quote_id, status in zip(quote_ids, statuses, strict=True):
                quote = database.execute(
                    "SELECT data FROM quotes WHERE id=?", (quote_id,)
                ).fetchone()
                data = json.loads(quote["data"])
                data["estado"] = status
                data["vendedor"] = "Vendedor Prueba"
                data["clp"] = "9000000" if status == "Anulada" else "1000000"
                database.execute(
                    "UPDATE quotes SET data=?,request_status='registrada' WHERE id=?",
                    (json.dumps(data, ensure_ascii=False), quote_id),
                )

        dashboard = seller.get("/dashboard?year=2026").get_data(as_text=True)
        quote_card = dashboard.split('data-metric="year-quotes"', 1)[1].split(
            "</div>", 1
        )[0]
        rate_card = dashboard.split('data-metric="win-rate"', 1)[1].split("</div>", 1)[
            0
        ]
        breakdown = dashboard.split(
            'aria-label="Distribución por estado comercial"', 1
        )[1].split("</section>", 1)[0]
        kpi_content = dashboard.split('<section class="panel home-recent-panel">', 1)[0]
        recent = dashboard.split('<section class="panel home-recent-panel">', 1)[1]

        self.assertIn("<strong>4</strong>", quote_card)
        self.assertIn("<strong>33%</strong>", rate_card)
        self.assertNotIn("Anulada", breakdown)
        for status in ("Ganada", "Referencial", "Perdida", "Activa"):
            self.assertIn(f'aria-label="{status}" aria-valuenow="25"', breakdown)
        self.assertIn("Anulada", recent)
        self.assertNotIn("CLP 9.000.000", kpi_content)

    def test_dashboard_open_businesses_excludes_reference_quotes(self):
        seller, csrf = self.login("vendedor")
        quote_ids = [
            self.create_request(seller, csrf, f"Negocio {index}", "2026-07-01")
            for index in range(1, 5)
        ]
        statuses = ["Activa", "Referencial", "Perdida", "Ganada"]
        with self.app.app_context(), connection() as database:
            for quote_id, status in zip(quote_ids, statuses, strict=True):
                quote = database.execute(
                    "SELECT data FROM quotes WHERE id=?", (quote_id,)
                ).fetchone()
                data = json.loads(quote["data"])
                data["estado"] = status
                database.execute(
                    "UPDATE quotes SET data=?,request_status='registrada' WHERE id=?",
                    (json.dumps(data, ensure_ascii=False), quote_id),
                )

        dashboard = seller.get("/dashboard?year=2026").get_data(as_text=True)
        open_card = dashboard.split("Negocios abiertos", 1)[1].split("</div>", 1)[0]
        self.assertIn("<strong>1</strong>", open_card)
        self.assertIn("Cotizaciones activas", open_card)

    def test_invalid_deadline_is_rejected_and_deadline_change_is_audited(self):
        seller, csrf = self.login("vendedor")
        invalid = seller.post(
            "/new",
            data={
                "csrf": csrf,
                "solicitud": "2026-11-17",
                "due_date": "2026-11-16",
                "cliente": "Plazo inválido",
                "descripcion": "La fecha no debe aceptarse",
                "client_contact_name": "Contacto Cliente",
                "client_contact_position": "Ingeniero de proyectos",
                "client_email": "contacto@cliente.cl",
            },
        )
        self.assertEqual(invalid.status_code, 400)

        quote_id = self.create_request(
            seller, csrf, "Editar plazo", "2026-11-17", "2026-11-18"
        )
        with self.app.app_context(), connection() as database:
            quote = database.execute(
                "SELECT version FROM quotes WHERE id=?", (quote_id,)
            ).fetchone()
        edited = seller.post(
            f"/quote/{quote_id}/edit",
            data={
                "csrf": csrf,
                "version": quote["version"],
                "solicitud": "2026-11-17",
                "due_date": "2026-11-20",
                "cliente": "Editar plazo",
                "descripcion": "Plazo corregido",
            },
        )
        self.assertEqual(edited.status_code, 403)
        with self.app.app_context(), connection() as database:
            saved = database.execute(
                "SELECT due_date FROM quotes WHERE id=?", (quote_id,)
            ).fetchone()[0]
            event = database.execute(
                """SELECT after FROM audit
                WHERE quote_id=? AND action='actualizar_plazo'""",
                (quote_id,),
            ).fetchone()
        self.assertEqual(saved, "2026-11-18")
        self.assertIsNone(event)


if __name__ == "__main__":
    unittest.main()

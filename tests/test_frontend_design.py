import os
import tempfile
import unittest

from cotizaciones import create_app


class FrontendDesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": os.path.join(cls.tmp.name, "test.db"),
                "UPLOAD_FOLDER": os.path.join(cls.tmp.name, "attachments"),
                "ADMIN_PASSWORD": "AdminPassword123!",
                "SECRET_KEY": "frontend-design-test-secret",
            }
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def login(self):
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
        return client

    def test_shell_has_compact_semantic_navigation(self):
        page = self.login().get("/dashboard").get_data(as_text=True)

        self.assertIn('class="app-header"', page)
        self.assertIn("<title>Portal Gestión de Cotización | ITS</title>", page)
        self.assertIn('class="brand-logo"', page)
        self.assertIn("its-solutions-logo.png", page)
        self.assertIn("theme.css?v=20261222-request-collaboration", page)
        self.assertIn("app.js?v=20261210-request-contacts", page)
        self.assertIn('alt="IT Solutions"', page)
        self.assertIn("<span>Portal Gestión de Cotización</span>", page)
        self.assertIn("data-nav-toggle", page)
        self.assertIn('aria-controls="primary-navigation"', page)
        self.assertIn('aria-expanded="false"', page)
        self.assertIn('id="primary-navigation"', page)
        self.assertIn('aria-current="page"', page)

    def test_design_tokens_and_font_fallback(self):
        response = self.app.test_client().get("/static/theme.css")
        css = response.get_data(as_text=True)
        response.close()

        for token in (
            "--color-ink: #07334d",
            "--color-action: #0079ad",
            "--color-canvas: #edf3f6",
            "--color-warning: #a86400",
            "--color-danger: #b4232d",
            "--radius-control: 4px",
            "--radius-panel: 6px",
            "--space-6: 24px",
        ):
            self.assertIn(token, css.lower())
        self.assertIn('font-family: "Segoe UI", system-ui, sans-serif', css)
        self.assertNotIn("fonts.googleapis.com", css)
        self.assertIn("header .profile-menu-panel button.secondary", css)
        self.assertIn("color:var(--its-navy)", css)
        self.assertIn("[hidden] {", css)
        self.assertIn("display: none !important", css)
        self.assertIn(".catalog-edit-actions[hidden] {display:none}", css)
        self.assertIn(".catalog-action-menu[hidden] {display:none}", css)
        self.assertIn(".catalog-panel>.scroll {overflow:visible}", css)

    def test_dashboard_puts_operational_summary_before_commercial_summary(self):
        page = self.login().get("/dashboard").get_data(as_text=True)

        self.assertIn("data-dashboard-today", page)
        self.assertIn("data-commercial-summary", page)
        operational = page.index("data-dashboard-today")
        commercial = page.index("data-commercial-summary")
        self.assertLess(operational, commercial)

    def test_quote_filters_have_progressive_controls_and_removal_links(self):
        page = (
            self.login()
            .get("/?cliente=Acme&vendedor=Mar%C3%ADa")
            .get_data(as_text=True)
        )

        self.assertIn("data-filter-toggle", page)
        self.assertIn("data-filter-panel", page)
        self.assertIn('aria-controls="secondary-filters" aria-expanded="false"', page)
        self.assertIn('class="filter-chip"', page)
        self.assertIn("vendedor=Mar", page)

    def test_request_form_has_three_named_sections(self):
        page = self.login().get("/new").get_data(as_text=True)

        self.assertIn('data-form-section="request"', page)
        self.assertIn('data-form-section="contact"', page)
        self.assertIn('data-form-section="requirement"', page)
        self.assertIn("Persona de contacto", page)
        self.assertIn('name="tipo_cotizacion"', page)
        self.assertIn('name="solicitud" type="date"', page)
        self.assertIn('readonly aria-readonly="true"', page)
        self.assertLess(
            page.index('name="tipo_cotizacion"'),
            page.index('name="solicitud"'),
        )
        self.assertLess(page.index('name="solicitud"'), page.index('name="due_date"'))
        self.assertIn('data-initial-attachments data-max-files="5"', page)
        self.assertIn('name="files"', page)
        self.assertIn("Agregar otro archivo", page)
        self.assertIn("1 de 5", page)
        for quote_type in (
            "Referencial",
            "Comercial",
            "Técnica-Comercial",
            "Técnica",
        ):
            self.assertIn(f'value="{quote_type}"', page)

    def test_won_status_requests_the_order_reference(self):
        with self.app.test_client().get("/static/app.js") as response:
            script = response.get_data(as_text=True)

        self.assertIn("Ingrese la referencia de la orden", script)
        self.assertNotIn("Ingrese orden de compra", script)

    def test_quote_list_shows_quotation_type_column(self):
        page = self.login().get("/").get_data(as_text=True)

        self.assertIn("<th>Tipo de cotización</th>", page)
        self.assertIn('colspan="11"', page)

    def test_admin_panel_uses_module_list(self):
        page = self.login().get("/admin").get_data(as_text=True)

        self.assertIn('class="admin-module-list"', page)
        self.assertNotIn('class="admin-module-grid"', page)

    def test_admin_modules_are_grouped_and_ordered_by_workflow(self):
        page = self.login().get("/admin").get_data(as_text=True)

        self.assertIn('data-admin-group="configuration"', page)
        self.assertIn('data-admin-group="data"', page)
        self.assertNotIn("admin-module-icon", page)
        labels = ("Catálogos", "Clientes", "Usuarios", "Importar", "Exportar")
        positions = [page.index(label) for label in labels]
        self.assertEqual(positions, sorted(positions))

    def test_secondary_admin_pages_use_shared_document_structure(self):
        client = self.login()

        for path in ("/clients", "/users", "/catalogs", "/import"):
            page = client.get(path).get_data(as_text=True)
            self.assertIn('class="page-heading', page, path)
            self.assertIn('class="surface', page, path)

        for path in ("/clients", "/users", "/catalogs", "/approvals"):
            page = client.get(path).get_data(as_text=True)
            self.assertIn('class="data-table', page, path)
        approvals = client.get("/approvals").get_data(as_text=True)
        for heading in ("offers-heading", "approved-offers-heading"):
            section = approvals.split(
                f'class="page-heading approval-section" aria-labelledby="{heading}">', 1
            )[1].split("</section>", 1)[0]
            self.assertLess(section.index(f'id="{heading}"'), section.index("<table"))

    def test_master_catalogs_use_parallel_read_only_tables(self):
        client = self.login()
        page = client.get("/catalogs").get_data(as_text=True)

        self.assertIn('class="catalogs-grid"', page)
        self.assertIn('data-catalog="area"', page)
        self.assertIn('data-catalog="fabrica"', page)
        self.assertIn('data-catalog="tipo_cotizacion"', page)
        self.assertIn("Tipos de cotización", page)
        self.assertIn("<th>Nombre</th><th>Estado</th><th>Acciones</th>", page)
        self.assertEqual(page.count('<details class="surface catalog-panel"'), 3)
        self.assertNotIn('data-catalog="area" open', page)
        expanded = client.get("/catalogs?expanded=area").get_data(as_text=True)
        self.assertIn('data-catalog="area" open', expanded)
        self.assertNotIn('data-catalog="fabrica" open', expanded)

    def test_empty_installation_explains_the_setup_sequence(self):
        page = self.login().get("/dashboard").get_data(as_text=True)

        self.assertIn("data-empty-setup", page)
        steps = [
            page.index("Crear cliente"),
            page.index("Asignar vendedor"),
            page.index("Registrar solicitud"),
        ]
        self.assertEqual(steps, sorted(steps))

    def test_quote_empty_states_distinguish_filters_from_missing_data(self):
        client = self.login()
        filtered = client.get("/?cliente=Cliente+inexistente").get_data(as_text=True)
        empty = client.get("/").get_data(as_text=True)

        self.assertIn('data-empty-state="filtered"', filtered)
        self.assertIn("Limpiar filtros", filtered)
        self.assertIn('data-empty-state="quotes"', empty)
        self.assertIn("Nueva solicitud", empty)

    def test_flash_messages_distinguish_errors_from_success(self):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["_flashes"] = [
                ("error", "No se pudo guardar"),
                ("message", "Cambios guardados"),
            ]

        page = client.get("/login").get_data(as_text=True)
        self.assertIn('class="flash flash-error" role="alert"', page)
        self.assertIn('class="flash flash-message" role="status"', page)

    def test_responsive_and_accessibility_contracts_are_preserved(self):
        response = self.app.test_client().get("/static/theme.css")
        css = response.get_data(as_text=True)
        response.close()

        self.assertIn(":focus-visible", css)
        self.assertIn("@media (prefers-reduced-motion: reduce)", css)
        self.assertIn(".mobile-scroll-hint", css)
        self.assertIn("overflow-x: auto", css)
        self.assertIn("@media (max-width:700px)", css)
        self.assertRegex(css, r"\.nav-toggle \{[^}]*width:44px;min-height:44px")

    def test_only_static_assets_can_be_reused(self):
        client = self.login()
        for path in ("/dashboard", "/notifications", "/new"):
            self.assertEqual(client.get(path).headers["Cache-Control"], "no-store")
        with client.get("/static/accessibility.css") as response:
            self.assertEqual(response.headers["Cache-Control"], "private, no-cache")
            tag = response.headers["ETag"]
        with client.get(
            "/static/accessibility.css", headers={"If-None-Match": tag}
        ) as cached:
            self.assertEqual(cached.status_code, 304)
        with client.get("/static/its-solutions-logo.png?v=1") as logo:
            self.assertIn("max-age=86400", logo.headers["Cache-Control"])

    def test_list_search_instructions_are_visible_and_linked(self):
        page = self.login().get("/").text
        self.assertIn('aria-describedby="search-hint"', page)
        self.assertIn('id="search-hint"', page)
        self.assertIn("accessibility.css", page)
        self.assertIn('id="main-content" tabindex="-1"', page)

    def test_shell_exposes_keyboard_skip_navigation(self):
        page = self.login().get("/dashboard").get_data(as_text=True)

        self.assertIn('class="skip-link"', page)
        self.assertIn('href="#main-content"', page)
        self.assertIn('id="main-content"', page)


if __name__ == "__main__":
    unittest.main()

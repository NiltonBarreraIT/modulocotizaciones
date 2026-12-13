import sqlite3
import unittest
from unittest.mock import MagicMock

from cotizaciones.db import CompatRow, Database, postgres_sql
from scripts import migrate_sqlite_to_postgres as postgres_migration


class PostgreSQLCompatibilityTests(unittest.TestCase):
    def test_legacy_roles_migrate_to_explicit_profiles(self):
        with sqlite3.connect(":memory:") as source:
            files = postgres_migration.sqlite_migration_files()
            role_migration = next(
                index
                for index, path in enumerate(files)
                if path.stem == "028_system_roles"
            )
            for migration in files[:role_migration]:
                source.executescript(migration.read_text(encoding="utf-8"))
            source.executemany(
                "INSERT INTO users(id,username,password_hash,role) VALUES(?,?,?,?)",
                [
                    (1, "nilton.barrera@i-tsolutions.cl", "hash", "admin"),
                    (2, "gerencia", "hash", "admin"),
                    (3, "cotiza", "hash", "usuario"),
                    (4, "vende", "hash", "usuario"),
                ],
            )
            source.execute("INSERT INTO quote_estimators(user_id) VALUES(3)")
            for migration in files[role_migration:]:
                source.executescript(migration.read_text(encoding="utf-8"))
            roles = source.execute(
                "SELECT code FROM effective_user_roles ORDER BY user_id"
            ).fetchall()
        self.assertEqual(
            roles,
            [("superadmin",), ("gerente_comercial",), ("cotizador",), ("vendedor",)],
        )

    def test_migrator_covers_current_schema_without_duplicate_tables(self):
        tables = postgres_migration.TABLES
        self.assertEqual(len(tables), len(set(tables)))
        self.assertIn("clients", tables)
        self.assertIn("client_sellers", tables)
        self.assertIn("client_contacts", tables)
        self.assertLess(tables.index("users"), tables.index("quotes"))
        self.assertLess(tables.index("clients"), tables.index("quotes"))
        self.assertLess(tables.index("quotes"), tables.index("quote_items"))

    def test_migrator_applies_every_postgresql_migration(self):
        versions = [path.stem for path in postgres_migration.postgres_migration_files()]
        self.assertEqual(versions, sorted(versions))
        self.assertEqual(versions[-1], "018_integration_quote_attachments")

        sqlite_versions = [
            path.stem for path in postgres_migration.sqlite_migration_files()
        ]
        self.assertEqual(sqlite_versions, sorted(sqlite_versions))
        self.assertEqual(sqlite_versions[-1], "036_integration_quote_attachments")

    def test_migrator_skips_tables_absent_from_legacy_sqlite(self):
        source = sqlite3.connect(":memory:")
        try:
            self.assertIsNone(
                postgres_migration.copy_table(source, MagicMock(), "clients")
            )
        finally:
            source.close()

    def test_migrator_updates_only_an_in_memory_copy_of_legacy_sqlite(self):
        source = sqlite3.connect(":memory:")
        try:
            first_migration = postgres_migration.sqlite_migration_files()[0]
            source.executescript(first_migration.read_text(encoding="utf-8"))
            source.execute(
                """CREATE TABLE schema_migrations(
                version TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
                )"""
            )
            source.execute(
                "INSERT INTO schema_migrations(version,applied_at) VALUES(?,?)",
                (first_migration.stem, "2026-01-01T00:00:00+00:00"),
            )
            source.commit()

            staged = postgres_migration.current_sqlite_copy(source)
            try:
                latest = staged.execute(
                    "SELECT version FROM schema_migrations "
                    "ORDER BY version DESC LIMIT 1"
                ).fetchone()[0]
                self.assertEqual(latest, "036_integration_quote_attachments")
                self.assertTrue(
                    postgres_migration.sqlite_table_exists(
                        staged, "password_reset_tokens"
                    )
                )
            finally:
                staged.close()

            source_latest = source.execute(
                "SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1"
            ).fetchone()[0]
            self.assertEqual(source_latest, "001_initial")
        finally:
            source.close()

    def test_qmark_translation_preserves_quoted_question_marks(self):
        translated = postgres_sql(
            "SELECT '?' AS literal, value FROM example WHERE id=? AND note='it''s?'"
        )
        self.assertEqual(
            translated,
            "SELECT '?' AS literal, value FROM example WHERE id=%s AND note='it''s?'",
        )

    def test_json_and_nocase_sql_are_translated(self):
        translated = postgres_sql(
            "SELECT json_extract(data,'$.cliente') FROM quotes "
            "ORDER BY number COLLATE NOCASE"
        )
        self.assertIn("data::jsonb ->> 'cliente'", translated)
        self.assertNotIn("json_extract", translated)
        self.assertNotIn("NOCASE", translated)

    def test_postgres_inserts_return_ids_and_immediate_begin_locks(self):
        database = Database(None, "postgresql")
        insert = database._postgres_statement(
            "INSERT INTO users(username,password_hash,role) VALUES(?,?,?)"
        )
        self.assertTrue(insert.endswith("RETURNING id"))
        self.assertIn("%s", insert)
        self.assertIn(
            "pg_advisory_xact_lock",
            database._postgres_statement("BEGIN IMMEDIATE"),
        )

    def test_execute_omits_empty_parameters_for_literal_percent_signs(self):
        raw_connection = MagicMock()
        cursor = raw_connection.cursor.return_value
        database = Database(raw_connection, "postgresql")

        database.execute("SELECT 1 WHERE 'en_revision' LIKE '%en_revision%'")

        cursor.execute.assert_called_once_with(
            "SELECT 1 WHERE 'en_revision' LIKE '%en_revision%'"
        )

    def test_execute_passes_non_empty_parameters(self):
        raw_connection = MagicMock()
        cursor = raw_connection.cursor.return_value
        database = Database(raw_connection, "postgresql")

        database.execute("SELECT * FROM quotes WHERE id=?", (7,))

        cursor.execute.assert_called_once_with("SELECT * FROM quotes WHERE id=%s", (7,))

    def test_compat_row_supports_mapping_and_numeric_access(self):
        row = CompatRow(("id", "name"), (7, "ITS"))
        self.assertEqual(row[0], 7)
        self.assertEqual(row["name"], "ITS")
        self.assertEqual(dict(row), {"id": 7, "name": "ITS"})


if __name__ == "__main__":
    unittest.main()

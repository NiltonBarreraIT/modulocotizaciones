"""Copy an existing ITS SQLite database into an empty PostgreSQL database."""

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

import psycopg
from psycopg import sql

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SQLITE = PROJECT_ROOT / "cotizaciones.db"
POSTGRES_MIGRATIONS = PROJECT_ROOT / "migrations_postgresql"
SQLITE_MIGRATIONS = PROJECT_ROOT / "migrations"

TABLES = (
    "system_roles",
    "users",
    "whatsapp_links",
    "whatsapp_events",
    "form_recovery",
    "login_attempts",
    "clients",
    "client_contacts",
    "client_sellers",
    "client_estimators",
    "password_reset_tokens",
    "password_reset_requests",
    "quotes",
    "whatsapp_requests",
    "integration_quote_requests",
    "audit",
    "quote_alert_reads",
    "import_batches",
    "quote_estimators",
    "quote_commercial",
    "quote_items",
    "quote_versions",
    "quote_comments",
    "quote_attachments",
    "quote_deliveries",
    "quote_number_sequence",
    "catalog_entries",
    "library_forms",
)

IDENTITY_TABLES = (
    "users",
    "clients",
    "client_contacts",
    "quotes",
    "audit",
    "password_reset_tokens",
    "password_reset_requests",
    "quote_items",
    "quote_versions",
    "quote_comments",
    "quote_attachments",
    "quote_deliveries",
    "catalog_entries",
    "library_forms",
)

CATALOG_SEEDS = {
    ("tipo_cotizacion", "Referencial"),
    ("tipo_cotizacion", "Comercial"),
    ("tipo_cotizacion", "Técnica-Comercial"),
    ("tipo_cotizacion", "Técnica"),
}


def arguments():
    parser = argparse.ArgumentParser(
        description=(
            "Migra cotizaciones.db a una base PostgreSQL vacía y verifica todos "
            "los registros copiados."
        )
    )
    parser.add_argument(
        "--sqlite",
        type=Path,
        default=DEFAULT_SQLITE,
        help=f"Base SQLite de origen (predeterminado: {DEFAULT_SQLITE})",
    )
    parser.add_argument(
        "--postgres-url",
        default=os.environ.get("DATABASE_URL"),
        help="URL PostgreSQL; por seguridad también puede usar DATABASE_URL.",
    )
    return parser.parse_args()


def sqlite_columns(database, table):
    return [row[1] for row in database.execute(f'PRAGMA table_info("{table}")')]


def sqlite_table_exists(database, table):
    return (
        database.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        is not None
    )


def postgres_migration_files():
    return sorted(POSTGRES_MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"))


def sqlite_migration_files():
    return sorted(SQLITE_MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"))


def current_sqlite_copy(source):
    staged = sqlite3.connect(":memory:")
    source.backup(staged)
    staged.execute("PRAGMA foreign_keys=ON")
    staged.execute(
        """CREATE TABLE IF NOT EXISTS schema_migrations(
        version TEXT PRIMARY KEY,
        applied_at TEXT NOT NULL
        )"""
    )
    for migration in sqlite_migration_files():
        version = migration.stem
        if staged.execute(
            "SELECT 1 FROM schema_migrations WHERE version=?", (version,)
        ).fetchone():
            continue
        escaped_version = version.replace("'", "''")
        applied_at = datetime.now(UTC).isoformat(timespec="seconds")
        escaped_applied_at = applied_at.replace("'", "''")
        staged.executescript(
            "BEGIN IMMEDIATE;\n"
            + migration.read_text(encoding="utf-8")
            + "\nINSERT INTO schema_migrations(version,applied_at) "
            + f"VALUES('{escaped_version}','{escaped_applied_at}');\nCOMMIT;"
        )
    foreign_key_errors = staged.execute("PRAGMA foreign_key_check").fetchall()
    if foreign_key_errors:
        staged.close()
        raise RuntimeError(
            "La copia SQLite actualizada no superó la comprobación de claves foráneas."
        )
    return staged


def rows_digest(rows):
    serialized = [
        json.dumps(list(row), ensure_ascii=False, separators=(",", ":"), default=str)
        for row in rows
    ]
    serialized.sort()
    digest = hashlib.sha256()
    for row in serialized:
        digest.update(row.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def target_table_exists(target, table):
    with target.cursor() as cursor:
        cursor.execute("SELECT to_regclass(%s)", (f"public.{table}",))
        return cursor.fetchone()[0] is not None


def ensure_empty_target(target):
    occupied = []
    with target.cursor() as cursor:
        for table in TABLES:
            if table == "quote_number_sequence":
                cursor.execute("SELECT to_regclass(%s)", (f"public.{table}",))
                if cursor.fetchone()[0] is None:
                    continue
                cursor.execute("SELECT current_value FROM quote_number_sequence")
                values = [row[0] for row in cursor.fetchall()]
                if values not in ([], [0]):
                    occupied.append(
                        f"quote_number_sequence={len(values)} (valor no inicial)"
                    )
                continue
            cursor.execute("SELECT to_regclass(%s)", (f"public.{table}",))
            if cursor.fetchone()[0] is None:
                continue
            if table == "catalog_entries":
                cursor.execute("SELECT kind,value FROM catalog_entries")
                catalog_rows = set(cursor.fetchall())
                if catalog_rows.issubset(CATALOG_SEEDS):
                    continue
            if table == "system_roles":
                cursor.execute("SELECT code,name,description,profile FROM system_roles")
                seeded_roles = {
                    (
                        "vendedor",
                        "Vendedor",
                        "Ingresa solicitudes y consulta su cartera.",
                        "usuario",
                    ),
                    (
                        "cotizador",
                        "Cotizador",
                        "Prepara ofertas y solicita aprobación.",
                        "cotizador",
                    ),
                    (
                        "gerente_comercial",
                        "Gerente comercial",
                        "Gestiona el flujo comercial y las aprobaciones.",
                        "admin",
                    ),
                    (
                        "superadmin",
                        "Superadministrador",
                        "Administra el sistema y el flujo comercial.",
                        "admin",
                    ),
                }
                if set(cursor.fetchall()).issubset(seeded_roles):
                    continue
            cursor.execute(
                sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
            )
            count = cursor.fetchone()[0]
            if count:
                occupied.append(f"{table}={count}")
    if occupied:
        raise RuntimeError(
            "La base PostgreSQL de destino no está vacía: " + ", ".join(occupied)
        )


def apply_postgres_migrations(target):
    with target.cursor() as cursor:
        cursor.execute(
            """CREATE TABLE IF NOT EXISTS schema_migrations(
            version TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL
            )"""
        )
        for migration in postgres_migration_files():
            version = migration.stem
            cursor.execute(
                "SELECT 1 FROM schema_migrations WHERE version=%s", (version,)
            )
            if cursor.fetchone():
                continue
            cursor.execute(migration.read_text(encoding="utf-8"))
            cursor.execute(
                """INSERT INTO schema_migrations(version,applied_at)
                VALUES(%s,%s)""",
                (version, datetime.now(UTC).isoformat(timespec="seconds")),
            )


def prepare_target_for_copy(source, target):
    with target.cursor() as cursor:
        if target_table_exists(target, "quote_number_sequence"):
            cursor.execute("DELETE FROM quote_number_sequence")
        if sqlite_table_exists(source, "catalog_entries") and target_table_exists(
            target, "catalog_entries"
        ):
            cursor.execute("DELETE FROM catalog_entries")
        if sqlite_table_exists(source, "system_roles") and target_table_exists(
            target, "system_roles"
        ):
            cursor.execute("DELETE FROM system_roles")


def copy_table(source, target, table):
    if not sqlite_table_exists(source, table):
        return None
    columns = sqlite_columns(source, table)
    source_rows = source.execute(
        f'SELECT {", ".join(f'"{column}"' for column in columns)} FROM "{table}"'
    ).fetchall()

    if table == "quote_number_sequence":
        with target.cursor() as cursor:
            cursor.execute("DELETE FROM quote_number_sequence")

    if source_rows:
        statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(table),
            sql.SQL(", ").join(map(sql.Identifier, columns)),
            sql.SQL(", ").join(sql.Placeholder() for _ in columns),
        )
        with target.cursor() as cursor:
            cursor.executemany(statement, source_rows)

    with target.cursor() as cursor:
        cursor.execute(
            sql.SQL("SELECT {} FROM {}").format(
                sql.SQL(", ").join(map(sql.Identifier, columns)),
                sql.Identifier(table),
            )
        )
        target_rows = cursor.fetchall()

    if len(source_rows) != len(target_rows):
        raise RuntimeError(
            f"Verificación fallida en {table}: "
            f"SQLite={len(source_rows)}, PostgreSQL={len(target_rows)}"
        )
    if rows_digest(source_rows) != rows_digest(target_rows):
        raise RuntimeError(f"El contenido copiado de {table} no coincide")
    return len(source_rows)


def reset_identities(target):
    with target.cursor() as cursor:
        for table in IDENTITY_TABLES:
            if not target_table_exists(target, table):
                continue
            statement = sql.SQL(
                """SELECT setval(
                    pg_get_serial_sequence(%s, 'id'),
                    COALESCE(MAX(id), 1),
                    MAX(id) IS NOT NULL
                ) FROM {}"""
            ).format(sql.Identifier(table))
            cursor.execute(statement, (table,))


def migrate(sqlite_path, postgres_url):
    if not postgres_url:
        raise RuntimeError(
            "Indique --postgres-url o defina la variable de entorno DATABASE_URL."
        )
    sqlite_path = sqlite_path.resolve()
    if not sqlite_path.is_file():
        raise RuntimeError(f"No existe la base SQLite: {sqlite_path}")

    source_uri = sqlite_path.as_uri() + "?mode=ro"
    original = sqlite3.connect(source_uri, uri=True)
    try:
        integrity = original.execute("PRAGMA integrity_check").fetchone()[0]
        foreign_key_errors = original.execute("PRAGMA foreign_key_check").fetchall()
        if integrity != "ok" or foreign_key_errors:
            raise RuntimeError(
                "La base SQLite no superó las comprobaciones de integridad."
            )

        source = current_sqlite_copy(original)
        try:
            with psycopg.connect(
                postgres_url, application_name="its-migration"
            ) as target:
                ensure_empty_target(target)
                apply_postgres_migrations(target)
                prepare_target_for_copy(source, target)

                counts = {}
                for table in TABLES:
                    count = copy_table(source, target, table)
                    if count is None:
                        print(f"{table}: no existe en SQLite; se omite")
                        continue
                    counts[table] = count
                    print(f"{table}: {count} registros verificados")

                reset_identities(target)
        finally:
            source.close()
        return counts
    finally:
        original.close()


def main():
    options = arguments()
    try:
        counts = migrate(options.sqlite, options.postgres_url)
    except Exception as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(
        "Migración completada: "
        f"{sum(counts.values())} registros verificados en PostgreSQL."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

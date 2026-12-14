"""Auditoría agregada de fase 0. No inicia Flask ni aplica migraciones."""

import os
import re
import sqlite3
from collections import Counter
from pathlib import Path


def mobile(value):
    digits = re.sub(r"[\s().-]", "", value or "")
    match = re.fullmatch(r"(?:(?:\+|00)?56)?(9[0-9]{8})", digits)
    return "+56" + match[1] if match else None


def audit(db):
    columns = {
        col[0] for col in db.execute("SELECT * FROM users WHERE 1=0").description
    }
    modern = {"access_role", "is_active"} <= columns
    scope = "access_role='vendedor' AND is_active=1" if modern else "role='usuario'"
    rows = db.execute(f"""
        SELECT phone, ({scope}), EXISTS (
            SELECT 1 FROM client_sellers s JOIN clients c ON c.id=s.client_id
            WHERE s.user_id=users.id AND c.active=1
        ) FROM users
    """).fetchall()
    counts = Counter(mobile(p) for p, _, _ in rows)
    print("Usuarios totales:", len(rows))
    print(
        "Grupo:",
        "vendedores activos" if modern else "perfil usuario, actividad desconocida",
    )
    group = [(p, assigned) for p, eligible, assigned in rows if eligible]
    print("En grupo:", len(group))
    print("Sin teléfono:", sum(not (p or "").strip() for p, _ in group))
    print(
        "Revisar formato:",
        sum(bool((p or "").strip()) and not mobile(p) for p, _ in group),
    )
    print(
        "Móvil chileno único:",
        sum(bool(mobile(p)) and counts[mobile(p)] == 1 for p, _ in group),
    )
    print(
        "Con número compartido:",
        sum(bool(mobile(p)) and counts[mobile(p)] > 1 for p, _ in group),
    )
    print("Con cliente activo:", sum(bool(a) for _, a in group))


if __name__ == "__main__":
    if os.getenv("DATABASE_URL"):
        import psycopg

        with psycopg.connect(os.environ["DATABASE_URL"]) as db:
            db.execute("SET TRANSACTION READ ONLY")
            audit(db)
    else:
        path = Path(
            os.getenv("DATABASE_PATH")
            or Path(__file__).resolve().parents[1] / "cotizaciones.db"
        )
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
            audit(db)

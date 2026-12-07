from .db import connection

CATALOG_TYPES = {
    "area": "Áreas",
    # Keep the persisted key for backwards compatibility with imported quotes.
    "fabrica": "Marcas",
    "tipo_cotizacion": "Tipos de cotización",
}

CATALOG_FIELD_LABELS = {
    "area": "Área",
    "fabrica": "Marca",
    "tipo_cotizacion": "Tipo de cotización",
}


def active_catalog_options():
    options = {kind: [] for kind in CATALOG_TYPES}
    with connection() as database:
        rows = database.execute(
            """SELECT kind,value FROM catalog_entries
            WHERE active=1 ORDER BY kind,value COLLATE NOCASE"""
        ).fetchall()
    for row in rows:
        options[row["kind"]].append(row["value"])
    return options


def validate_catalog_selections(data, previous=None):
    """Only accept active master values, while preserving unchanged history."""
    previous = previous or {}
    requested = {
        kind: data.get(kind, "").strip()
        for kind in CATALOG_TYPES
        if data.get(kind, "").strip()
        and data.get(kind, "").strip() != previous.get(kind, "").strip()
    }
    if not requested:
        return

    with connection() as database:
        active = {
            (row["kind"], row["value"].casefold())
            for row in database.execute(
                "SELECT kind,value FROM catalog_entries WHERE active=1"
            ).fetchall()
        }
    for kind, value in requested.items():
        if (kind, value.casefold()) not in active:
            label = CATALOG_FIELD_LABELS[kind]
            raise ValueError(
                f"{label} inválida. Seleccione una opción activa definida en Catálogos."
            )

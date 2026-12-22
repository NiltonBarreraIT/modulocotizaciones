import json
import os
import re
import secrets
import unicodedata
from datetime import date, datetime, timedelta
from zipfile import ZipFile

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from werkzeug.exceptions import HTTPException
from werkzeug.security import generate_password_hash

from . import whatsapp
from .auth import admin_required, current_user
from .catalog_service import CATALOG_FIELD_LABELS, CATALOG_TYPES
from .commercial_service import snapshot_quote
from .constants import STATUSES
from .db import INTEGRITY_ERRORS, connection, iso, now
from .numbering import bump_correlative, quote_number, shift_solution_conflicts
from .quotes import quote_fingerprint, validate_quote_data

bp = Blueprint("admin", __name__)
CATALOG_PAGE_SIZE = 10

IMPORT_FIELD_ALIASES = {
    "solicitud": ("fecha solicitud", "solicitud"),
    "vendedor": ("vendedor",),
    "fecha": ("fecha cotizacion", "fecha de cotizacion"),
    "deteccion": (
        "deteccion oportunidad",
        "deteccion de oportunidad",
        "deteccion",
    ),
    "levantamiento": (
        "realizo levantamiento en terreno convirtio oportunidad en requerimiento "
        "formal obtuvo toda la informacion para cotizar",
        "realizo levantamiento en terreno",
        "levantamiento en terreno",
        "levantamiento",
    ),
    "propuesta": ("elaboro propuesta tecnica", "propuesta tecnica", "propuesta"),
    "fabrica": ("fabrica",),
    "area": ("area",),
    "rfq": ("rfq",),
    "cliente": ("cliente final", "nombre cliente", "cliente"),
    "descripcion": (
        "descripcion del suministro",
        "descripcion del requerimiento",
        "descripcion y detalle",
        "descripcion",
        "detalle",
    ),
    "clp": ("monto clp", "clp"),
    "usd": ("monto usd", "usd"),
    "eur": ("monto eur", "eur"),
    "margen": ("margen", "de utilidad", "utilidad", "porcentaje utilidad"),
    "utilidad_usd": ("utilidad usd", "utilidad us"),
    "estado": (
        "estado comercial",
        "estado cotizacion",
        "estado de cotizacion",
        "estado",
    ),
}
IMPORT_NUMBER_ALIASES = ("n", "no", "numero", "n cotizacion", "numero cotizacion")


@bp.get("/admin")
@admin_required
def panel():
    with connection() as database:
        summary = {
            "users": database.execute("SELECT count(*) FROM users").fetchone()[0],
            "catalogs": database.execute(
                "SELECT count(*) FROM catalog_entries WHERE active=1"
            ).fetchone()[0],
            "clients": database.execute(
                "SELECT count(*) FROM clients WHERE active=1"
            ).fetchone()[0],
            "quotes": database.execute("SELECT count(*) FROM quotes").fetchone()[0],
        }
    return render_template("admin_panel.html", summary=summary)


def _client_form():
    name = " ".join(request.form.get("name", "").split())
    tax_id = " ".join(request.form.get("tax_id", "").split()).upper()
    if not name or len(name) > 200:
        abort(400, "La razón social es obligatoria y admite hasta 200 caracteres")
    if len(tax_id) > 30:
        abort(400, "El RUT admite hasta 30 caracteres")
    seller_ids = set()
    for value in request.form.getlist("seller_ids"):
        try:
            seller_ids.add(int(value))
        except ValueError:
            abort(400, "Vendedor inválido")
    return name, tax_id, seller_ids


def _validate_sellers(database, seller_ids):
    if not seller_ids:
        return
    placeholders = ",".join("?" for _ in seller_ids)
    rows = database.execute(
        f"""SELECT users.id FROM users
        LEFT JOIN quote_estimators ON quote_estimators.user_id=users.id
        WHERE users.role='usuario' AND quote_estimators.user_id IS NULL
        AND users.id IN ({placeholders})""",
        tuple(sorted(seller_ids)),
    ).fetchall()
    if {row["id"] for row in rows} != seller_ids:
        abort(400, "Solo se pueden asignar usuarios con rol vendedor")


def _replace_client_sellers(database, client_id, seller_ids):
    _validate_sellers(database, seller_ids)
    database.execute("DELETE FROM client_sellers WHERE client_id=?", (client_id,))
    database.executemany(
        "INSERT INTO client_sellers(client_id,user_id) VALUES(?,?)",
        ((client_id, seller_id) for seller_id in sorted(seller_ids)),
    )


def _seller_options(database):
    return database.execute(
        """SELECT users.id,
        COALESCE(NULLIF(trim(users.first_name || ' ' || users.last_name), ''),
            users.username) AS display_name,
        users.email FROM users
        LEFT JOIN quote_estimators ON quote_estimators.user_id=users.id
        WHERE users.role='usuario' AND quote_estimators.user_id IS NULL
        ORDER BY display_name"""
    ).fetchall()


def _estimator_options(database):
    return database.execute(
        """SELECT users.id,users.email,
        COALESCE(NULLIF(trim(users.first_name || ' ' || users.last_name), ''),
            users.username) AS display_name
        FROM users JOIN quote_estimators ON quote_estimators.user_id=users.id
        WHERE users.is_active=1 ORDER BY display_name"""
    ).fetchall()


def _client_estimators_form(database):
    raw_primary = request.form.get("primary_estimator_id", "").strip()
    try:
        primary_id = int(raw_primary) if raw_primary else None
        support_ids = {
            int(value) for value in request.form.getlist("support_estimator_ids")
        }
    except ValueError:
        abort(400, "Cotizador inválido")
    support_ids.discard(primary_id)
    selected = support_ids | ({primary_id} if primary_id else set())
    valid = {row["id"] for row in _estimator_options(database)}
    if not selected <= valid:
        abort(400, "Solo puedes elegir cotizadores activos")
    if support_ids and primary_id is None:
        abort(400, "Elige un cotizador principal")
    return primary_id, support_ids


def _replace_client_estimators(database, client_id, primary_id, support_ids):
    database.execute("DELETE FROM client_estimators WHERE client_id=?", (client_id,))
    database.executemany(
        "INSERT INTO client_estimators(client_id,user_id,is_primary) VALUES(?,?,?)",
        [
            (client_id, user_id, int(user_id == primary_id))
            for user_id in sorted(support_ids | ({primary_id} if primary_id else set()))
        ],
    )


def _contact_form():
    full_name = " ".join(request.form.get("full_name", "").split())
    position = " ".join(request.form.get("position", "").split())
    email = request.form.get("email", "").strip().lower()
    phone = " ".join(request.form.get("phone", "").split())
    if not full_name or len(full_name) > 150:
        abort(400, "El nombre es obligatorio y admite hasta 150 caracteres")
    if len(position) > 150 or len(email) > 254 or len(phone) > 50:
        abort(400, "Los datos del contacto superan el largo permitido")
    if email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        abort(400, "Correo inválido")
    return full_name, position, email, phone


# Count only sellers who can currently work with the client.
_ACTIVE_CLIENT_SELLERS = """(
    SELECT count(*) FROM client_sellers AS assignment
    JOIN users ON users.id=assignment.user_id
    JOIN effective_user_roles AS access ON access.user_id=users.id
    WHERE assignment.client_id=clients.id AND users.is_active=1
    AND access.profile='usuario'
)"""


@bp.route("/clients", methods=["GET", "POST"])
@bp.get("/clients/new", endpoint="new_client")
@admin_required
def clients():
    actor = current_user()
    if request.method == "POST":
        name, tax_id, seller_ids = _client_form()
        try:
            with connection() as database:
                _validate_sellers(database, seller_ids)
                primary_id, support_ids = _client_estimators_form(database)
                timestamp = iso()
                cursor = database.execute(
                    """INSERT INTO clients(name,tax_id,active,created_at,updated_at)
                    VALUES(?,?,1,?,?)""",
                    (name, tax_id, timestamp, timestamp),
                )
                client_id = cursor.lastrowid
                _replace_client_sellers(database, client_id, seller_ids)
                _replace_client_estimators(database, client_id, primary_id, support_ids)
                database.execute(
                    """INSERT INTO audit(quote_id,user_id,action,at,before,after)
                    VALUES(NULL,?,?,?,?,?)""",
                    (
                        actor["id"],
                        "crear_cliente",
                        timestamp,
                        None,
                        json.dumps(
                            {
                                "id": client_id,
                                "name": name,
                                "tax_id": tax_id,
                                "seller_ids": sorted(seller_ids),
                                "primary_estimator_id": primary_id,
                                "support_estimator_ids": sorted(support_ids),
                            },
                            ensure_ascii=False,
                        ),
                    ),
                )
            flash("Cliente creado y cartera asignada")
            return redirect(url_for("admin.clients"))
        except INTEGRITY_ERRORS:
            flash("Ya existe un cliente con esa razón social o RUT", "error")
            with connection() as database:
                sellers = _seller_options(database)
                estimators = _estimator_options(database)
            return render_template(
                "client_new.html",
                sellers=sellers,
                estimators=estimators,
                primary_estimator_id=request.form.get("primary_estimator_id", ""),
                support_estimator_ids=request.form.getlist("support_estimator_ids"),
                name=name,
                tax_id=tax_id,
                seller_ids=seller_ids,
            )

    if request.endpoint == "admin.new_client":
        with connection() as database:
            sellers = _seller_options(database)
            estimators = _estimator_options(database)
        return render_template(
            "client_new.html",
            sellers=sellers,
            estimators=estimators,
            seller_ids=(),
            support_estimator_ids=(),
        )

    search = request.args.get("q", "").strip()[:200]
    status = request.args.get("status", "")
    seller_id = request.args.get("seller_id", type=int)
    coverage = request.args.get("coverage", "")
    coverage_conditions = {"none": "=0", "single": "=1", "shared": ">1"}
    filters = []
    params = []
    if search:
        term = search.lower().replace("!", "!!").replace("%", "!%").replace("_", "!_")
        pattern = f"%{term}%"
        rut = pattern.replace(".", "").replace("-", "").replace(" ", "")
        filters.append(
            "(lower(clients.name) LIKE ? ESCAPE '!' OR "
            "lower(replace(replace(replace(clients.tax_id,'.',''),'-',''),' ','')) "
            "LIKE ? ESCAPE '!')"
        )
        params.extend((pattern, rut if rut != "%%" else pattern))
    if status in ("active", "inactive"):
        filters.append("clients.active=?")
        params.append(int(status == "active"))
    if seller_id is not None:
        filters.append(
            "EXISTS (SELECT 1 FROM client_sellers AS portfolio "
            "WHERE portfolio.client_id=clients.id AND portfolio.user_id=?)"
        )
        params.append(seller_id)
    if coverage in coverage_conditions:
        filters.append(f"{_ACTIVE_CLIENT_SELLERS}{coverage_conditions[coverage]}")
    where = "WHERE " + " AND ".join(filters) if filters else ""
    page_size = 25
    with connection() as database:
        metrics = database.execute(
            f"""SELECT count(*) AS active,
                count(CASE WHEN seller_count=0 THEN 1 END) AS unassigned,
                count(CASE WHEN seller_count=1 THEN 1 END) AS single,
                count(CASE WHEN seller_count>1 THEN 1 END) AS shared
            FROM (
                SELECT {_ACTIVE_CLIENT_SELLERS} AS seller_count
                FROM clients WHERE active=1
            ) AS active_clients"""
        ).fetchone()
        total = database.execute(
            f"SELECT count(*) FROM clients {where}", params
        ).fetchone()[0]
        total_pages = max(1, (total + page_size - 1) // page_size)
        page = min(max(1, request.args.get("page", 1, type=int)), total_pages)
        offset = (page - 1) * page_size
        rows = database.execute(
            f"""SELECT clients.id,clients.name,clients.tax_id,clients.active,
            {_ACTIVE_CLIENT_SELLERS} AS seller_count,
            (SELECT count(*) FROM client_contacts
             WHERE client_contacts.client_id=clients.id) AS contact_count
            FROM clients
            {where}
            ORDER BY clients.active DESC,clients.name,clients.id
            LIMIT ? OFFSET ?""",
            [*params, page_size, offset],
        ).fetchall()
        sellers = _seller_options(database)
    return render_template(
        "clients.html",
        clients=rows,
        metrics=metrics,
        coverage=coverage,
        sellers=sellers,
        search=search,
        status=status,
        seller_id=seller_id,
        filtered=bool(filters),
        total=total,
        page=page,
        total_pages=total_pages,
        first_result=offset + 1 if total else 0,
        last_result=offset + len(rows),
        list_filters={
            key: value
            for key, value in {
                "q": search,
                "status": status,
                "seller_id": seller_id,
                "coverage": coverage,
            }.items()
            if value
        },
    )


@bp.route("/clients/<int:client_id>/edit", methods=["GET", "POST"])
@admin_required
def edit_client(client_id):
    actor = current_user()
    list_url = url_for(
        "admin.clients",
        **{
            key: request.args[key]
            for key in ("q", "status", "seller_id", "coverage", "page")
            if key in request.args
        },
    )
    if request.method == "POST":
        name, tax_id, seller_ids = _client_form()
        active = 1 if request.form.get("active") == "1" else 0
        try:
            with connection() as database:
                existing = database.execute(
                    "SELECT * FROM clients WHERE id=?", (client_id,)
                ).fetchone()
                if not existing:
                    abort(404)
                _validate_sellers(database, seller_ids)
                primary_id, support_ids = _client_estimators_form(database)
                timestamp = iso()
                database.execute(
                    """UPDATE clients SET name=?,tax_id=?,active=?,updated_at=?
                    WHERE id=?""",
                    (name, tax_id, active, timestamp, client_id),
                )
                _replace_client_sellers(database, client_id, seller_ids)
                _replace_client_estimators(database, client_id, primary_id, support_ids)
                database.execute(
                    """INSERT INTO audit(quote_id,user_id,action,at,before,after)
                    VALUES(NULL,?,?,?,?,?)""",
                    (
                        actor["id"],
                        "editar_cliente",
                        timestamp,
                        json.dumps(dict(existing), ensure_ascii=False),
                        json.dumps(
                            {
                                "id": client_id,
                                "name": name,
                                "tax_id": tax_id,
                                "active": active,
                                "seller_ids": sorted(seller_ids),
                                "primary_estimator_id": primary_id,
                                "support_estimator_ids": sorted(support_ids),
                            },
                            ensure_ascii=False,
                        ),
                    ),
                )
            flash("Cliente y vendedores asociados actualizados")
            return redirect(list_url)
        except INTEGRITY_ERRORS:
            flash("Ya existe un cliente con esa razón social o RUT", "error")

    with connection() as database:
        client = database.execute(
            "SELECT * FROM clients WHERE id=?", (client_id,)
        ).fetchone()
        if not client:
            abort(404)
        assigned = {
            row["user_id"]
            for row in database.execute(
                "SELECT user_id FROM client_sellers WHERE client_id=?", (client_id,)
            )
        }
        sellers = _seller_options(database)
        estimators = _estimator_options(database)
        assigned_estimators = {
            row["user_id"]: row["is_primary"]
            for row in database.execute(
                "SELECT user_id,is_primary FROM client_estimators WHERE client_id=?",
                (client_id,),
            )
        }
        contacts = database.execute(
            "SELECT * FROM client_contacts WHERE client_id=? "
            "ORDER BY active DESC,is_primary DESC,full_name,id",
            (client_id,),
        ).fetchall()
    return render_template(
        "client_edit.html",
        client=client,
        sellers=sellers,
        estimators=estimators,
        assigned_estimators=assigned_estimators,
        assigned=assigned,
        contacts=contacts,
        list_url=list_url,
    )


@bp.post("/clients/<int:client_id>/contacts")
@admin_required
def create_client_contact(client_id):
    full_name, position, email, phone = _contact_form()
    timestamp = iso()
    try:
        with connection() as database:
            if not database.execute(
                "SELECT 1 FROM clients WHERE id=?", (client_id,)
            ).fetchone():
                abort(404)
            database.execute(
                """INSERT INTO client_contacts(
                client_id,full_name,position,email,phone,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?)""",
                (client_id, full_name, position, email, phone, timestamp, timestamp),
            )
        flash("Contacto agregado al cliente")
    except INTEGRITY_ERRORS:
        flash("Ya existe un contacto con ese correo para el cliente", "error")
    return redirect(url_for("admin.edit_client", client_id=client_id))


@bp.post("/clients/<int:client_id>/contacts/<int:contact_id>/status")
@admin_required
def update_client_contact_status(client_id, contact_id):
    active = 1 if request.form.get("active") == "1" else 0
    with connection() as database:
        updated = database.execute(
            "UPDATE client_contacts SET active=?,updated_at=? "
            "WHERE id=? AND client_id=?",
            (active, iso(), contact_id, client_id),
        )
        if updated.rowcount != 1:
            abort(404)
    flash("Contacto actualizado")
    return redirect(url_for("admin.edit_client", client_id=client_id))


def _catalog_value():
    value = " ".join(request.form.get("value", "").split())
    if not value or len(value) > 120:
        abort(400, "El nombre es obligatorio y admite hasta 120 caracteres")
    return value


def _audit_catalog(database, user_id, action, before, after):
    database.execute(
        """INSERT INTO audit(quote_id,user_id,action,at,before,after)
        VALUES(NULL,?,?,?,?,?)""",
        (
            user_id,
            action,
            iso(),
            json.dumps(before, ensure_ascii=False) if before else None,
            json.dumps(after, ensure_ascii=False),
        ),
    )


def normalize_header(value):
    text = (
        unicodedata.normalize("NFKD", str(value or ""))
        .encode("ascii", "ignore")
        .decode()
        .casefold()
    )
    return " ".join(
        "".join(character if character.isalnum() else " " for character in text).split()
    )


def normalize_import_status(value):
    """Convert legacy spreadsheet labels to the platform's canonical statuses."""
    normalized_value = normalize_header(value)
    if not normalized_value:
        return ""

    aliases = {normalize_header(status): status for status in STATUSES}
    aliases.update(
        {
            "elaborando cotizacion": "Activa",
            "abierto": "Activa",
            "abierta": "Activa",
            "enviado": "Activa",
            "enviada": "Activa",
            "adjudicado": "Ganada",
            "adjudicada": "Ganada",
            "ganado": "Ganada",
            "perdido": "Perdida",
            "postergado": "Anulada",
            "postergada": "Anulada",
            "anulado": "Anulada",
            "anulada": "Anulada",
        }
    )
    return aliases.get(normalized_value)


def _legacy_correlative(value):
    if isinstance(value, bool):
        return None
    text = str(value or "").strip()
    platform_number = re.fullmatch(r"ITS-(?:COT|SOL|LEG)-(\d+)", text, re.I)
    if platform_number:
        return int(platform_number.group(1))
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if number <= 0 or text not in (str(number), f"{number}.0"):
        return None
    return number


def _header_index(normalized_headers, aliases):
    for alias in aliases:
        try:
            return normalized_headers.index(alias)
        except ValueError:
            continue
    return None


def _import_mapping(normalized_headers):
    mapping = {
        key: _header_index(normalized_headers, aliases)
        for key, aliases in IMPORT_FIELD_ALIASES.items()
    }
    number_index = _header_index(normalized_headers, IMPORT_NUMBER_ALIASES)
    missing = [
        label
        for key, label in (
            ("cliente", "Cliente"),
            ("descripcion", "Descripción"),
            ("estado", "Estado"),
        )
        if mapping[key] is None
    ]
    if number_index is None:
        missing.insert(0, "Número")
    if missing:
        abort(400, "Faltan encabezados obligatorios: " + ", ".join(missing))
    return mapping, number_index


def _has_business_data(row, mapping, number_index):
    relevant_columns = {
        number_index,
        *(index for index in mapping.values() if index is not None),
    }
    return any(
        index < len(row) and row[index] is not None and str(row[index]).strip()
        for index in relevant_columns
    )


def _import_value(value, key):
    if value is None:
        return ""
    if key in ("solicitud", "fecha"):
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        text = str(value).strip()
        for parser in (
            lambda candidate: date.fromisoformat(candidate),
            lambda candidate: datetime.strptime(candidate, "%d-%m-%Y").date(),
            lambda candidate: datetime.strptime(candidate, "%d/%m/%Y").date(),
        ):
            try:
                return parser(text).isoformat()
            except ValueError:
                continue
        return text
    return str(value).strip()


def _existing_fingerprints(database):
    fingerprints = set()
    for row in database.execute("SELECT data,fingerprint FROM quotes"):
        fingerprints.add(
            row["fingerprint"] or quote_fingerprint(json.loads(row["data"]))
        )
    return fingerprints


def _parse_upload(upload):
    from openpyxl import load_workbook

    if os.path.splitext(upload.filename or "")[1].lower() != ".xlsx":
        abort(400, "Solo se aceptan archivos .xlsx")

    workbook = None
    try:
        try:
            upload.stream.seek(0)
            with ZipFile(upload.stream) as archive:
                uncompressed_size = sum(item.file_size for item in archive.infolist())
                if uncompressed_size > current_app.config["MAX_XLSX_UNCOMPRESSED"]:
                    abort(
                        413,
                        "El contenido descomprimido del Excel "
                        "excede el límite permitido",
                    )
            upload.stream.seek(0)
            workbook = load_workbook(upload.stream, read_only=True, data_only=True)
        except HTTPException:
            raise
        except Exception:
            abort(400, "El archivo Excel está dañado o no es un .xlsx válido")

        sheet = workbook.active
        if "COTIZACIONES" in workbook.sheetnames:
            sheet = workbook["COTIZACIONES"]
        max_columns = min(sheet.max_column or 19, 100)
        header = next(
            sheet.iter_rows(
                min_row=1, max_row=1, max_col=max_columns, values_only=True
            ),
            None,
        )
        normalized = [normalize_header(value) for value in (header or ())]
        mapping, number_index = _import_mapping(normalized)
        row_max_column = (
            max(
                number_index,
                *(index for index in mapping.values() if index is not None),
            )
            + 1
        )
        rows = []
        for row_number, row in enumerate(
            sheet.iter_rows(min_row=2, max_col=row_max_column, values_only=True),
            start=2,
        ):
            if row_number - 1 > current_app.config["IMPORT_MAX_ROWS"]:
                abort(
                    413,
                    f"El archivo supera el máximo de "
                    f"{current_app.config['IMPORT_MAX_ROWS']} filas",
                )
            if not _has_business_data(row, mapping, number_index):
                continue
            legacy_number = _legacy_correlative(row[number_index])
            data = {
                key: _import_value(row[index], key) if index is not None else ""
                for key, index in mapping.items()
            }
            raw_status = data["estado"]
            normalized_status = normalize_import_status(raw_status)
            validation_error = None
            if legacy_number is None:
                validation_error = "N° de cotización inválido"
            elif normalized_status is None:
                validation_error = f"Estado de cotización no reconocido: {raw_status!r}"
            else:
                data["estado"] = normalized_status
                try:
                    validate_quote_data(data)
                except HTTPException as error:
                    if error.code != 400:
                        raise
                    validation_error = error.description
            rows.append(
                {
                    "data": data,
                    "legacy_number": legacy_number,
                    "row_number": row_number,
                    "error": validation_error,
                }
            )
        if not rows:
            abort(400, "El archivo no contiene cotizaciones para importar")
        return rows
    finally:
        if workbook:
            workbook.close()


def _load_batch(batch_id, user_id):
    with connection() as database:
        batch = database.execute(
            "SELECT * FROM import_batches WHERE id=? AND user_id=?",
            (batch_id, user_id),
        ).fetchone()
    if not batch:
        abort(404)
    return batch


def _profile_form():
    first_name = request.form.get("first_name", "").strip()
    last_name = request.form.get("last_name", "").strip()
    email = request.form.get("email", "").strip().casefold()
    phone = request.form.get("phone", "").strip()
    if not first_name or len(first_name) > 100:
        abort(400, "Nombre obligatorio de hasta 100 caracteres")
    if not last_name or len(last_name) > 100:
        abort(400, "Apellido obligatorio de hasta 100 caracteres")
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254:
        abort(400, "Correo electrónico inválido")
    if not re.fullmatch(r"[+0-9() .-]{6,30}", phone):
        abort(400, "Número de teléfono inválido")
    phone = whatsapp.mobile(phone) or phone
    return first_name, last_name, email, phone


def _get_system_role(database, code):
    code = {"usuario": "vendedor", "admin": "superadmin"}.get(code, code)
    role = database.execute(
        "SELECT code,name,profile FROM system_roles WHERE code=?", (code,)
    ).fetchone()
    if not role:
        abort(400, "Rol inválido")
    return role


def _role_options(database):
    return database.execute(
        "SELECT code,name,description,profile FROM system_roles ORDER BY name,code"
    ).fetchall()


ROLE_PROFILES = {
    "usuario": "Vendedor",
    "cotizador": "Cotizador",
    "admin": "Gerente comercial",
}


@bp.route("/catalogs/roles", methods=["GET", "POST"])
@admin_required
def system_roles():
    actor = current_user()
    with connection() as database:
        if request.method == "POST":
            code = request.form.get("code", "").strip()
            name = " ".join(request.form.get("name", "").split())
            description = request.form.get("description", "").strip()
            if not name or len(name) > 100 or len(description) > 500:
                abort(400, "El nombre o la descripción del rol no son válidos")
            database.execute("BEGIN IMMEDIATE")
            if code:
                previous = dict(_get_system_role(database, code))
                code = previous["code"]
                database.execute(
                    "UPDATE system_roles SET name=?,description=? WHERE code=?",
                    (name, description, code),
                )
            else:
                profile = request.form.get("profile", "")
                if profile not in ROLE_PROFILES:
                    abort(400, "Perfil de permisos inválido")
                previous = None
                code = f"rol_{secrets.token_hex(8)}"
                database.execute(
                    "INSERT INTO system_roles(code,name,description,profile) "
                    "VALUES(?,?,?,?)",
                    (code, name, description, profile),
                )
            _audit_catalog(
                database,
                actor["id"],
                "guardar_rol",
                previous,
                {"code": code, "name": name, "description": description},
            )
            flash("Rol guardado")
            return redirect(url_for("admin.system_roles"))
        roles = _role_options(database)
    return render_template("roles.html", roles=roles, profiles=ROLE_PROFILES)


def _set_user_role(database, user_id, role, actor_id):
    role = _get_system_role(database, role)
    if user_id == actor_id and role["code"] != "superadmin":
        abort(400, "El administrador conectado no puede quitarse su propio rol")
    target = database.execute("SELECT id FROM users WHERE id=?", (user_id,)).fetchone()
    if not target:
        abort(404)
    if role["profile"] != "cotizador":
        active_assignments = database.execute(
            """SELECT count(*) FROM quotes WHERE estimator_id=?
            AND request_status='en_cotizacion'""",
            (user_id,),
        ).fetchone()[0]
        if active_assignments:
            abort(400, "Reasigne las solicitudes activas antes de cambiar este rol")
    database.execute("DELETE FROM quote_estimators WHERE user_id=?", (user_id,))
    database.execute(
        "UPDATE users SET role=?,access_role=? WHERE id=?",
        ("admin" if role["profile"] == "admin" else "usuario", role["code"], user_id),
    )
    linked = whatsapp.get_link(database, user_id)
    if linked and role["code"] != ("superadmin" if linked["pilot"] else "vendedor"):
        whatsapp.revoke(database, user_id, actor_id)
    if role["profile"] == "cotizador":
        database.execute("INSERT INTO quote_estimators(user_id) VALUES(?)", (user_id,))


@bp.route("/users", methods=["GET", "POST"])
@bp.get("/users/new", endpoint="new_user")
@admin_required
def users():
    if request.endpoint == "admin.new_user":
        with connection() as database:
            return render_template("user_new.html", roles=_role_options(database))
    if request.method == "POST":
        first_name, last_name, email, phone = _profile_form()
        password = request.form.get("password", "")
        role_code = request.form.get("role", "vendedor")
        if len(password) < 12:
            abort(400, "Usuario obligatorio y contraseña de 12 caracteres mínimo")
        try:
            with connection() as database:
                role = _get_system_role(database, role_code)
                cursor = database.execute(
                    """INSERT INTO users(
                    username,password_hash,role,first_name,last_name,email,phone,
                    must_change_password,access_role
                    ) VALUES(?,?,?,?,?,?,?,?,?)""",
                    (
                        email,
                        generate_password_hash(password),
                        "admin" if role["profile"] == "admin" else "usuario",
                        first_name,
                        last_name,
                        email,
                        phone,
                        1,
                        role["code"],
                    ),
                )
                if role["profile"] == "cotizador":
                    database.execute(
                        "INSERT INTO quote_estimators(user_id) VALUES(?)",
                        (cursor.lastrowid,),
                    )
            flash("Usuario creado")
        except INTEGRITY_ERRORS:
            flash("Ya existe un usuario con ese correo", "error")
            with connection() as database:
                return render_template(
                    "user_new.html",
                    first_name=first_name,
                    last_name=last_name,
                    email=email,
                    phone=phone,
                    role=role_code,
                    roles=_role_options(database),
                )
    with connection() as database:
        rows = database.execute(
            """SELECT users.id,users.username,users.first_name,users.last_name,
            users.email,users.phone,users.must_change_password,users.is_active,
            access.name AS role_name
            FROM users JOIN effective_user_roles AS access ON access.user_id=users.id
            ORDER BY users.id"""
        ).fetchall()
    return render_template("users.html", users=rows)


@bp.route("/users/<int:user_id>/edit")
@admin_required
def edit_user(user_id):
    with connection() as database:
        user = database.execute(
            """SELECT users.id,users.username,users.first_name,users.last_name,
            users.email,users.phone,users.must_change_password,
            access.code AS role
            FROM users JOIN effective_user_roles AS access ON access.user_id=users.id
            WHERE users.id=?""",
            (user_id,),
        ).fetchone()
        roles = _role_options(database)
        link = whatsapp.get_link(database, user_id)
    if not user:
        abort(404)
    return render_template("user_edit.html", edited_user=user, roles=roles, link=link)


@bp.post("/users/<int:user_id>/access/<any(disable,enable):action>")
@admin_required
def update_user_access(user_id, action):
    actor = current_user()
    if user_id == actor["id"]:
        abort(403, "No puedes cambiar el acceso de tu propia cuenta")
    active = int(action == "enable")
    with connection() as database:
        user = database.execute(
            "SELECT username FROM users WHERE id=?", (user_id,)
        ).fetchone()
        if not user:
            abort(404)
        updated = database.execute(
            """UPDATE users SET is_active=?, auth_version=auth_version+1
            WHERE id=? AND is_active<>?""",
            (active, user_id, active),
        )
        if updated.rowcount:
            if not active:
                whatsapp.revoke(database, user_id, actor["id"])
            database.execute(
                """UPDATE password_reset_tokens SET used_at=?
                WHERE user_id=? AND used_at IS NULL""",
                (iso(), user_id),
            )
            _audit_catalog(
                database,
                actor["id"],
                "reactivar_usuario" if active else "desactivar_usuario",
                {"id": user_id, "username": user["username"], "is_active": 1 - active},
                {"id": user_id, "username": user["username"], "is_active": active},
            )
    flash("Usuario reactivado" if active else "Usuario desactivado")
    return redirect(url_for("admin.users"))


@bp.post("/users/<int:user_id>/delete")
@admin_required
def delete_user(user_id):
    actor = current_user()
    if user_id == actor["id"]:
        abort(403, "No puedes eliminar tu propia cuenta")
    try:
        with connection() as database:
            database.execute("BEGIN IMMEDIATE")
            user = database.execute(
                """SELECT u.username,
                    EXISTS (SELECT 1 FROM quotes
                            WHERE u.id IN (owner_id, estimator_id,
                                           target_estimator_id, approved_by)
                           ) AS quotes,
                    EXISTS (SELECT 1 FROM quote_commercial
                            WHERE u.id IN (shared_user_id, technical_support_user_id)
                           ) AS commercial,
                    EXISTS (SELECT 1 FROM quote_versions
                            WHERE user_id=u.id) AS versions,
                    EXISTS (SELECT 1 FROM quote_comments
                            WHERE user_id=u.id) AS comments,
                    EXISTS (SELECT 1 FROM quote_attachments
                            WHERE user_id=u.id) AS files,
                    EXISTS (SELECT 1 FROM quote_deliveries
                            WHERE delivered_by=u.id) AS deliveries,
                    EXISTS (SELECT 1 FROM audit WHERE user_id=u.id) AS activity,
                    EXISTS (SELECT 1 FROM import_batches WHERE user_id=u.id) AS imports
                FROM users AS u WHERE u.id=?""",
                (user_id,),
            ).fetchone()
            if not user:
                abort(404)
            link_labels = {
                "quotes": "cotizaciones asociadas",
                "commercial": "participación en detalles comerciales",
                "versions": "versiones de cotizaciones",
                "comments": "comentarios",
                "files": "archivos adjuntos",
                "deliveries": "entregas de ofertas",
                "activity": "actividad registrada en el historial",
                "imports": "importaciones",
            }
            links = [label for key, label in link_labels.items() if user[key]]
            if links:
                flash(
                    "No se puede eliminar esta cuenta porque tiene "
                    f"{', '.join(links)}.",
                    "error",
                )
                return redirect(url_for("admin.users"))
            database.execute("DELETE FROM users WHERE id=?", (user_id,))
            _audit_catalog(
                database,
                actor["id"],
                "eliminar_usuario",
                {"id": user_id, "username": user["username"]},
                None,
            )
    except INTEGRITY_ERRORS:
        flash("El usuario tiene vínculos y no se puede eliminar", "error")
    else:
        flash("Usuario eliminado")
    return redirect(url_for("admin.users"))


@bp.route("/users/<int:user_id>/role", methods=["POST"])
@admin_required
def update_user_role(user_id):
    role = request.form.get("role", "")
    user = current_user()
    with connection() as database:
        _set_user_role(database, user_id, role, user["id"])
    flash("Rol actualizado")
    return redirect(url_for("admin.users"))


@bp.route("/users/<int:user_id>/profile", methods=["POST"])
@admin_required
def update_user_profile(user_id):
    first_name, last_name, email, phone = _profile_form()
    role = request.form.get("role", "")
    actor = current_user()
    try:
        with connection() as database:
            _set_user_role(database, user_id, role, actor["id"])
            database.execute(
                """UPDATE users SET username=?,first_name=?,last_name=?,email=?,phone=?
                WHERE id=?""",
                (email, first_name, last_name, email, phone, user_id),
            )
            link = whatsapp.get_link(database, user_id)
            if link and link["mobile"] != whatsapp.mobile(phone):
                whatsapp.revoke(database, user_id, actor["id"])
        flash("Perfil actualizado")
    except INTEGRITY_ERRORS:
        flash("Ya existe un usuario con ese correo", "error")
    return redirect(url_for("admin.users"))


@bp.route("/users/<int:user_id>/password", methods=["POST"])
@admin_required
def update_user_password(user_id):
    password = request.form.get("password", "")
    confirmation = request.form.get("password_confirmation", "")
    if len(password) < 12:
        abort(400, "La contraseña temporal debe tener al menos 12 caracteres")
    if password != confirmation:
        abort(400, "Las contraseñas no coinciden")
    with connection() as database:
        target = database.execute(
            "SELECT id FROM users WHERE id=?", (user_id,)
        ).fetchone()
        if not target:
            abort(404)
        database.execute(
            """UPDATE users SET password_hash=?,must_change_password=1
            WHERE id=?""",
            (generate_password_hash(password), user_id),
        )
    flash("Contraseña temporal actualizada. El usuario deberá cambiarla al ingresar.")
    return redirect(url_for("admin.edit_user", user_id=user_id))


@bp.route("/catalogs", methods=["GET", "POST"])
@admin_required
def catalogs():
    user = current_user()
    if request.method == "POST":
        kind = request.form.get("kind", "")
        if kind not in CATALOG_TYPES:
            abort(400, "Tipo de catálogo inválido")
        value = _catalog_value()
        try:
            with connection() as database:
                cursor = database.execute(
                    """INSERT INTO catalog_entries(
                    kind,value,active,created_at,updated_at
                    ) VALUES(?,?,1,?,?)""",
                    (kind, value, iso(), iso()),
                )
                _audit_catalog(
                    database,
                    user["id"],
                    "crear_catalogo",
                    None,
                    {"id": cursor.lastrowid, "tipo": kind, "valor": value},
                )
            flash(f"{CATALOG_FIELD_LABELS[kind]} agregado al catálogo")
        except INTEGRITY_ERRORS:
            flash("Esa opción ya existe en el catálogo", "error")
        return redirect(url_for("admin.catalogs", expanded=kind))

    grouped = {kind: [] for kind in CATALOG_TYPES}
    pagination = {}
    with connection() as database:
        for kind in CATALOG_TYPES:
            total = database.execute(
                "SELECT count(*) FROM catalog_entries WHERE kind=?", (kind,)
            ).fetchone()[0]
            total_pages = max(1, (total + CATALOG_PAGE_SIZE - 1) // CATALOG_PAGE_SIZE)
            requested_page = request.args.get(f"{kind}_page", 1, type=int) or 1
            page = min(max(1, requested_page), total_pages)
            grouped[kind] = database.execute(
                """SELECT id,kind,value,active FROM catalog_entries
                WHERE kind=? ORDER BY active DESC,value COLLATE NOCASE
                LIMIT ? OFFSET ?""",
                (kind, CATALOG_PAGE_SIZE, (page - 1) * CATALOG_PAGE_SIZE),
            ).fetchall()
            pagination[kind] = {
                "page": page,
                "total_pages": total_pages,
                "total": total,
            }

    current_pages = {
        f"{kind}_page": details["page"] for kind, details in pagination.items()
    }
    for kind, details in pagination.items():
        if details["page"] > 1:
            previous_pages = current_pages | {f"{kind}_page": details["page"] - 1}
            details["previous_url"] = url_for(
                "admin.catalogs", expanded=kind, **previous_pages
            )
        else:
            details["previous_url"] = None
        if details["page"] < details["total_pages"]:
            next_pages = current_pages | {f"{kind}_page": details["page"] + 1}
            details["next_url"] = url_for("admin.catalogs", expanded=kind, **next_pages)
        else:
            details["next_url"] = None
    return render_template(
        "catalogs.html",
        catalog_types=CATALOG_TYPES,
        catalogs=grouped,
        pagination=pagination,
    )


@bp.post("/catalogs/<int:entry_id>")
@admin_required
def update_catalog(entry_id):
    value = _catalog_value()
    active = 1 if request.form.get("active") == "1" else 0
    user = current_user()
    try:
        with connection() as database:
            current = database.execute(
                "SELECT id,kind,value,active FROM catalog_entries WHERE id=?",
                (entry_id,),
            ).fetchone()
            if not current:
                abort(404)
            database.execute(
                """UPDATE catalog_entries SET value=?,active=?,updated_at=?
                WHERE id=?""",
                (value, active, iso(), entry_id),
            )
            _audit_catalog(
                database,
                user["id"],
                "editar_catalogo",
                {"valor": current["value"], "activo": current["active"]},
                {
                    "id": entry_id,
                    "tipo": current["kind"],
                    "valor": value,
                    "activo": active,
                },
            )
        flash("Catálogo actualizado")
    except INTEGRITY_ERRORS:
        flash("Esa opción ya existe en el catálogo", "error")
    return redirect(url_for("admin.catalogs", expanded=current["kind"]))


@bp.post("/catalogs/<int:entry_id>/delete")
@admin_required
def delete_catalog(entry_id):
    user = current_user()
    with connection() as database:
        current = database.execute(
            "SELECT id,kind,value,active FROM catalog_entries WHERE id=?",
            (entry_id,),
        ).fetchone()
        if not current:
            abort(404)
        database.execute("DELETE FROM catalog_entries WHERE id=?", (entry_id,))
        _audit_catalog(
            database,
            user["id"],
            "eliminar_catalogo",
            {
                "id": current["id"],
                "tipo": current["kind"],
                "valor": current["value"],
                "activo": current["active"],
            },
            {},
        )
    flash("Opción eliminada del catálogo")
    return redirect(url_for("admin.catalogs", expanded=current["kind"]))


@bp.route("/import", methods=["GET", "POST"])
@admin_required
def import_excel():
    if request.method == "POST":
        upload = request.files.get("file")
        if not upload:
            return render_template(
                "import.html", import_error="Debe seleccionar un archivo"
            ), 400
        try:
            parsed_rows = _parse_upload(upload)
        except HTTPException as error:
            if error.code not in (400, 413):
                raise
            return render_template(
                "import.html", import_error=error.description
            ), error.code
        user = current_user()
        batch_id = secrets.token_urlsafe(24)
        cutoff = iso(now() - timedelta(hours=current_app.config["IMPORT_BATCH_HOURS"]))
        with connection() as database:
            database.execute("DELETE FROM import_batches WHERE created_at<?", (cutoff,))
            existing = _existing_fingerprints(database)
            existing_quotes = {
                row["fingerprint"] or quote_fingerprint(json.loads(row["data"])): row
                for row in database.execute(
                    "SELECT id,number,correlative,data,fingerprint FROM quotes"
                )
            }
            seen = set()
            seen_numbers = set()
            staged_rows = []
            for parsed in parsed_rows:
                data = parsed["data"]
                legacy_number = parsed["legacy_number"]
                error = parsed["error"]
                number_conflict = False
                preliminary_fingerprint = (
                    quote_fingerprint(data) if legacy_number is not None else ""
                )
                repeated_content = preliminary_fingerprint in seen
                if legacy_number in seen_numbers and not repeated_content:
                    duplicate_error = f"N° {legacy_number} repetido dentro del archivo"
                    error = f"{error}; {duplicate_error}" if error else duplicate_error
                    number_conflict = True
                invalid = bool(error)
                fingerprint = preliminary_fingerprint
                existing_quote = existing_quotes.get(fingerprint)
                duplicate_in_file = repeated_content
                expected_number = (
                    quote_number("LEG", legacy_number) if legacy_number else ""
                )
                staged_rows.append(
                    {
                        "data": data,
                        "legacy_number": legacy_number,
                        "fingerprint": fingerprint,
                        "duplicate": not invalid
                        and (fingerprint in existing or duplicate_in_file),
                        "duplicate_in_file": duplicate_in_file,
                        "number_conflict": number_conflict,
                        "reconcile": bool(
                            existing_quote
                            and not duplicate_in_file
                            and not number_conflict
                            and existing_quote["number"] != expected_number
                        ),
                        "invalid": invalid,
                        "error": error,
                        "row_number": parsed["row_number"],
                    }
                )
                if fingerprint:
                    seen.add(fingerprint)
                if legacy_number is not None:
                    seen_numbers.add(legacy_number)
            database.execute(
                """INSERT INTO import_batches(
                id,user_id,created_at,source_name,rows
                ) VALUES(?,?,?,?,?)""",
                (
                    batch_id,
                    user["id"],
                    iso(),
                    (upload.filename or "cotizaciones.xlsx")[:255],
                    json.dumps(staged_rows, ensure_ascii=False),
                ),
            )
        return redirect(url_for("admin.import_preview", batch_id=batch_id))
    return render_template("import.html")


@bp.route("/import/preview/<batch_id>")
@admin_required
def import_preview(batch_id):
    user = current_user()
    batch = _load_batch(batch_id, user["id"])
    rows = json.loads(batch["rows"])
    duplicates = sum(row["duplicate"] for row in rows)
    reconciliations = sum(row.get("reconcile", False) for row in rows)
    invalid = sum(row.get("invalid", False) for row in rows)
    return render_template(
        "import_preview.html",
        batch=batch,
        batch_rows=rows[: current_app.config["IMPORT_PREVIEW_ROWS"]],
        total=len(rows),
        duplicates=duplicates,
        reconciliations=reconciliations,
        invalid=invalid,
        importable=len(rows) - duplicates - invalid,
    )


@bp.route("/import/confirm/<batch_id>", methods=["POST"])
@admin_required
def import_confirm(batch_id):
    user = current_user()
    timestamp = iso()
    imported = 0
    skipped = 0
    invalid = 0
    reconciled = 0
    conflicts = 0
    shifted = 0
    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        batch = database.execute(
            "SELECT * FROM import_batches WHERE id=? AND user_id=?",
            (batch_id, user["id"]),
        ).fetchone()
        if not batch:
            abort(404)
        staged_rows = json.loads(batch["rows"])
        reserved_numbers = {
            staged["legacy_number"]
            for staged in staged_rows
            if staged.get("legacy_number") is not None
            and not staged.get("number_conflict", False)
            and not staged.get("duplicate_in_file", False)
        }
        shifted = shift_solution_conflicts(database, reserved_numbers)
        existing_quotes = {
            row["fingerprint"] or quote_fingerprint(json.loads(row["data"])): row
            for row in database.execute(
                "SELECT id,number,correlative,data,fingerprint FROM quotes"
            )
        }
        candidates = [
            (staged, existing_quotes.get(staged["fingerprint"]))
            for staged in staged_rows
            if not staged.get("duplicate_in_file", False)
            and not staged.get("number_conflict", False)
            and staged.get("reconcile", False)
            and existing_quotes.get(staged["fingerprint"])
        ]
        candidate_ids = {quote["id"] for _, quote in candidates}
        reconciliation_targets = {
            quote["id"]: staged["legacy_number"] for staged, quote in candidates
        }
        dependencies = {}
        displacements = {}
        for staged, quote in candidates:
            occupant = database.execute(
                "SELECT id,number,correlative FROM quotes WHERE correlative=?",
                (staged["legacy_number"],),
            ).fetchone()
            dependency = occupant["id"] if occupant else None
            if (
                occupant
                and occupant["id"] not in candidate_ids
                and occupant["number"].startswith("ITS-LEG-")
                and quote["correlative"] is not None
            ):
                displacements[occupant["id"]] = (
                    quote["number"],
                    quote["correlative"],
                    occupant["number"],
                )
                dependency = None
            dependencies[quote["id"]] = dependency

        safe_ids = {
            quote_id
            for quote_id, dependency in dependencies.items()
            if dependency is None or dependency in candidate_ids
        }
        changed = True
        while changed:
            changed = False
            for quote_id in tuple(safe_ids):
                dependency = dependencies[quote_id]
                if dependency is not None and dependency not in safe_ids:
                    safe_ids.remove(quote_id)
                    changed = True
        safe_reconciliations = {
            quote_id: reconciliation_targets[quote_id] for quote_id in safe_ids
        }

        temporary_ids = set(safe_reconciliations) | set(displacements)
        for quote_id in temporary_ids:
            database.execute(
                "UPDATE quotes SET number=?,correlative=NULL WHERE id=?",
                (f"TEMP-RECON-{quote_id}", quote_id),
            )
        for quote_id, (number, correlative, previous_number) in displacements.items():
            database.execute(
                "UPDATE quotes SET number=?,correlative=? WHERE id=?",
                (number, correlative, quote_id),
            )
            database.execute(
                """INSERT INTO audit(
                quote_id,user_id,action,at,before,after
                ) VALUES(?,?,?,?,?,?)""",
                (
                    quote_id,
                    user["id"],
                    "liberar_correlativo_legacy",
                    timestamp,
                    json.dumps({"number": previous_number}, ensure_ascii=False),
                    json.dumps({"number": number}, ensure_ascii=False),
                ),
            )

        for staged in staged_rows:
            if staged.get("duplicate_in_file", False):
                skipped += 1
                continue
            fingerprint = staged["fingerprint"]
            existing_quote = existing_quotes.get(fingerprint)
            legacy_number = staged["legacy_number"]
            can_reconcile = bool(
                existing_quote and existing_quote["id"] in safe_reconciliations
            )
            if staged.get("invalid", False) and not can_reconcile:
                invalid += 1
                continue
            expected_number = quote_number("LEG", legacy_number)
            if existing_quote:
                if can_reconcile:
                    occupant = database.execute(
                        "SELECT id FROM quotes WHERE correlative=?",
                        (legacy_number,),
                    ).fetchone()
                    if occupant and occupant["id"] != existing_quote["id"]:
                        old_correlative = existing_quote["correlative"]
                        old_available = (
                            old_correlative is not None
                            and not database.execute(
                                "SELECT 1 FROM quotes WHERE correlative=?",
                                (old_correlative,),
                            ).fetchone()
                        )
                        database.execute(
                            "UPDATE quotes SET number=?,correlative=? WHERE id=?",
                            (
                                existing_quote["number"]
                                if old_available
                                else f"ITS-LEG-PEND-{existing_quote['id']}",
                                old_correlative if old_available else None,
                                existing_quote["id"],
                            ),
                        )
                        conflicts += 1
                        skipped += 1
                        continue
                    database.execute(
                        "UPDATE quotes SET number=?,correlative=? WHERE id=?",
                        (expected_number, legacy_number, existing_quote["id"]),
                    )
                    database.execute(
                        """INSERT INTO audit(
                        quote_id,user_id,action,at,before,after
                        ) VALUES(?,?,?,?,?,?)""",
                        (
                            existing_quote["id"],
                            user["id"],
                            "reconciliar_numero",
                            timestamp,
                            json.dumps(
                                {"number": existing_quote["number"]},
                                ensure_ascii=False,
                            ),
                            json.dumps({"number": expected_number}, ensure_ascii=False),
                        ),
                    )
                    reconciled += 1
                    if staged.get("invalid", False):
                        invalid += 1
                else:
                    if existing_quote["number"] != expected_number:
                        conflicts += 1
                    skipped += 1
                continue
            data = staged["data"]
            serialized = json.dumps(data, ensure_ascii=False)
            old_timestamp = iso(now() - timedelta(hours=25))
            if database.execute(
                "SELECT 1 FROM quotes WHERE correlative=?", (legacy_number,)
            ).fetchone():
                conflicts += 1
                skipped += 1
                continue
            quote_id = database.execute(
                """INSERT INTO quotes(
                number,correlative,owner_id,created_at,last_user_edit_at,data,fingerprint
                ) VALUES(?,?,?,?,?,?,?)""",
                (
                    expected_number,
                    legacy_number,
                    user["id"],
                    timestamp,
                    old_timestamp,
                    serialized,
                    fingerprint,
                ),
            ).lastrowid
            database.execute(
                """INSERT INTO audit(
                quote_id,user_id,action,at,before,after
                ) VALUES(?,?,?,?,?,?)""",
                (
                    quote_id,
                    user["id"],
                    "importar",
                    timestamp,
                    None,
                    serialized,
                ),
            )
            snapshot_quote(database, quote_id, user["id"])
            existing_quotes[fingerprint] = database.execute(
                """SELECT id,number,correlative,data,fingerprint
                FROM quotes WHERE id=?""",
                (quote_id,),
            ).fetchone()
            imported += 1
        bump_correlative(database, max(reserved_numbers, default=0))
        database.execute("DELETE FROM import_batches WHERE id=?", (batch_id,))
    flash(
        f"Se importaron {imported} cotizaciones y se reconciliaron "
        f"{reconciled} números; {skipped} duplicadas, {invalid} inválidas y "
        f"{conflicts} conflictos se omitieron. "
        f"Se renumeraron {shifted} solicitudes nuevas para mantener el correlativo."
    )
    return redirect(url_for("quotes.index"))


@bp.route("/import/cancel/<batch_id>", methods=["POST"])
@admin_required
def import_cancel(batch_id):
    user = current_user()
    with connection() as database:
        database.execute(
            "DELETE FROM import_batches WHERE id=? AND user_id=?",
            (batch_id, user["id"]),
        )
    flash("Importación cancelada")
    return redirect(url_for("admin.import_excel"))

import hashlib
import json
import re
import secrets
from datetime import UTC, datetime
from pathlib import Path

from flask import Blueprint, abort, current_app, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

from .attachments import insert_attachment, remove_attachment, store_attachment
from .auth import (
    _clear_login_failures,
    _login_locked,
    _record_login_failure,
)
from .db import INTEGRITY_ERRORS, connection, iso
from .numbering import next_correlative, quote_number

bp = Blueprint("integration", __name__, url_prefix="/api/integration")


def normalize_quote_status(request_status, workflow_status):
    if workflow_status == "rechazada":
        return "rejected"
    if request_status == "cancelada":
        return "cancelled"
    if workflow_status == "enviada":
        return "issued"
    mapping = {
        "registrada": "received",
        "pendiente_asignacion": "received",
        "en_cotizacion": "in_preparation",
        "en_correccion": "in_preparation",
        "requiere_informacion": "requires_information",
        "entregada": "in_preparation",
    }
    try:
        return mapping[request_status]
    except KeyError as error:
        raise ValueError("Estado de cotización no soportado") from error


def _authorized():
    expected = current_app.config.get("INTEGRATION_API_TOKEN", "")
    authorization = request.headers.get("Authorization", "")
    supplied = authorization[7:] if authorization.startswith("Bearer ") else ""
    return bool(expected and supplied and secrets.compare_digest(expected, supplied))


@bp.before_request
def require_integration_token():
    if not _authorized():
        abort(401)


def _contact_payload():
    data = request.get_json(silent=True) or {}
    full_name = " ".join(str(data.get("fullName", "")).split())
    position = " ".join(str(data.get("position", "")).split())
    email = str(data.get("email", "")).strip().lower()
    phone = " ".join(str(data.get("phone", "")).split())
    if not full_name or len(full_name) > 150:
        abort(400, "El nombre es obligatorio y admite hasta 150 caracteres")
    if len(position) > 150:
        abort(400, "El cargo admite hasta 150 caracteres")
    if email and (
        len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email)
    ):
        abort(400, "Correo inválido")
    if len(phone) > 50:
        abort(400, "El teléfono admite hasta 50 caracteres")
    return full_name, position, email, phone


def _contact_json(row):
    return {
        "id": row["id"],
        "clientId": row["client_id"],
        "fullName": row["full_name"],
        "position": row["position"],
        "email": row["email"],
        "phone": row["phone"],
        "isPrimary": bool(row["is_primary"]),
        "isActive": bool(row["active"]),
    }


def _client_query(seller_email):
    if seller_email:
        return (
            """SELECT DISTINCT clients.id,clients.name,clients.tax_id,clients.active
            FROM clients JOIN client_sellers ON client_sellers.client_id=clients.id
            JOIN users ON users.id=client_sellers.user_id
            WHERE clients.active=1 AND users.is_active=1
            AND lower(COALESCE(NULLIF(users.email,''),users.username))=?""",
            (seller_email,),
        )
    return "SELECT id,name,tax_id,active FROM clients WHERE active=1", ()


def _client_json(row):
    return {
        "id": row["id"],
        "name": row["name"],
        "taxId": row["tax_id"],
        "isActive": bool(row["active"]),
    }


def _problem(status, code, detail):
    return jsonify({"code": code, "detail": detail, "status": status}), status


def _clean_text(value, maximum):
    normalized = " ".join(str(value or "").split())
    return normalized if len(normalized) <= maximum else None


def _quote_request_payload():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None, _problem(400, "invalid_json", "Envía un objeto JSON válido.")
    if data.get("contractVersion") != "1.0":
        return None, _problem(
            400, "unsupported_contract", "La versión de contrato debe ser 1.0."
        )
    quote_type = _clean_text(data.get("quoteType"), 100)
    description = _clean_text(data.get("description"), 5000)
    seller_email = _clean_text(data.get("sellerEmail"), 254)
    contact = data.get("contact") if isinstance(data.get("contact"), dict) else {}
    contact_name = _clean_text(contact.get("name"), 150)
    contact_position = _clean_text(contact.get("position"), 150)
    contact_email = _clean_text(contact.get("email"), 254)
    contact_phone = _clean_text(contact.get("phone"), 50)
    if not quote_type:
        return None, _problem(
            400, "invalid_quote_type", "El tipo de cotización es obligatorio."
        )
    if not description:
        return None, _problem(
            400, "invalid_description", "El requerimiento es obligatorio."
        )
    if not seller_email or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", seller_email):
        return None, _problem(
            400, "invalid_seller_email", "El correo del vendedor no es válido."
        )
    if not contact_name or len(contact_name.split()) < 2 or not contact_position:
        return None, _problem(
            400,
            "invalid_contact",
            "El nombre, apellido y cargo del contacto son obligatorios.",
        )
    if not contact_email or not re.fullmatch(
        r"[^\s@]+@[^\s@]+\.[^\s@]+", contact_email
    ):
        return None, _problem(
            400, "invalid_contact_email", "El correo del contacto no es válido."
        )
    try:
        client_id = int(data.get("clientId"))
        opportunity_id = int(data.get("opportunityId"))
        contact_id = int(contact["id"]) if contact.get("id") else None
    except (TypeError, ValueError):
        return None, _problem(
            400,
            "invalid_reference",
            "Los identificadores de cliente, contacto y oportunidad "
            "deben ser numéricos.",
        )
    due_date = str(data.get("dueDate") or "").strip()
    if due_date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", due_date):
        return None, _problem(400, "invalid_due_date", "La fecha límite no es válida.")
    invalid_contact = contact_id is not None and contact_id <= 0
    if client_id <= 0 or opportunity_id <= 0 or invalid_contact:
        return None, _problem(
            400, "invalid_reference", "Los identificadores no son válidos."
        )
    return {
        "contractVersion": "1.0",
        "opportunityId": opportunity_id,
        "clientId": client_id,
        "quoteType": quote_type,
        "dueDate": due_date,
        "description": description,
        "sellerEmail": seller_email.lower(),
        "contact": {
            "id": contact_id,
            "name": contact_name.title(),
            "position": contact_position,
            "email": contact_email.lower(),
            "phone": contact_phone or "",
        },
    }, None


def _received_quote_request(database, source, idempotency_key):
    return database.execute(
        """SELECT integration_quote_requests.request_hash,
            integration_quote_requests.correlation_id,
            integration_quote_requests.received_at,
            quotes.id,quotes.number,quotes.request_status
        FROM integration_quote_requests
        JOIN quotes ON quotes.id=integration_quote_requests.quote_id
        WHERE integration_quote_requests.source=?
        AND integration_quote_requests.idempotency_key=?""",
        (source, idempotency_key),
    ).fetchone()


def _quote_request_response(row, replayed):
    return {
        "contractVersion": "1.0",
        "internalId": row["id"],
        "number": row["number"],
        "status": row["request_status"],
        "receivedAt": row["received_at"],
        "correlationId": row["correlation_id"],
        "replayed": replayed,
    }


@bp.get("/v1/quote-requests/by-key")
def quote_request_by_key():
    key = request.args.get("key", "").strip()
    if not key or len(key) > 200:
        return _problem(400, "invalid_idempotency_key", "La clave de envío no es válida.")
    with connection() as database:
        row = _received_quote_request(database, "opportunities-portal", key)
    if row is None:
        return _problem(404, "quote_request_not_found", "No existe una solicitud para este envío.")
    return jsonify(_quote_request_response(row, True))


@bp.get("/v1/quote-requests/<int:quote_id>/status")
def quote_request_status(quote_id):
    with connection() as database:
        row = database.execute(
            """SELECT quotes.id,quotes.number,quotes.request_status,
                quotes.workflow_status,quotes.version,quotes.last_user_edit_at
            FROM quotes
            JOIN integration_quote_requests
              ON integration_quote_requests.quote_id=quotes.id
            WHERE quotes.id=? AND integration_quote_requests.source=?""",
            (quote_id, "opportunities-portal"),
        ).fetchone()
        latest_event = database.execute(
            """SELECT remote_version,payload
            FROM quote_status_webhook_outbox
            WHERE quote_id=? ORDER BY remote_version DESC LIMIT 1""",
            (quote_id,),
        ).fetchone()
    if row is None:
        return _problem(
            404, "quote_request_not_found", "La solicitud integrada no existe."
        )
    try:
        status = normalize_quote_status(row["request_status"], row["workflow_status"])
    except ValueError:
        return _problem(
            409,
            "unsupported_quote_status",
            "La solicitud tiene un estado que no puede sincronizarse.",
        )
    base_url = current_app.config.get("QUOTES_PUBLIC_BASE_URL", "").rstrip("/")
    latest_payload = json.loads(latest_event["payload"]) if latest_event else {}
    return jsonify(
        {
            "contractVersion": "1.0",
            "internalId": row["id"],
            "number": row["number"],
            "status": status,
            "sourceStatus": f"{row['request_status']}/{row['workflow_status']}",
            "version": latest_event["remote_version"] if latest_event else 0,
            "changedAt": latest_payload.get("changedAt") or row["last_user_edit_at"],
            "reason": latest_payload.get("reason"),
            "url": latest_payload.get("url")
            or (f"{base_url}/quote/{row['id']}" if base_url else None),
        }
    )


@bp.post("/v1/quote-requests/<int:quote_id>/attachments")
def receive_quote_request_attachment(quote_id):
    source_id = _clean_text(request.form.get("sourceId"), 200)
    expected_sha = str(request.form.get("sha256") or "").strip().lower()
    upload = request.files.get("file")
    if not source_id:
        return _problem(
            400, "invalid_source_id", "El identificador de origen es obligatorio."
        )
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
        return _problem(400, "invalid_sha256", "El hash SHA-256 no es válido.")
    if upload is None or not upload.filename:
        return _problem(
            400, "missing_attachment", "Selecciona un archivo para transferir."
        )

    with connection() as database:
        quote = database.execute(
            """SELECT quotes.id FROM quotes
            JOIN integration_quote_requests
              ON integration_quote_requests.quote_id=quotes.id
            WHERE quotes.id=? AND integration_quote_requests.source=?""",
            (quote_id, "opportunities-portal"),
        ).fetchone()
        if quote is None:
            return _problem(
                404,
                "quote_request_not_found",
                "La solicitud integrada no existe.",
            )
        previous = database.execute(
            """SELECT integration_quote_attachments.sha256,
                quote_attachments.id,quote_attachments.original_name
            FROM integration_quote_attachments
            JOIN quote_attachments
              ON quote_attachments.id=integration_quote_attachments.attachment_id
            WHERE integration_quote_attachments.quote_id=?
              AND integration_quote_attachments.source_id=?""",
            (quote_id, source_id),
        ).fetchone()
        if previous:
            if previous["sha256"] != expected_sha:
                return _problem(
                    409,
                    "attachment_idempotency_conflict",
                    "El archivo de origen ya fue recibido con otro contenido.",
                )
            return jsonify(
                {
                    "contractVersion": "1.0",
                    "attachmentId": previous["id"],
                    "originalName": previous["original_name"],
                    "replayed": True,
                }
            )

    stored = store_attachment(upload, required=True)
    target = Path(current_app.config["UPLOAD_FOLDER"]) / stored["stored_name"]
    with target.open("rb") as transferred:
        actual_sha = hashlib.sha256(transferred.read()).hexdigest()
    if actual_sha != expected_sha:
        remove_attachment(stored)
        return _problem(
            400,
            "attachment_hash_mismatch",
            "El archivo recibido no coincide con su hash.",
        )
    try:
        with connection() as database:
            attachment_id = insert_attachment(database, quote_id, None, stored)
            database.execute(
                """INSERT INTO integration_quote_attachments(
                quote_id,source_id,sha256,attachment_id,received_at
                ) VALUES(?,?,?,?,?)""",
                (quote_id, source_id, expected_sha, attachment_id, iso()),
            )
    except Exception:
        remove_attachment(stored)
        raise
    return (
        jsonify(
            {
                "contractVersion": "1.0",
                "attachmentId": attachment_id,
                "originalName": stored["original_name"],
                "replayed": False,
            }
        ),
        201,
    )


def _directory_users(database):
    return database.execute(
        """SELECT users.id,users.username,users.first_name,users.last_name,
            users.email,users.phone,users.role,users.access_role,
            access.code AS effective_access_role,
            access.name AS effective_access_role_name
        FROM users
        LEFT JOIN effective_user_roles AS access ON access.user_id=users.id
        WHERE users.is_active=1
        ORDER BY lower(COALESCE(
            NULLIF(trim(users.first_name || ' ' || users.last_name), ''),
            NULLIF(users.email,''),users.username)),users.id"""
    ).fetchall()


def _directory_user_json(row):
    return {
        "id": row["id"],
        "displayName": (
            f"{row['first_name']} {row['last_name']}".strip()
            or row["email"]
            or row["username"]
        ),
        "email": row["email"] or row["username"],
        "phone": row["phone"],
        "role": row["role"],
        "accessRole": (
            row["effective_access_role_name"]
            or row["effective_access_role"]
            or row["access_role"]
        ),
        "isActive": True,
    }


@bp.get("/users")
def users():
    with connection() as database:
        rows = _directory_users(database)
    return jsonify([_directory_user_json(row) for row in rows])


@bp.get("/v1/status")
def status_v1():
    return jsonify(
        {
            "service": "quotes-portal-integration",
            "contractVersion": "1.0",
            "status": "ready",
        }
    )


@bp.post("/v1/authenticate")
def authenticate_v1():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _problem(400, "invalid_json", "Envía un objeto JSON válido.")
    identifier = str(data.get("email") or "").strip().lower()
    password = data.get("password")
    if not identifier or not isinstance(password, str) or not password:
        return _problem(401, "invalid_credentials", "Credenciales incorrectas.")

    # The integration token makes this a trusted server-to-server call.  Keep
    # the lockout key independent per account even though calls share an IP.
    key = f"opportunities|{identifier.casefold()}"
    lock_seconds = current_app.config["LOGIN_LOCK_MINUTES"] * 60
    if _login_locked(key):
        return (
            *_problem(429, "temporarily_locked", "Demasiados intentos."),
            {"Retry-After": str(lock_seconds)},
        )

    with connection() as database:
        user = database.execute(
            """SELECT users.*,access.code AS effective_access_role,
                access.name AS effective_access_role_name
            FROM users
            LEFT JOIN effective_user_roles AS access ON access.user_id=users.id
            WHERE users.is_active=1 AND (
                lower(users.username)=? OR lower(COALESCE(users.email,''))=?)
            LIMIT 1""",
            (identifier, identifier),
        ).fetchone()
    if not user or not check_password_hash(user["password_hash"], password):
        locked_until = _record_login_failure(key)
        if locked_until:
            return (
                *_problem(429, "temporarily_locked", "Demasiados intentos."),
                {"Retry-After": str(lock_seconds)},
            )
        return _problem(401, "invalid_credentials", "Credenciales incorrectas.")

    _clear_login_failures(key)
    if user["must_change_password"]:
        return _problem(
            403,
            "password_change_required",
            "Debes cambiar tu contraseña inicial en el Portal de Cotizaciones.",
        )
    return jsonify(_authentication_payload(user))


def _authentication_payload(user):
    display_name = (
        f"{user['first_name']} {user['last_name']}".strip()
        or user["email"]
        or user["username"]
    )
    return {
        "contractVersion": "1.0",
        "userId": user["id"],
        "displayName": display_name,
        "email": (user["email"] or user["username"]).strip().lower(),
        "accessRole": user["effective_access_role_name"]
        or user["effective_access_role"]
        or user["access_role"]
        or user["role"],
    }


@bp.post("/v1/change-initial-password")
def change_initial_password_v1():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _problem(400, "invalid_json", "Envía un objeto JSON válido.")
    identifier = str(data.get("email") or "").strip().lower()
    current_password = data.get("currentPassword")
    new_password = data.get("newPassword")
    confirmation = data.get("confirmation")
    if not identifier or not isinstance(current_password, str):
        return _problem(401, "invalid_credentials", "Credenciales incorrectas.")
    if not isinstance(new_password, str) or len(new_password) < 12:
        return _problem(
            400,
            "weak_password",
            "La nueva contraseña debe tener al menos 12 caracteres.",
        )
    if new_password != confirmation:
        return _problem(400, "password_mismatch", "Las contraseñas no coinciden.")

    key = f"opportunities|{identifier.casefold()}"
    lock_seconds = current_app.config["LOGIN_LOCK_MINUTES"] * 60
    if _login_locked(key):
        return (
            *_problem(429, "temporarily_locked", "Demasiados intentos."),
            {"Retry-After": str(lock_seconds)},
        )
    with connection() as database:
        user = database.execute(
            """SELECT users.*,access.code AS effective_access_role,
                access.name AS effective_access_role_name
            FROM users
            LEFT JOIN effective_user_roles AS access ON access.user_id=users.id
            WHERE users.is_active=1 AND (
                lower(users.username)=? OR lower(COALESCE(users.email,''))=?)
            LIMIT 1""",
            (identifier, identifier),
        ).fetchone()
    if not user or not check_password_hash(user["password_hash"], current_password):
        locked_until = _record_login_failure(key)
        if locked_until:
            return (
                *_problem(429, "temporarily_locked", "Demasiados intentos."),
                {"Retry-After": str(lock_seconds)},
            )
        return _problem(401, "invalid_credentials", "Credenciales incorrectas.")
    if not user["must_change_password"]:
        return _problem(
            409, "password_already_changed", "La contraseña ya fue actualizada."
        )
    if check_password_hash(user["password_hash"], new_password):
        return _problem(
            400,
            "password_reused",
            "La nueva contraseña debe ser distinta de la temporal.",
        )

    with connection() as database:
        database.execute(
            """UPDATE users SET password_hash=?,must_change_password=0,
            auth_version=auth_version+1 WHERE id=? AND must_change_password=1""",
            (generate_password_hash(new_password), user["id"]),
        )
        database.execute(
            """INSERT INTO audit(quote_id,user_id,action,at,before,after)
            VALUES(NULL,?,?,?,?,?)""",
            (user["id"], "cambiar_contrasena_inicial", iso(), None, None),
        )
    _clear_login_failures(key)
    return jsonify(_authentication_payload(user))


@bp.get("/v1/snapshot")
def snapshot_v1():
    """Return one bounded, consistent master-data snapshot for background consumers."""
    with connection() as database:
        user_rows = _directory_users(database)
        client_rows = database.execute(
            "SELECT id,name,tax_id,active FROM clients WHERE active=1 ORDER BY name,id"
        ).fetchall()
        contact_rows = database.execute(
            """SELECT * FROM client_contacts WHERE active=1
            ORDER BY client_id,is_primary DESC,full_name,id"""
        ).fetchall()
        portfolio_rows = database.execute(
            """SELECT lower(COALESCE(
                NULLIF(users.email,''),users.username)) AS seller_email,
                client_sellers.client_id
            FROM client_sellers JOIN users ON users.id=client_sellers.user_id
            JOIN clients ON clients.id=client_sellers.client_id
            WHERE users.is_active=1 AND clients.active=1
            ORDER BY seller_email,client_sellers.client_id"""
        ).fetchall()

    contacts_by_client = {}
    for row in contact_rows:
        contacts_by_client.setdefault(row["client_id"], []).append(_contact_json(row))
    clients_payload = [
        _client_json(row) | {"contacts": contacts_by_client.get(row["id"], [])}
        for row in client_rows
    ]
    portfolios = {}
    for row in portfolio_rows:
        portfolios.setdefault(row["seller_email"], []).append(row["client_id"])
    return jsonify(
        {
            "contractVersion": "1.0",
            "generatedAt": datetime.now(UTC).isoformat(),
            "clients": clients_payload,
            "users": [_directory_user_json(row) for row in user_rows],
            "portfolios": [
                {"sellerEmail": email, "clientIds": client_ids}
                for email, client_ids in portfolios.items()
            ],
        }
    )


@bp.post("/v1/quote-requests")
def create_quote_request_v1():
    source = "opportunities-portal"
    idempotency_key = request.headers.get("Idempotency-Key", "").strip()
    correlation_id = request.headers.get("X-Correlation-Id", "").strip()
    if not idempotency_key or len(idempotency_key) > 200:
        return _problem(
            400,
            "invalid_idempotency_key",
            "Idempotency-Key es obligatorio y admite hasta 200 caracteres.",
        )
    if not correlation_id or len(correlation_id) > 200:
        return _problem(
            400,
            "invalid_correlation_id",
            "X-Correlation-Id es obligatorio y admite hasta 200 caracteres.",
        )
    payload, error = _quote_request_payload()
    if error:
        return error
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    request_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    try:
        with connection() as database:
            previous = _received_quote_request(database, source, idempotency_key)
            if previous:
                if previous["request_hash"] != request_hash:
                    return _problem(
                        409,
                        "idempotency_conflict",
                        "La clave ya fue utilizada con una solicitud diferente.",
                    )
                return jsonify(_quote_request_response(previous, True)), 200

            seller = database.execute(
                """SELECT id,first_name,last_name,email,username FROM users
                WHERE is_active=1
                AND lower(COALESCE(NULLIF(email,''),username))=?""",
                (payload["sellerEmail"],),
            ).fetchone()
            if not seller:
                return _problem(
                    422, "seller_not_found", "El vendedor no está registrado."
                )
            client = database.execute(
                """SELECT clients.id,clients.name FROM clients
                JOIN client_sellers ON client_sellers.client_id=clients.id
                WHERE clients.id=? AND clients.active=1
                AND client_sellers.user_id=?""",
                (payload["clientId"], seller["id"]),
            ).fetchone()
            if not client:
                return _problem(
                    422,
                    "client_outside_portfolio",
                    "El cliente no pertenece a la cartera activa del vendedor.",
                )
            quote_type = database.execute(
                """SELECT value FROM catalog_entries
                WHERE kind='tipo_cotizacion' AND active=1
                AND lower(value)=lower(?)""",
                (payload["quoteType"],),
            ).fetchone()
            if not quote_type:
                return _problem(
                    422,
                    "quote_type_not_found",
                    "Selecciona un tipo de cotización activo.",
                )

            contact_payload = payload["contact"]
            contact = None
            if contact_payload["id"]:
                contact = database.execute(
                    """SELECT * FROM client_contacts
                    WHERE id=? AND client_id=? AND active=1""",
                    (contact_payload["id"], client["id"]),
                ).fetchone()
                if not contact:
                    return _problem(
                        422,
                        "contact_not_found",
                        "El contacto no pertenece al cliente seleccionado.",
                    )
            if contact is None:
                contact = database.execute(
                    """SELECT * FROM client_contacts
                    WHERE client_id=? AND lower(email)=?""",
                    (client["id"], contact_payload["email"]),
                ).fetchone()
            if contact is not None and not contact["active"]:
                return _problem(
                    422,
                    "contact_inactive",
                    "El contacto está inactivo en Cotizaciones. Reactívalo en la ficha del cliente o corrige el correo antes de reenviar.",
                )
            timestamp = iso()
            if contact is None:
                contact_id = database.execute(
                    """INSERT INTO client_contacts(
                    client_id,full_name,position,email,phone,created_at,updated_at
                    ) VALUES(?,?,?,?,?,?,?)""",
                    (
                        client["id"],
                        contact_payload["name"],
                        contact_payload["position"],
                        contact_payload["email"],
                        contact_payload["phone"],
                        timestamp,
                        timestamp,
                    ),
                ).lastrowid
                contact = database.execute(
                    "SELECT * FROM client_contacts WHERE id=?", (contact_id,)
                ).fetchone()

            seller_name = (
                f"{seller['first_name']} {seller['last_name']}".strip()
                or seller["email"]
                or seller["username"]
            )
            quote_data = {
                "solicitud": timestamp[:10],
                "fecha": "",
                "vendedor": seller_name,
                "deteccion": "Portal de oportunidades",
                "levantamiento": "",
                "propuesta": "",
                "fabrica": "",
                "area": "",
                "rfq": f"OP-{payload['opportunityId']}",
                "cliente": client["name"],
                "descripcion": payload["description"],
                "clp": "",
                "usd": "",
                "eur": "",
                "margen": "",
                "utilidad_usd": "",
                "estado": "",
                "tipo_cotizacion": quote_type["value"],
            }
            serialized = json.dumps(quote_data, ensure_ascii=False)
            quote_id = database.execute(
                """INSERT INTO quotes(
                number,owner_id,created_at,last_user_edit_at,data,fingerprint,
                request_status,due_date,client_id,client_contact_name,
                client_email,client_phone,client_contact_id
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    f"TEMP-{secrets.token_hex(8)}",
                    seller["id"],
                    timestamp,
                    timestamp,
                    serialized,
                    request_hash,
                    "pendiente_asignacion",
                    payload["dueDate"] or None,
                    client["id"],
                    contact["full_name"],
                    contact["email"],
                    contact["phone"],
                    contact["id"],
                ),
            ).lastrowid
            correlative = next_correlative(database)
            number = quote_number("SOL", correlative)
            database.execute(
                "UPDATE quotes SET number=?,correlative=? WHERE id=?",
                (number, correlative, quote_id),
            )
            database.execute(
                """INSERT INTO audit(quote_id,user_id,action,at,before,after)
                VALUES(?,?,?,?,?,?)""",
                (
                    quote_id,
                    seller["id"],
                    "crear_solicitud_integracion",
                    timestamp,
                    None,
                    canonical,
                ),
            )
            database.execute(
                """INSERT INTO integration_quote_requests(
                source,idempotency_key,request_hash,quote_id,correlation_id,received_at
                ) VALUES(?,?,?,?,?,?)""",
                (
                    source,
                    idempotency_key,
                    request_hash,
                    quote_id,
                    correlation_id,
                    timestamp,
                ),
            )
            from .status_webhooks import enqueue_quote_status_event

            enqueue_quote_status_event(database, quote_id)
            row = _received_quote_request(database, source, idempotency_key)
            return jsonify(_quote_request_response(row, False)), 201
    except INTEGRITY_ERRORS as error:
        with connection() as database:
            previous = _received_quote_request(database, source, idempotency_key)
        if previous:
            if previous["request_hash"] == request_hash:
                return jsonify(_quote_request_response(previous, True)), 200
            return _problem(409, "idempotency_conflict", "La clave ya tiene una solicitud registrada con otros datos.")
        constraint = getattr(getattr(error, "diag", None), "constraint_name", None)
        current_app.logger.error(
            "No se pudo registrar la solicitud de la oportunidad %s. Restricción: %s",
            payload["opportunityId"],
            constraint or getattr(error, "sqlite_errorname", None) or "desconocida",
        )
        return _problem(
            409,
            "quote_storage_conflict",
            "Cotizaciones no pudo registrar la solicitud. Solicita al administrador revisar el registro de integración.",
        )


@bp.get("/clients")
def clients():
    seller_email = request.args.get("sellerEmail", "").strip().lower()
    query, parameters = _client_query(seller_email)
    with connection() as database:
        rows = database.execute(
            f"SELECT * FROM ({query}) AS clients ORDER BY clients.name,clients.id",
            parameters,
        ).fetchall()
    return jsonify([_client_json(row) for row in rows])


@bp.get("/catalog")
def catalog():
    seller_email = request.args.get("sellerEmail", "").strip().lower()
    query, parameters = _client_query(seller_email)
    with connection() as database:
        rows = database.execute(
            f"""SELECT clients.id AS catalog_client_id, clients.name, clients.tax_id,
                clients.active AS client_active,
                contacts.id, contacts.client_id, contacts.full_name, contacts.position,
                contacts.email, contacts.phone, contacts.is_primary, contacts.active
            FROM ({query}) AS clients
            LEFT JOIN client_contacts AS contacts
                ON contacts.client_id=clients.id AND contacts.active=1
            ORDER BY clients.name, clients.id,
                contacts.is_primary DESC, contacts.full_name, contacts.id""",
            parameters,
        ).fetchall()
    payload = {}
    for row in rows:
        client_id = row["catalog_client_id"]
        if client_id not in payload:
            payload[client_id] = _client_json(
                dict(row) | {"id": client_id, "active": row["client_active"]}
            ) | {"contacts": []}
        if row["id"] is not None:
            payload[client_id]["contacts"].append(_contact_json(row))
    return jsonify(list(payload.values()))


@bp.get("/clients/<int:client_id>/contacts")
def contacts(client_id):
    with connection() as database:
        client = database.execute(
            "SELECT 1 FROM clients WHERE id=?", (client_id,)
        ).fetchone()
        if not client:
            abort(404)
        rows = database.execute(
            """SELECT * FROM client_contacts
            WHERE client_id=? AND active=1 ORDER BY is_primary DESC,full_name,id""",
            (client_id,),
        ).fetchall()
    return jsonify([_contact_json(row) for row in rows])


@bp.post("/clients/<int:client_id>/contacts")
def create_contact(client_id):
    full_name, position, email, phone = _contact_payload()
    timestamp = iso()
    try:
        with connection() as database:
            client = database.execute(
                "SELECT 1 FROM clients WHERE id=? AND active=1", (client_id,)
            ).fetchone()
            if not client:
                abort(404)
            contact_id = database.execute(
                """INSERT INTO client_contacts(
                client_id,full_name,position,email,phone,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?)""",
                (client_id, full_name, position, email, phone, timestamp, timestamp),
            ).lastrowid
            row = database.execute(
                "SELECT * FROM client_contacts WHERE id=?", (contact_id,)
            ).fetchone()
    except INTEGRITY_ERRORS:
        abort(409, "Ya existe un contacto con ese correo para el cliente")
    return jsonify(_contact_json(row)), 201


@bp.put("/v1/whatsapp/opportunities/<int:opportunity_id>")
def whatsapp_opportunity(opportunity_id):
    """Renovar o retirar una oportunidad validada por el portal de origen."""
    import time

    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not 0 < opportunity_id < 2**63:
        abort(400)
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if data.get("active") is False:
            db.execute(
                "DELETE FROM whatsapp_opportunities WHERE opportunity_id=?",
                (opportunity_id,),
            )
            return "", 204
        uid, cid = data.get("sellerId"), data.get("clientId")
        if data.get("active") is not True or any(
            type(x) is not int or not 0 < x < 2**31 for x in (uid, cid)
        ):
            abort(400)
        if not db.execute(
            """SELECT 1 FROM client_sellers s
            JOIN users u ON u.id=s.user_id JOIN clients c ON c.id=s.client_id
            JOIN effective_user_roles r ON r.user_id=u.id
            WHERE u.id=? AND c.id=? AND u.is_active=1 AND c.active=1
            AND r.code='vendedor'""",
            (uid, cid),
        ).fetchone():
            abort(422)
        db.execute(
            """INSERT INTO whatsapp_opportunities
            (opportunity_id,seller_id,client_id,expires) VALUES(?,?,?,?)
            ON CONFLICT(opportunity_id) DO UPDATE SET seller_id=excluded.seller_id,
            client_id=excluded.client_id,expires=excluded.expires""",
            (opportunity_id, uid, cid, int(time.time()) + 900),
        )
    return "", 204

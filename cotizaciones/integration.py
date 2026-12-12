import re
import secrets
from datetime import UTC, datetime

from flask import Blueprint, abort, current_app, jsonify, request

from .db import INTEGRITY_ERRORS, connection, iso

bp = Blueprint("integration", __name__, url_prefix="/api/integration")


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


def _directory_users(database):
    return database.execute(
        """SELECT users.id,users.username,users.first_name,users.last_name,
            users.email,users.phone,users.role,users.access_role,
            access.code AS effective_access_role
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
        "accessRole": row["effective_access_role"] or row["access_role"],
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

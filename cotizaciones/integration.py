import re
import secrets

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


@bp.get("/clients")
def clients():
    seller_email = request.args.get("sellerEmail", "").strip().lower()
    with connection() as database:
        if seller_email:
            rows = database.execute(
                """SELECT DISTINCT clients.id,clients.name,clients.tax_id,clients.active
                FROM clients JOIN client_sellers ON client_sellers.client_id=clients.id
                JOIN users ON users.id=client_sellers.user_id
                WHERE clients.active=1 AND users.is_active=1
                AND lower(COALESCE(NULLIF(users.email,''),users.username))=?
                ORDER BY clients.name,clients.id""",
                (seller_email,),
            ).fetchall()
        else:
            rows = database.execute(
                "SELECT id,name,tax_id,active FROM clients WHERE active=1 ORDER BY name,id"
            ).fetchall()
    return jsonify([
        {"id": row["id"], "name": row["name"], "taxId": row["tax_id"], "isActive": bool(row["active"])}
        for row in rows
    ])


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

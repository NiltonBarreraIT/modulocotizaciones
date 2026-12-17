"""Recepción firmada de Meta y respuestas opcionales."""

import hashlib
import hmac
from datetime import UTC, datetime

from flask import Blueprint, Response, current_app, request

from .attachments import remove_attachment
from .db import connection, iso
from .whatsapp_delivery import accept, deliver
from .whatsapp_photo import prepare

bp = Blueprint("whatsapp_webhook", __name__)
_STATUS_RANK = {"sent": 1, "delivered": 2, "read": 3, "failed": 4}


def messages(payload, phone_id):
    if payload.get("object") != "whatsapp_business_account":
        return
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            if change.get("field") != "messages":
                continue
            value = change["value"]
            if value.get("metadata", {}).get("phone_number_id") != phone_id:
                continue
            for message in value.get("messages", []):
                mid = message.get("id")
                if isinstance(mid, str) and mid:
                    yield hashlib.sha256(mid.encode()).hexdigest(), message


def advance_statuses(payload, phone_id):
    if payload.get("object") != "whatsapp_business_account":
        return
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            if change.get("field") != "messages":
                continue
            value = change.get("value", {})
            if value.get("metadata", {}).get("phone_number_id") != phone_id:
                continue
            for item in value.get("statuses", []):
                message_id = item.get("id")
                status = item.get("status")
                if (
                    not isinstance(message_id, str)
                    or not message_id
                    or status not in _STATUS_RANK
                ):
                    continue
                try:
                    status_at = datetime.fromtimestamp(
                        int(item.get("timestamp")), UTC
                    ).isoformat(timespec="seconds")
                except (TypeError, ValueError, OSError, OverflowError):
                    status_at = iso()
                errors = item.get("errors")
                error_code = None
                if isinstance(errors, list) and errors and isinstance(errors[0], dict):
                    code = errors[0].get("code")
                    if isinstance(code, (str, int)):
                        error_code = str(code)[:32]
                yield message_id, status, status_at, error_code


def _record_advance_status(database, message_id, status, status_at, error_code):
    row = database.execute(
        "SELECT id,meta_status FROM whatsapp_advance_outbox WHERE message_id=?",
        (message_id,),
    ).fetchone()
    if not row:
        return
    previous = row["meta_status"]
    if previous and _STATUS_RANK[status] < _STATUS_RANK.get(previous, 0):
        return
    database.execute(
        """UPDATE whatsapp_advance_outbox SET meta_status=?,meta_status_at=?,
        meta_error_code=?,updated_at=? WHERE id=?""",
        (
            status,
            status_at,
            error_code if status == "failed" else None,
            iso(),
            row["id"],
        ),
    )


@bp.route("/api/whatsapp/webhook", methods=["GET", "POST"])
def receive():
    config = current_app.config
    token = config["WHATSAPP_VERIFY_TOKEN"]
    secret = config["WHATSAPP_APP_SECRET"]
    phone_id = config["WHATSAPP_PHONE_NUMBER_ID"]
    if not (token and secret and phone_id) or secret == token:
        return "", 503
    if request.method in ("GET", "HEAD"):
        challenge = request.args.get("hub.challenge", "")
        supplied = request.args.get("hub.verify_token", "")
        if (
            request.args.get("hub.mode") != "subscribe"
            or not challenge
            or not hmac.compare_digest(supplied.encode(), token.encode())
        ):
            return "", 403
        return Response(
            challenge, mimetype="text/plain", headers={"Cache-Control": "no-store"}
        )

    raw = request.get_data()
    signature = request.headers.get("X-Hub-Signature-256", "")
    expected = b"sha256=" + hmac.digest(secret.encode(), raw, "sha256").hex().encode()
    if not hmac.compare_digest(signature.encode(), expected):
        return "", 403
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return "", 400
    try:
        batch = dict(messages(payload, phone_id))
        status_batch = list(advance_statuses(payload, phone_id))
    except (AttributeError, KeyError, TypeError):
        return "", 400
    if status_batch:
        with connection() as db:
            for update in status_batch:
                _record_advance_status(db, *update)
    with_errors = False
    for mid, message in batch.items():
        photo = prepare(mid, message)
        db = None
        try:
            with connection() as db:
                db.execute("BEGIN IMMEDIATE")
                accept(db, mid, message, photo)
        except Exception:
            remove_attachment(getattr(db, "pending_photo", None))
            raise
        if config["WHATSAPP_ACCESS_TOKEN"] and not deliver(mid):
            with_errors = True
    return "", 503 if with_errors else 200

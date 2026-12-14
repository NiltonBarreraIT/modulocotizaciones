"""Recepción de prueba de Meta. Sin mensajes salientes ni acciones comerciales."""

import hashlib
import hmac
from datetime import timedelta

from flask import Blueprint, Response, current_app, request

from .db import connection, iso, now

bp = Blueprint("whatsapp_webhook", __name__)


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
                    yield hashlib.sha256(mid.encode()).hexdigest()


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
        hashes = set(messages(payload, phone_id))
    except (AttributeError, KeyError, TypeError):
        return "", 400
    if hashes:
        with connection() as db:
            db.execute(
                "DELETE FROM whatsapp_receipts WHERE received_at<?",
                (iso(now() - timedelta(days=14)),),
            )
            db.executemany(
                """INSERT INTO whatsapp_receipts(message_hash,received_at)
                VALUES(?,?) ON CONFLICT(message_hash) DO NOTHING""",
                [(mid, iso()) for mid in hashes],
            )
    return "", 200

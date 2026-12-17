"""Entrega de respuestas tras confirmar la transacción del mensaje entrante."""

import base64
import hmac
import json
import re
import time
from datetime import timedelta
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from cryptography.fernet import Fernet, InvalidToken
from flask import current_app

from . import whatsapp as wa
from .db import connection, iso, now
from .whatsapp_chat import incoming


def cipher():
    secret = current_app.config["WHATSAPP_APP_SECRET"].encode()
    return Fernet(
        base64.urlsafe_b64encode(hmac.digest(secret, b"ITS WhatsApp outbox", "sha256"))
    )


def accept(db, mid, message, photo=None):
    stamp = int(time.time())
    db.execute(
        "DELETE FROM whatsapp_receipts WHERE received_at<?",
        (iso(now() - timedelta(days=14)),),
    )
    db.execute("DELETE FROM whatsapp_replies WHERE expires<=?", (stamp,))
    first = db.execute(
        """INSERT INTO whatsapp_receipts(message_hash,received_at)
        VALUES(?,?) ON CONFLICT(message_hash) DO NOTHING""",
        (mid, iso()),
    ).rowcount
    db.execute("DELETE FROM whatsapp_chat WHERE expires<=?", (stamp,))
    db.execute("DELETE FROM whatsapp_drafts WHERE expires<=?", (stamp,))
    if not first or not current_app.config["WHATSAPP_ACCESS_TOKEN"]:
        return
    sender = message.get("from")
    if not isinstance(sender, str) or not re.fullmatch(r"569[0-9]{8}", sender):
        return
    if message.get("type") == "image":
        text = "foto"
    elif message.get("type") == "text" and isinstance(message.get("text"), dict):
        text = message["text"].get("body")
    else:
        return
    if not isinstance(text, str) or not text.strip():
        return
    link = wa.sender_link(db, sender)
    if not link or (
        current_app.config["WHATSAPP_PILOT_ONLY"]
        and not link["pilot"]
        and (link["verified_at"] or not link["notify_advances"])
    ):
        wa.event(db, None, "unknown_sender")
        return
    reply = (
        incoming(
            db, link, text.strip(), image=message.get("type") == "image", photo=photo
        )
        if len(text) <= 4096
        else "Mensaje demasiado extenso."
    )
    if len(reply) > 4000:
        reply = "La respuesta es demasiado larga. Acota la búsqueda en el portal."
    data = json.dumps([sender, reply, link["verified_at"], link["pilot"]]).encode()
    db.execute(
        """INSERT INTO whatsapp_replies(message_hash,user_id,ciphertext,expires)
        VALUES(?,?,?,?)""",
        (mid, link["user_id"], cipher().encrypt(data).decode(), stamp + 600),
    )


def send(sender, body):
    config = current_app.config
    phone = config["WHATSAPP_PHONE_NUMBER_ID"]
    payload = {
        "messaging_product": "whatsapp",
        "to": sender,
        "type": "text",
        "text": {"body": body},
    }
    req = Request(
        f"https://graph.facebook.com/v27.0/{phone}/messages",
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + config["WHATSAPP_ACCESS_TOKEN"],
        },
    )
    with urlopen(req, timeout=6) as response:
        return bool(json.load(response).get("messages"))


def log_graph_error(exc):
    # El texto libre de Graph puede incluir datos del destinatario.
    try:
        payload = json.loads(exc.read(16384))
        error = payload.get("error") if isinstance(payload, dict) else None
    except (OSError, ValueError, RecursionError):
        error = None
    if not isinstance(error, dict):
        error = {}
    current_app.logger.warning(
        "WhatsApp Cloud HTTP %s code=%s subcode=%s",
        exc.code,
        *(
            error[k] if type(error.get(k)) is int else "-"
            for k in ("code", "error_subcode")
        ),
    )


def deliver(mid):
    stamp = int(time.time())
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM whatsapp_replies WHERE message_hash=?", (mid,)
        ).fetchone()
        if not row:
            return True
        if row["lease"] > stamp:
            return False
        try:
            sender, body, verified, pilot = json.loads(
                cipher().decrypt(row["ciphertext"].encode())
            )
            link = wa.sender_link(db, sender)
        except InvalidToken:
            link = None
        if (
            not link
            or (
                current_app.config["WHATSAPP_PILOT_ONLY"]
                and not link["pilot"]
                and (verified or not link["notify_advances"])
            )
            or row["user_id"] != link["user_id"]
            or verified != link["verified_at"]
            or pilot != link["pilot"]
            or row["expires"] <= stamp
        ):
            db.execute("DELETE FROM whatsapp_replies WHERE message_hash=?", (mid,))
            return True
        db.execute(
            """UPDATE whatsapp_replies SET lease=?, attempts=attempts+1
            WHERE message_hash=?""",
            (stamp + 30, mid),
        )
    ok = False
    retry = True
    try:
        ok = send(sender, body)
    except HTTPError as exc:
        log_graph_error(exc)
        retry = exc.code in (408, 429) or exc.code >= 500
    except (OSError, ValueError):
        current_app.logger.warning("WhatsApp Cloud sin confirmación de entrega")
    done = ok or not retry or row["attempts"] >= 4
    with connection() as db:
        wa.event(db, row["user_id"], "reply_accepted" if ok else "reply_failed")
        if done:
            db.execute("DELETE FROM whatsapp_replies WHERE message_hash=?", (mid,))
            if not ok and not verified:
                db.execute(
                    """UPDATE whatsapp_links SET code_hash=NULL,expires_at=0
                    WHERE user_id=? AND verified_at IS NULL AND code_hash=?""",
                    (row["user_id"], link["code_hash"]),
                )
        else:
            db.execute(
                "UPDATE whatsapp_replies SET lease=0 WHERE message_hash=?", (mid,)
            )
    return done

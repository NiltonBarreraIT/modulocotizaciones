"""Despacha los avisos de avance ya registrados en la cola persistente."""

import json
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from flask import current_app

from . import whatsapp
from .db import connection, iso

MAX_ATTEMPTS = 6
LEASE_MINUTES = 2


def _timestamp(value):
    return datetime.fromisoformat(value)


def _claim_batch(limit=25, allowed_user_ids=()):
    allowed_user_ids = tuple(sorted(set(allowed_user_ids)))
    if not allowed_user_ids:
        return []
    now = datetime.now(UTC)
    stamp = iso(now)
    lease = iso(now + timedelta(minutes=LEASE_MINUTES))
    placeholders = ",".join("?" for _ in allowed_user_ids)
    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        rows = database.execute(
            f"""SELECT * FROM whatsapp_advance_outbox
            WHERE ((state='pending' AND next_attempt_at<=?)
               OR (state='sending' AND lease_until<=?))
              AND user_id IN ({placeholders})
            ORDER BY id LIMIT ?""",
            (stamp, stamp, *allowed_user_ids, limit),
        ).fetchall()
        claimed = []
        for row in rows:
            if row["attempts"] >= MAX_ATTEMPTS:
                database.execute(
                    """UPDATE whatsapp_advance_outbox
                    SET state='failed',lease_until=NULL,updated_at=?,
                        last_error=COALESCE(last_error,'Se agotaron los reintentos')
                    WHERE id=?""",
                    (stamp, row["id"]),
                )
                continue
            result = database.execute(
                """UPDATE whatsapp_advance_outbox SET state='sending',
                lease_until=?,attempts=attempts+1,updated_at=?
                WHERE id=? AND ((state='pending' AND next_attempt_at<=?)
                    OR (state='sending' AND lease_until<=?))""",
                (lease, stamp, row["id"], stamp, stamp),
            )
            if result.rowcount:
                claimed.append(dict(row) | {"attempts": row["attempts"] + 1})
    return claimed


def _recipient_enabled(database, row):
    current = database.execute(
        """SELECT users.phone,users.is_active,whatsapp_links.mobile,
        whatsapp_links.verified_at,whatsapp_links.notify_advances
        FROM users LEFT JOIN whatsapp_links ON whatsapp_links.user_id=users.id
        WHERE users.id=?""",
        (row["user_id"],),
    ).fetchone()
    return bool(
        current
        and current["is_active"]
        and current["verified_at"]
        and current["notify_advances"]
        and whatsapp.mobile(current["phone"]) == current["mobile"]
        and current["mobile"] == row["recipient"]
    )


def _template_payload(row, config):
    return {
        "messaging_product": "whatsapp",
        "to": row["recipient"].removeprefix("+"),
        "type": "template",
        "template": {
            "name": config["WHATSAPP_ADVANCE_TEMPLATE"],
            "language": {"code": config["WHATSAPP_ADVANCE_TEMPLATE_LANGUAGE"]},
            "components": [
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": row["folio"]},
                        {"type": "text", "text": row["status"]},
                    ],
                },
                {
                    "type": "button",
                    "sub_type": "url",
                    "index": "0",
                    "parameters": [{"type": "text", "text": str(row["quote_id"])}],
                },
            ],
        },
    }


def _send(row):
    config = current_app.config
    payload = _template_payload(row, config)
    url = (
        "https://graph.facebook.com/v27.0/"
        + config["WHATSAPP_PHONE_NUMBER_ID"]
        + "/messages"
    )
    request = Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + config["WHATSAPP_ACCESS_TOKEN"],
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urlopen(request, timeout=10) as response:
        result = json.load(response)
    messages = result.get("messages")
    if not isinstance(messages, list) or not messages:
        raise ValueError("Meta no devolvió un identificador de mensaje")
    message_id = messages[0].get("id")
    if not isinstance(message_id, str) or not message_id:
        raise ValueError("Meta devolvió una respuesta sin identificador")
    return message_id


def _retry_delay(attempts):
    return timedelta(minutes=min(60, 2 ** min(attempts, 6)))


def _record_failure(row, error, *, retryable):
    stamp = datetime.now(UTC)
    retry = retryable and row["attempts"] < MAX_ATTEMPTS
    next_attempt = iso(stamp + _retry_delay(row["attempts"]))
    code = getattr(error, "code", None)
    message = (f"HTTP {code}" if isinstance(code, int) else type(error).__name__)[:200]
    with connection() as database:
        database.execute(
            """UPDATE whatsapp_advance_outbox SET state=?,next_attempt_at=?,
            lease_until=NULL,last_error=?,updated_at=?
            WHERE id=? AND state='sending'""",
            (
                "pending" if retry else "failed",
                next_attempt,
                message,
                iso(stamp),
                row["id"],
            ),
        )


def _send_one(row):
    with connection() as database:
        if not _recipient_enabled(database, row):
            database.execute(
                """UPDATE whatsapp_advance_outbox SET state='skipped',
                lease_until=NULL,last_error=?,updated_at=? WHERE id=?""",
                ("El vendedor desactivó avisos o cambió el móvil", iso(), row["id"]),
            )
            return False
    try:
        message_id = _send(row)
    except HTTPError as error:
        retryable = error.code in (408, 429) or error.code >= 500
        _record_failure(row, error, retryable=retryable)
        current_app.logger.warning(
            "WhatsApp avance rechazado por Cloud API, HTTP %s", error.code
        )
        return False
    except (OSError, URLError, ValueError, json.JSONDecodeError) as error:
        _record_failure(row, error, retryable=True)
        current_app.logger.warning("WhatsApp avance sin confirmación de Cloud API")
        return False
    with connection() as database:
        database.execute(
            """UPDATE whatsapp_advance_outbox SET state='sent',message_id=?,
            accepted_at=?,lease_until=NULL,last_error=NULL,updated_at=?
            WHERE id=? AND state='sending'""",
            (message_id, iso(), iso(), row["id"]),
        )
    return True


def deliver_pending_advances(sender=None):
    config = current_app.config
    if not config["WHATSAPP_ADVANCE_NOTIFICATIONS_ENABLED"]:
        return 0
    allowed_user_ids = config.get("WHATSAPP_ADVANCE_ALLOWED_USER_IDS", ())
    if not allowed_user_ids:
        current_app.logger.warning(
            "WhatsApp avances habilitado sin vendedores autorizados"
        )
        return 0
    if not all(
        config.get(key)
        for key in (
            "WHATSAPP_ACCESS_TOKEN",
            "WHATSAPP_PHONE_NUMBER_ID",
            "WHATSAPP_ADVANCE_TEMPLATE",
            "QUOTES_PUBLIC_BASE_URL",
        )
    ):
        current_app.logger.warning("WhatsApp avances no está configurado para enviar")
        return 0
    send_one = sender or _send_one
    delivered = 0
    for row in _claim_batch(allowed_user_ids=allowed_user_ids):
        try:
            delivered += bool(send_one(row))
        except Exception as error:
            _record_failure(row, error, retryable=False)
            current_app.logger.error(
                "Fallo interno al procesar aviso WhatsApp de avance",
                exc_info=True,
            )
    return delivered


def advance_delivery_report():
    with connection() as database:
        states = database.execute(
            "SELECT state,count(*) AS total FROM whatsapp_advance_outbox "
            "GROUP BY state ORDER BY state"
        ).fetchall()
        meta_statuses = database.execute(
            """SELECT COALESCE(meta_status,'sin_acuse') AS status,count(*) AS total
            FROM whatsapp_advance_outbox WHERE message_id IS NOT NULL
            GROUP BY meta_status ORDER BY status"""
        ).fetchall()
    return {
        "queue": {row["state"]: row["total"] for row in states},
        "meta_status": {row["status"]: row["total"] for row in meta_statuses},
    }

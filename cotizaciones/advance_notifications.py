"""Cola transaccional de hitos para avisos WhatsApp al vendedor."""

import hashlib
import json

from .db import iso
from .whatsapp import mobile


def enqueue_advance_notification(database, quote_id, event_key, event_type, status):
    quote = database.execute(
        """SELECT quotes.id,quotes.number,quotes.owner_id,users.phone,
        users.is_active,whatsapp_links.mobile,whatsapp_links.verified_at,
        whatsapp_links.notify_advances
        FROM quotes JOIN users ON users.id=quotes.owner_id
        JOIN whatsapp_links ON whatsapp_links.user_id=users.id
        WHERE quotes.id=?""",
        (quote_id,),
    ).fetchone()
    if (
        not quote
        or not quote["is_active"]
        or not quote["verified_at"]
        or not quote["notify_advances"]
        or mobile(quote["phone"]) != quote["mobile"]
    ):
        return False
    key = hashlib.sha256(f"{quote_id}:{event_key}".encode()).hexdigest()
    database.execute(
        """INSERT INTO whatsapp_advance_outbox(
        event_key,quote_id,user_id,recipient,folio,event_type,status,payload,
        state,attempts,next_attempt_at,created_at,updated_at
        ) VALUES(?,?,?,?,?,?,?,?, 'pending',0,?,?,?)
        ON CONFLICT(event_key) DO NOTHING""",
        (
            key,
            quote_id,
            quote["owner_id"],
            quote["mobile"],
            quote["number"],
            event_type,
            status,
            json.dumps(
                {"folio": quote["number"], "event": event_type, "status": status},
                ensure_ascii=False,
            ),
            iso(),
            iso(),
            iso(),
        ),
    )
    return True

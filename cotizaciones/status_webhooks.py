import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta
from urllib.request import Request, urlopen

from flask import current_app

from .db import connection, iso
from .integration import normalize_quote_status


def _canonical(payload):
    return json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    )


def enqueue_quote_status_event(database, quote_id, reason=None):
    quote = database.execute(
        """SELECT quotes.id,quotes.number,quotes.request_status,
            quotes.workflow_status,quotes.last_user_edit_at,
            integration_quote_requests.correlation_id
        FROM quotes JOIN integration_quote_requests
          ON integration_quote_requests.quote_id=quotes.id
        WHERE quotes.id=? AND integration_quote_requests.source=?""",
        (quote_id, "opportunities-portal"),
    ).fetchone()
    if quote is None:
        return False
    status = normalize_quote_status(
        quote["request_status"], quote["workflow_status"]
    )
    source_status = f"{quote['request_status']}/{quote['workflow_status']}"
    previous = database.execute(
        """SELECT payload FROM quote_status_webhook_outbox
        WHERE quote_id=? ORDER BY remote_version DESC LIMIT 1""",
        (quote_id,),
    ).fetchone()
    normalized_reason = " ".join(str(reason or "").split())[:1000] or None
    if previous:
        prior = json.loads(previous["payload"])
        if (
            prior.get("status") == status
            and prior.get("sourceStatus") == source_status
            and prior.get("reason") == normalized_reason
        ):
            return False
    version = database.execute(
        """SELECT COALESCE(MAX(remote_version),0)+1
        FROM quote_status_webhook_outbox WHERE quote_id=?""",
        (quote_id,),
    ).fetchone()[0]
    event_id = str(uuid.uuid4())
    created_at = iso()
    base_url = current_app.config.get("QUOTES_PUBLIC_BASE_URL", "").rstrip("/")
    payload = {
        "contractVersion": "1.0",
        "eventId": event_id,
        "eventType": "quote.status.changed",
        "internalId": quote["id"],
        "number": quote["number"],
        "correlationId": quote["correlation_id"],
        "status": status,
        "sourceStatus": source_status,
        "reason": normalized_reason,
        "changedAt": quote["last_user_edit_at"] or created_at,
        "version": version,
        "url": f"{base_url}/quote/{quote_id}" if base_url else None,
    }
    database.execute(
        """INSERT INTO quote_status_webhook_outbox(
        event_id,quote_id,remote_version,payload,next_attempt_at,created_at
        ) VALUES(?,?,?,?,?,?)""",
        (event_id, quote_id, version, _canonical(payload), created_at, created_at),
    )
    return True


def _http_sender(url, body, headers, timeout):
    request = Request(url, data=body, headers=headers, method="POST")
    with urlopen(request, timeout=timeout) as response:
        return response.status


def deliver_pending_status_events(sender=None):
    url = current_app.config.get("QUOTE_STATUS_WEBHOOK_URL", "").strip()
    secret = current_app.config.get("QUOTE_STATUS_WEBHOOK_SECRET", "")
    if not url or not secret:
        return 0
    sender = sender or _http_sender
    current = iso()
    with connection() as database:
        rows = database.execute(
            """SELECT * FROM quote_status_webhook_outbox
            WHERE delivered_at IS NULL AND next_attempt_at<=?
            ORDER BY id LIMIT 25""",
            (current,),
        ).fetchall()
    delivered = 0
    for row in rows:
        body = row["payload"].encode("utf-8")
        timestamp = str(int(datetime.now(UTC).timestamp()))
        signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        headers = {
            "Content-Type": "application/json",
            "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Signature": signature,
        }
        try:
            status = sender(url, body, headers, 10)
            if status < 200 or status >= 300:
                raise OSError(f"HTTP {status}")
            with connection() as database:
                database.execute(
                    """UPDATE quote_status_webhook_outbox
                    SET delivered_at=?,attempts=attempts+1,last_error=NULL
                    WHERE id=? AND delivered_at IS NULL""",
                    (iso(), row["id"]),
                )
            delivered += 1
        except Exception as error:
            attempts = row["attempts"] + 1
            delay = min(60, 2 ** min(attempts, 6))
            next_attempt = datetime.now(UTC) + timedelta(minutes=delay)
            with connection() as database:
                database.execute(
                    """UPDATE quote_status_webhook_outbox
                    SET attempts=?,next_attempt_at=?,last_error=?
                    WHERE id=? AND delivered_at IS NULL""",
                    (attempts, iso(next_attempt), str(error)[:1000], row["id"]),
                )
    return delivered

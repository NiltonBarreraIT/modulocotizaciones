"""Descarga una referencia de Meta solo para el turno que la solicitó."""

import base64
import hashlib
import io
import json
import re
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from flask import current_app
from PIL import Image
from werkzeug.datastructures import FileStorage

from . import whatsapp as wa
from .attachments import insert_attachment, store_attachment
from .db import connection


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url, limit):
    token = current_app.config["WHATSAPP_ACCESS_TOKEN"]
    request = Request(url, headers={"Authorization": "Bearer " + token})
    with build_opener(NoRedirect()).open(request, timeout=8) as response:
        data = response.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError
    return data


def download(media_id):
    if not isinstance(media_id, str) or not re.fullmatch(r"[0-9]{1,30}", media_id):
        raise ValueError
    phone = current_app.config["WHATSAPP_PHONE_NUMBER_ID"]
    url = f"https://graph.facebook.com/v27.0/{media_id}?phone_number_id={phone}"
    info = json.loads(fetch(url, 65536))
    target = urlsplit(info["url"])
    if target.scheme != "https" or target.netloc not in (
        "lookaside.fbsbx.com",
        "lookaside.facebook.com",
    ):
        raise ValueError
    kind = {"image/jpeg": "jpg", "image/png": "png"}[info["mime_type"]]
    data = fetch(info["url"], current_app.config["ATTACHMENT_MAX_BYTES"])
    digest = hashlib.sha256(data)
    if info.get("sha256") and info["sha256"] not in (
        digest.hexdigest(),
        base64.b64encode(digest.digest()).decode(),
    ):
        raise ValueError
    with Image.open(
        io.BytesIO(data), formats=["JPEG" if kind == "jpg" else "PNG"]
    ) as img:
        if img.width * img.height > 40000000:
            raise ValueError
        img.load()
    return {
        "key": kind,
        "label": "Foto adjunta",
        "content": base64.b64encode(data).decode(),
    }


def prepare(mid, message):
    if (
        message.get("type") != "image"
        or not current_app.config["WHATSAPP_ACCESS_TOKEN"]
    ):
        return None
    sender = message.get("from")
    if not isinstance(sender, str) or not re.fullmatch("569[0-9]{8}", sender):
        return None
    with connection() as db:
        if db.execute(
            "SELECT 1 FROM whatsapp_receipts WHERE message_hash=?", (mid,)
        ).fetchone():
            return None
        link = wa.sender_link(db, sender)
        if (
            not link
            or not link["verified_at"]
            or (current_app.config["WHATSAPP_PILOT_ONLY"] and not link["pilot"])
        ):
            return None
        row = db.execute(
            "SELECT context FROM whatsapp_chat WHERE user_id=? AND expires>?",
            (link["user_id"], int(time.time())),
        ).fetchone()
        state = json.loads(row[0]) if row else {}
        if state.get("field") != "photo" or not (
            link["can_create"] or (link["pilot"] and state.get("demo"))
        ):
            return None
    try:
        photo = download(message["image"]["id"])
    except (
        OSError,
        KeyError,
        TypeError,
        ValueError,
        AttributeError,
        Image.DecompressionBombError,
        SyntaxError,
    ):
        current_app.logger.warning("WhatsApp: foto no disponible o inválida")
        return None
    return (state["token"], state["revision"], photo)


def attach(db, qid, uid, photo):
    upload = FileStorage(
        stream=io.BytesIO(base64.b64decode(photo["content"])),
        filename="referencia-whatsapp." + photo["key"],
    )
    stored = store_attachment(
        upload, required=True, allowed_extensions={".jpg", ".png"}
    )
    db.pending_photo = stored
    insert_attachment(db, qid, uid, stored)

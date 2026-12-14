"""Borradores conversacionales. Los valores de catálogo se validan en cada turno."""

import json
import secrets
import time
from datetime import date

from flask import abort, current_app

from .commercial_service import snapshot_quote
from .constants import FIELDS
from .db import iso
from .deadlines import local_today
from .numbering import next_correlative, quote_number
from .quotes import quote_fingerprint, validate_quote_data

QUESTIONS = {
    "client": "¿Para qué cliente necesitas cotizar?",
    "opportunity": "¿Quieres asociar una oportunidad?",
    "contact": "¿Quién recibirá la propuesta?",
    "description": "¿Qué necesitas cotizar?",
    "kind": "¿Qué tipo de cotización necesitas?",
    "due": "¿Para cuándo necesitas la propuesta?",
}
LABELS = dict(
    client="Cliente",
    opportunity="Oportunidad",
    contact="Contacto",
    description="Requerimiento",
    kind="Tipo",
    due="Fecha límite",
)


def portfolio(db, uid, cid=None):
    """Mismo alcance para mostrar, validar y registrar un cliente."""
    email = current_app.config["WHATSAPP_PILOT_EMAIL"]
    sql = """SELECT DISTINCT c.id,c.name,c.tax_id
        FROM clients c JOIN client_sellers s ON s.client_id=c.id
        JOIN users v ON v.id=s.user_id AND v.is_active=1
        JOIN effective_user_roles vr ON vr.user_id=v.id AND vr.code='vendedor'
        WHERE c.active=1 AND (s.user_id=? OR EXISTS (
            SELECT 1 FROM whatsapp_links w JOIN users u ON u.id=w.user_id
            JOIN effective_user_roles r ON r.user_id=u.id
            WHERE w.user_id=? AND w.pilot=1 AND w.verified_at IS NOT NULL
            AND w.can_read=1 AND w.can_create=1 AND u.is_active=1
            AND r.code='superadmin' AND lower(trim(u.email))=? AND trim(u.email)<>''
        ))"""
    args = [uid, uid, email]
    if cid is not None:
        sql += " AND c.id=?"
        args.append(cid)
    return db.execute(sql + " ORDER BY c.name,c.id", args).fetchall()


def options(db, uid, profile, field, answers):
    cid = answers.get("client", {}).get("key")
    if profile:
        if field == "client":
            return {"1": "Banco Sur", "2": "Clínica Norte"}
        if field == "opportunity":
            op = str((100 if profile == "ana" else 200) + int(cid))
            return {"0": "Sin oportunidad", op: "OP-" + op}
        if field == "contact":
            return (
                {"1": "Camila Soto · Compras"}
                if cid == "1"
                else {"2": "José Vera · TI"}
            )
        if field == "kind":
            return {"1": "Comercial", "2": "Técnica", "3": "Referencial"}
    if field == "client":
        rows = portfolio(db, uid)
        return {
            str(r["id"]): r["name"] + (" · " + r["tax_id"] if r["tax_id"] else "")
            for r in rows
        }
    if field == "opportunity":
        rows = db.execute(
            """SELECT opportunity_id FROM whatsapp_opportunities
            WHERE seller_id=? AND client_id=? AND expires>? ORDER BY opportunity_id""",
            (uid, int(cid), int(time.time())),
        ).fetchall()
        return {"0": "Sin oportunidad", **{str(r[0]): f"OP-{r[0]}" for r in rows}}
    if field == "contact":
        rows = db.execute(
            """SELECT id,full_name,position,email FROM client_contacts
            WHERE client_id=? AND active=1 ORDER BY is_primary DESC,full_name""",
            (int(cid),),
        ).fetchall()
        return {
            str(r["id"]): " · ".join((r["full_name"], r["position"], r["email"]))
            for r in rows
            if len(r["full_name"].split()) >= 2 and r["position"].strip()
        }
    if field == "kind":
        rows = db.execute("""SELECT id,value FROM catalog_entries
            WHERE kind='tipo_cotizacion' AND active=1 ORDER BY value""").fetchall()
        return {str(r["id"]): r["value"] for r in rows}
    return {}


def answer(db, uid, profile, field, answers, value):
    value = value.strip()
    if field == "description":
        if not 1 <= len(value) <= 5000:
            raise ValueError(
                "Describe el requerimiento en un máximo de 5000 caracteres."
            )
        label = value
    elif field == "due":
        label = "Sin fecha límite"
        if value:
            try:
                chosen = date.fromisoformat(value)
            except ValueError:
                raise ValueError("Selecciona una fecha válida.") from None
            if chosen < local_today():
                raise ValueError(
                    "La fecha ya pasó. Selecciona hoy o una fecha posterior."
                )
            value = chosen.isoformat()
            label = chosen.strftime("%d-%m-%Y")
    else:
        label = options(db, uid, profile, field, answers).get(value)
        if not label:
            raise ValueError("La opción ya no está disponible. Selecciona otra.")
    return {"key": value, "label": label}


def invalidate(answers, field):
    answers.pop(field, None)
    if field == "client":
        answers.pop("opportunity", None)
        answers.pop("contact", None)


def refresh(db, uid, profile, answers):
    for field in QUESTIONS:
        if field not in answers:
            continue
        try:
            current = answer(db, uid, profile, field, answers, answers[field]["key"])
        except ValueError:
            current = None
        if current != answers[field]:
            invalidate(answers, field)
            return (
                "Cambió un dato de la solicitud. Vuelve a elegirlo antes de confirmar."
            )
    return ""


def register(db, user, token, answers):
    uid = user["id"]
    cid = int(answers["client"]["key"])
    op = int(answers["opportunity"]["key"]) or None
    contact = db.execute(
        """SELECT * FROM client_contacts WHERE id=? AND client_id=?
        AND active=1""",
        (int(answers["contact"]["key"]), cid),
    ).fetchone()
    clients = portfolio(db, uid, cid)
    client = clients[0] if clients else None
    if not client or not contact:
        abort(409)
    data = {key: "" for key, _, _ in FIELDS}
    data.update(
        solicitud=local_today().isoformat(),
        vendedor=user["display_name"],
        deteccion="WhatsApp",
        rfq=f"OP-{op}" if op else "",
        cliente=client["name"],
        descripcion=answers["description"]["key"],
        tipo_cotizacion=answers["kind"]["label"],
        client_contact_position=contact["position"],
    )
    validate_quote_data(data)
    serialized = json.dumps(data, ensure_ascii=False)
    stamp = iso()
    seq = next_correlative(db)
    number = quote_number("SOL", seq)
    qid = db.execute(
        """INSERT INTO quotes(number,owner_id,created_at,last_user_edit_at,
        data,fingerprint,request_status,due_date,client_id,client_contact_name,
        client_email,client_phone,client_contact_id,correlative,submission_key,
        request_submitted_at)
        VALUES(?,?,?,?,?,?,'pendiente_asignacion',?,?,?,?,?,?,?,?,?)""",
        (
            number,
            uid,
            stamp,
            stamp,
            serialized,
            quote_fingerprint(data),
            answers["due"]["key"] or None,
            cid,
            contact["full_name"],
            contact["email"],
            contact["phone"],
            contact["id"],
            seq,
            token,
            stamp,
        ),
    ).lastrowid
    db.execute(
        "INSERT INTO whatsapp_requests(quote_id,opportunity_id) VALUES(?,?)", (qid, op)
    )
    db.execute(
        """INSERT INTO audit(quote_id,user_id,action,at,before,after)
        VALUES(?,?,?,?,?,?)""",
        (qid, uid, "crear_solicitud_whatsapp", stamp, None, serialized),
    )
    snapshot_quote(db, qid, uid)
    return number


def process(db, user, profile, form):
    uid = user["id"]
    now = int(time.time())
    db.execute("DELETE FROM whatsapp_drafts WHERE expires<=?", (now,))
    action = form.get("action", "start")
    if action == "start":
        token = secrets.token_hex(16)
        db.execute(
            """INSERT INTO whatsapp_drafts
            (token,actor_id,link_id,profile,expires,payload) VALUES(?,?,?,?,?,?)""",
            (token, uid, None if profile else uid, profile, now + 1800, "{}"),
        )
    else:
        token = form.get("token", "")
    row = db.execute(
        """SELECT * FROM whatsapp_drafts
        WHERE token=? AND actor_id=? AND profile=?""",
        (token, uid, profile),
    ).fetchone()
    if not row:
        abort(410, "La conversación venció o fue cancelada. Inicia otra solicitud.")
    if row["result"]:
        return dict(result=row["result"])
    rev = row["revision"]
    answers = json.loads(row["payload"])
    previous = ""
    error = ""
    if action != "start":
        if form.get("revision") != str(rev):
            error = "El borrador cambió. Revisa la versión actual."
        elif action == "cancel":
            db.execute("DELETE FROM whatsapp_drafts WHERE token=?", (token,))
            return dict(result="cancel")
        else:
            error = refresh(db, uid, profile, answers)
            field = next((k for k in QUESTIONS if k not in answers), None)
            if not error:
                if action == "browse" and field in (
                    "client",
                    "contact",
                    "kind",
                    "opportunity",
                ):
                    # Se vuelve a presentar el catálogo sin registrar una respuesta.
                    pass
                elif action == "answer" and field:
                    try:
                        answers[field] = answer(
                            db, uid, profile, field, answers, form.get("value", "")
                        )
                    except ValueError as exc:
                        error = str(exc)
                elif action == "edit" and form.get("field") in answers:
                    previous = answers[form["field"]]["key"]
                    invalidate(answers, form["field"])
                elif action == "confirm" and not field:
                    result = (
                        "DEMO-" + token[:6].upper()
                        if profile
                        else register(db, user, token, answers)
                    )
                    db.execute(
                        """UPDATE whatsapp_drafts SET result=?,payload='{}'
                        WHERE token=?""",
                        (result, token),
                    )
                    return dict(result=result)
                else:
                    abort(400)
            rev += 1
            db.execute(
                "UPDATE whatsapp_drafts SET revision=?,payload=? WHERE token=?",
                (rev, json.dumps(answers), token),
            )
    field = next((k for k in QUESTIONS if k not in answers), None)
    return dict(
        previous=previous,
        token=token,
        revision=rev,
        answers=answers,
        field=field,
        choices=options(db, uid, profile, field, answers) if field else {},
        questions=QUESTIONS,
        labels=LABELS,
        error=error,
        today=local_today().isoformat(),
    )

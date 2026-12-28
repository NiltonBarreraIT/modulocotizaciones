"""Borradores conversacionales. Los valores de catálogo se validan en cada turno."""

import json
import re
import secrets
import time
from datetime import date

from flask import abort, current_app

from .commercial_service import (
    collaboration_options,
    parse_request_collaboration,
    save_request_collaboration,
    snapshot_quote,
)
from .constants import FIELDS
from .db import iso
from .deadlines import local_today
from .numbering import next_correlative, quote_number
from .quotes import quote_fingerprint, save_request_contact, validate_quote_data

QUESTIONS = {
    "client": "¿Para qué cliente necesitas cotizar?",
    "opportunity": "¿Quieres asociar una oportunidad?",
    "contact": "¿Con quién estás cotizando en la empresa del cliente?",
    "description": "¿Qué necesitas cotizar?",
    "kind": "¿Qué tipo de cotización necesitas?",
    "due": "¿Para cuándo necesitas la propuesta?",
    "business_shared": "¿Es un negocio compartido con otro vendedor?",
    "shared_user_id": "¿Con qué vendedor compartes el negocio?",
    "shared_percent": "¿Qué porcentaje corresponde al vendedor colaborador?",
    "technical_support_user_id": "¿Quién brindó apoyo técnico PM?",
}
LABELS = dict(
    photo="Foto de referencia",
    client="Cliente",
    opportunity="Oportunidad",
    contact="Contacto",
    description="Requerimiento",
    kind="Tipo",
    due="Fecha límite",
    business_shared="Negocio compartido",
    shared_user_id="Vendedor colaborador",
    shared_percent="Porcentaje compartido",
    technical_support_user_id="Apoyo técnico PM",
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
    if field == "business_shared":
        return {"no": "No", "yes": "Sí"}
    if field == "shared_user_id":
        if profile:
            return {"81": "Vendedor de prueba"}
        sellers, _ = collaboration_options(db, uid)
        return {str(row["id"]): row["display_name"] for row in sellers}
    if field == "technical_support_user_id":
        if profile:
            return {"0": "Sin apoyo técnico PM", "81": "Usuario de prueba"}
        _, users = collaboration_options(db, uid)
        return {
            "0": "Sin apoyo técnico PM",
            **{str(row["id"]): row["display_name"] for row in users},
        }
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


CONTACT_FIELDS = {
    "full_name": ("Nombre y apellido", "¿Cuál es el nombre y apellido del contacto?"),
    "position": ("Cargo", "¿Qué cargo tiene?"),
    "email": ("Correo", "¿Cuál es su correo electrónico?"),
    "phone": ("Teléfono", "¿Cuál es su teléfono? Escribe Omitir si no lo tienes."),
}


def steps(answers, chat):
    if not chat:
        fields = ["client", "opportunity", "contact", "description", "kind", "due"]
    else:
        fields = ["client", "kind", "due", "opportunity", "contact"]
        if answers.get("contact", {}).get("key") == "nuevo":
            fields.extend(CONTACT_FIELDS)
        fields += ["description", "photo"]
    fields.append("business_shared")
    if answers.get("business_shared", {}).get("key") == "yes":
        fields.extend(("shared_user_id", "shared_percent"))
    fields.append("technical_support_user_id")
    return fields


def manual_value(db, profile, answers, field, value):
    if field == "full_name" and (len(value.split()) < 2 or len(value) > 150):
        raise ValueError("Escribe nombre y apellido, hasta 150 caracteres.")
    if field == "position" and not 1 <= len(value) <= 150:
        raise ValueError("Escribe un cargo de hasta 150 caracteres.")
    if field == "email":
        value = value.lower()
        if len(value) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Escribe un correo válido, por ejemplo nombre@empresa.cl.")
        if (
            not profile
            and db.execute(
                """SELECT 1 FROM client_contacts
            WHERE client_id=? AND lower(email)=?""",
                (int(answers["client"]["key"]), value),
            ).fetchone()
        ):
            raise ValueError("Correo ya registrado. Escribe Contactos para elegirlo.")
    if field == "phone" and len(value) > 50:
        raise ValueError("El teléfono admite hasta 50 caracteres.")
    return {"key": value, "label": value or "Sin teléfono"}


def answer(db, uid, profile, field, answers, value, chat=False):
    value = value.strip()
    if field == "shared_percent":
        from werkzeug.datastructures import MultiDict

        if profile:
            if (
                not re.fullmatch(r"\d+(?:[.,]\d{1,2})?", value)
                or not 0 < float(value.replace(",", ".")) <= 100
            ):
                raise ValueError("Escribe un porcentaje entre 0 y 100.")
        else:
            parse_request_collaboration(
                MultiDict(
                    {
                        "business_shared": "yes",
                        "shared_user_id": answers["shared_user_id"]["key"],
                        "shared_percent": value,
                    }
                ),
                db,
                uid,
            )
        return {"key": value, "label": value + "%"}
    if chat and field in CONTACT_FIELDS:
        return manual_value(db, profile, answers, field, value)
    if chat and field == "contact" and value == "nuevo":
        return {"key": "nuevo", "label": "Nuevo contacto"}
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
    if field == "business_shared":
        answers.pop("shared_user_id", None)
        answers.pop("shared_percent", None)
        answers.pop("technical_support_user_id", None)
    if field in ("client", "contact"):
        for k in CONTACT_FIELDS:
            answers.pop(k, None)
    if field == "client":
        answers.pop("photo", None)
        answers.pop("opportunity", None)
        answers.pop("contact", None)


def refresh(db, uid, profile, answers, chat=False):
    for field in steps(answers, chat):
        if field == "photo" or field not in answers:
            continue
        try:
            current = answer(
                db, uid, profile, field, answers, answers[field]["key"], chat
            )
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
    if answers["contact"]["key"] == "nuevo":
        contact = {k: answers[k]["key"] for k in CONTACT_FIELDS}
        contact["id"] = None
    else:
        contact = db.execute(
            """SELECT * FROM client_contacts WHERE id=? AND client_id=?
            AND active=1""",
            (int(answers["contact"]["key"]), cid),
        ).fetchone()
    clients = portfolio(db, uid, cid)
    client = clients[0] if clients else None
    if not client or not contact:
        abort(409)
    from werkzeug.datastructures import MultiDict

    collaboration = parse_request_collaboration(
        MultiDict(
            {
                "business_shared": answers["business_shared"]["key"],
                "shared_user_id": answers.get("shared_user_id", {}).get("key", ""),
                "shared_percent": answers.get("shared_percent", {}).get("key", ""),
                "technical_support_user_id": (
                    ""
                    if answers["technical_support_user_id"]["key"] == "0"
                    else answers["technical_support_user_id"]["key"]
                ),
            }
        ),
        db,
        uid,
    )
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
    contact_id = save_request_contact(db, cid, contact, stamp)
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
            contact_id,
            seq,
            token,
            stamp,
        ),
    ).lastrowid
    save_request_collaboration(db, qid, collaboration, stamp)
    db.execute(
        """UPDATE quotes SET target_estimator_id=(
            SELECT ce.user_id FROM client_estimators ce
            JOIN users u ON u.id=ce.user_id
            JOIN quote_estimators qe ON qe.user_id=ce.user_id
            WHERE ce.client_id=? AND ce.is_primary=1 AND u.is_active=1
        ) WHERE id=?""",
        (cid, qid),
    )
    db.execute(
        "INSERT INTO whatsapp_requests(quote_id,opportunity_id) VALUES(?,?)", (qid, op)
    )
    db.execute(
        """INSERT INTO audit(quote_id,user_id,action,at,before,after)
        VALUES(?,?,?,?,?,?)""",
        (qid, uid, "crear_solicitud_whatsapp", stamp, None, serialized),
    )
    if answers.get("photo", {}).get("content"):
        from .whatsapp_photo import attach

        attach(db, qid, uid, answers["photo"])
    snapshot_quote(db, qid, uid)
    return number


def process(db, user, profile, form, *, chat=False):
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
            error = refresh(db, uid, profile, answers, chat)
            field = next((k for k in steps(answers, chat) if k not in answers), None)
            if not error:
                if action == "browse" and (
                    chat
                    or field
                    in (
                        "client",
                        "contact",
                        "kind",
                        "opportunity",
                    )
                ):
                    # Se vuelve a presentar el catálogo sin registrar una respuesta.
                    pass
                elif chat and field == "photo" and action == "photo":
                    answers[field] = form["photo"]
                elif action == "confirm" and field == "photo":
                    pass
                elif action == "answer" and field:
                    try:
                        answers[field] = answer(
                            db,
                            uid,
                            profile,
                            field,
                            answers,
                            form.get("value", ""),
                            chat,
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
            if chat and "client" in answers and "opportunity" not in answers:
                available = options(db, uid, profile, "opportunity", answers)
                if len(available) == 1:
                    answers["opportunity"] = {"key": "0", "label": available["0"]}
            rev += 1
            db.execute(
                "UPDATE whatsapp_drafts SET revision=?,payload=? WHERE token=?",
                (rev, json.dumps(answers), token),
            )
    field = next((k for k in steps(answers, chat) if k not in answers), None)
    return dict(
        fields=steps(answers, chat),
        has_opportunities=bool(
            chat
            and not field
            and len(options(db, uid, profile, "opportunity", answers)) > 1
        ),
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

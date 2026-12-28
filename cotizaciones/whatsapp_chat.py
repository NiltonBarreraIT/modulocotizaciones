"""Conversación de texto de WhatsApp. Se ejecuta dentro de la transacción de entrada."""

import json
import re
import time
from datetime import datetime, timedelta

from . import whatsapp as wa
from . import whatsapp_queries as queries
from . import whatsapp_requests as drafts
from .deadlines import local_today


def menu(user, link):
    lines = [f"👋 Hola, {user['display_name']}. Soy el asistente de ITS.\n"]
    if link["can_create"]:
        lines.append("1. 📝 Nueva solicitud real")
    if link["can_read"]:
        lines.extend(
            [
                "2. 🔎 Consultar folio",
                "3. ⏳ Pendientes",
                "4. 🟢 Cotizaciones listas",
                "5. 🏢 Buscar cliente",
            ]
        )
        if link["pilot"]:
            lines.append("6. 👤 Buscar por vendedor")
    if link["pilot"]:
        lines.append("7. 🧪 Simular solicitud")
    lines.append("\nResponde con el número o escribe Menú.")
    if link["can_read"]:
        lines.append("💡 También puedes escribir «Cómo va mi cotización 4018».")
    return "\n".join(lines)


def admin_rows(db):
    return db.execute("""SELECT number,request_status,workflow_status,last_user_edit_at,
        COALESCE(NULLIF(request_submitted_at,''),created_at) AS submitted,
        json_extract(data,'$.cliente') AS client,
        json_extract(data,'$.vendedor') AS seller
        FROM quotes ORDER BY last_user_edit_at DESC,id DESC""").fetchall()


def search(db, link, text, state):
    key = queries.clean(text)
    page = 0
    if key == "siguiente" and state.get("query"):
        text = state["query"]
        page = state["page"] + 1
    state.clear()
    key = queries.clean(text)
    admin = link["pilot"]
    if key.startswith("vendedor ") and not admin:
        return "La búsqueda por vendedor es exclusiva del administrador piloto."
    rows = admin_rows(db) if admin else queries.seller_rows(db, link["user_id"])
    legacy = re.search(r"\bits leg (\d+)\b", key)
    if admin and legacy:
        rows = [r for r in rows if queries.clean(r["number"]) == legacy[0]]
        result, more = queries.reply(rows, "todas", page)
    elif key.startswith("vendedor "):
        rows = [r for r in rows if key[9:] in queries.clean(r["seller"] or "")]
        result, more = queries.reply(rows, "todas", page)
    elif admin and key.startswith("cliente "):
        target = key[8:]
        clients = db.execute("SELECT name FROM clients ORDER BY name").fetchall()
        names = [r["name"] for r in clients if target in queries.clean(r["name"])]
        rows = [r for r in rows if target in queries.clean(r["client"] or "")]
        result, more = queries.reply(rows, "todas", page)
        if names and page == 0:
            result = "Clientes: " + ", ".join(names[:6]) + "\n" + result
    else:
        result, more = queries.reply(rows, text, page)
    if more:
        state.update(query=text, page=page)
        result += "\nEscribe Siguiente para ver más."
    return result


def client_choices(state, choices):
    state["options"] = {}
    if not choices:
        return "No hay clientes activos en tu cartera. Escribe Cancelar."
    term = state.get("filter", "")
    compact = term.replace(" ", "")
    items = [
        (cid, label)
        for cid, label in choices.items()
        if compact in queries.clean(label).replace(" ", "")
    ]
    if not items:
        return (
            "Sin coincidencias. Escribe otro nombre o RUT, o Lista para ver la cartera."
        )
    offset = state.get("offset", 0)
    if offset >= len(items):
        offset = 0
    state["offset"] = offset
    lines = []
    for index, (cid, label) in enumerate(items[offset : offset + 7], 1):
        state["options"][str(index)] = [cid, label]
        lines.append(f"{index}. {label[:240]}")
    if term and len(items) == 1:
        state["candidate"] = list(items[0])
        return f"¿Confirmas este cliente?\n{items[0][1]}\nResponde Sí o No."
    lines.append("Elige un número o escribe parte del nombre o RUT.")
    if offset + 7 < len(items):
        lines.append("Siguiente para ver más.")
    if offset:
        lines.append("Anterior para volver.")
    if term:
        lines.append("Lista para volver a la cartera.")
    return "\n".join(lines)


def show_step(state, result, user):
    if "result" in result:
        state.clear()
        number = result["result"]
        if number == "cancel":
            return "Solicitud cancelada. Escribe Menú para continuar."
        if number.startswith("DEMO-"):
            return f"Simulación completada: {number}. No se creó una solicitud real."
        return f"✅ Solicitud {number} registrada.\n🟡 Pendiente de asignación."
    state.update(
        token=result["token"], revision=str(result["revision"]), field=result["field"]
    )
    field = result["field"]
    lines = ["🧪 Simulación" if state.get("demo") else "📝 Solicitud real"]
    if result["error"]:
        lines.append("⚠️ " + result["error"])
    choices = result["choices"]
    if not field:
        lines.extend(
            [
                "📋 Revisa tu solicitud",
                f"Vendedor: {user['display_name']}",
                f"Fecha de solicitud: {local_today():%d-%m-%Y}",
            ]
        )
        state["fields"] = [
            k
            for k in result["fields"]
            if k != "opportunity"
            or result["answers"][k]["key"] != "0"
            or result["has_opportunities"]
        ]
        for i, k in enumerate(state["fields"], 1):
            label = (
                drafts.LABELS[k] if k in drafts.LABELS else drafts.CONTACT_FIELDS[k][0]
            )
            lines.append(f"{i}. {label}: {result['answers'][k]['label']}")
        if not state.get("demo") and result["answers"]["contact"]["key"] == "nuevo":
            lines.append("El nuevo contacto se guardará en la ficha del cliente.")
        lines.append("Escribe CONFIRMAR, EDITAR seguido del número o CANCELAR.")
    else:
        if field == "photo":
            lines.append("¿Quieres adjuntar una foto de referencia? 📷")
            lines.append(
                "Envía la imagen ahora o escribe SALTAR para continuar sin foto."
            )
            return "\n".join(lines)
        if field in drafts.CONTACT_FIELDS:
            lines.extend(
                [drafts.CONTACT_FIELDS[field][1], "Escribe Contactos para volver."]
            )
            return "\n".join(lines)
        if field == "contact":
            choices = {"nuevo": "Ingresar un contacto nuevo", **choices}
        section = {
            "client": "1/3 · Datos de la solicitud",
            "kind": "1/3 · Datos de la solicitud",
            "due": "1/3 · Datos de la solicitud",
            "contact": "2/3 · Persona de contacto",
            "description": "3/3 · Requerimiento",
        }
        if field in section:
            lines.append(section[field])
        if field == "kind" and "client" in result["answers"]:
            lines.append(result["answers"]["client"]["label"])
        lines.append(drafts.QUESTIONS[field])
        if field == "client":
            lines.append(client_choices(state, choices))
        elif field == "description":
            lines.append(
                "Indica productos, cantidades y características (máx. 1500 caracteres)."
            )
        elif field == "shared_percent":
            lines.append("Escribe el porcentaje, por ejemplo 50 o 50,5.")
            return "\n".join(lines)
        elif field == "due":
            lines.append(
                "Fecha límite opcional. Escribe DD-MM-AAAA, hoy, mañana o Sin fecha."
            )
        elif not choices:
            lines.append("Sin opciones. Escribe Cancelar y revisa el portal.")
        else:
            offset = state.get("offset", 0)
            items = list(choices.items())
            if offset >= len(items):
                offset = 0
            state["offset"] = offset
            state["options"] = dict(items[offset : offset + 7])
            for k, v in state["options"].items():
                lines.append(f"{k} · {v[:200]}")
            lines.append(
                "Responde con el número o escribe Nuevo."
                if field == "contact"
                else "Responde con la clave de la opción."
            )
            if offset + 7 < len(items):
                lines.append("Siguiente para ver más.")
            if offset:
                lines.append("Anterior para volver.")
    return "\n".join(lines)


def draft_turn(db, user, state, text, photo=None):
    key = queries.clean(text)
    form = {"action": "start"}
    if "token" in state:
        form.update(token=state["token"], revision=state["revision"])
        field = state["field"]
        if key == "cancelar":
            form["action"] = "cancel"
        elif field == "photo":
            if photo:
                form.update(action="photo", photo=photo)
            elif key in ("saltar", "omitir", "sin foto"):
                form.update(action="photo", photo={"key": "", "label": "Sin foto"})
            else:
                return (
                    "Envía una foto de referencia o escribe SALTAR antes de confirmar."
                )
        elif not state.get("guided"):
            form.update(action="browse")
        elif field in drafts.CONTACT_FIELDS and key == "contactos":
            form.update(action="edit", field="contact")
        elif field in drafts.CONTACT_FIELDS:
            form.update(
                action="answer",
                value="" if field == "phone" and key == "omitir" else text,
            )
        elif field == "client":
            candidate = state.pop("candidate", None)
            selected = state.get("options", {}).get(text)
            if candidate and key in ("si", "confirmar"):
                cid, label = candidate
                current = drafts.options(
                    db, user["id"], "ana" if state.get("demo") else "", "client", {}
                )
                state.pop("filter", None)
                state.pop("offset", None)
                if current.get(cid) == label:
                    form.update(action="answer", value=cid)
                else:
                    form.update(action="browse")
            elif isinstance(selected, list):
                state["candidate"] = selected
                return f"¿Confirmas este cliente?\n{selected[1]}\nResponde Sí o No."
            else:
                if key in ("siguiente", "anterior"):
                    state["offset"] = max(
                        0, state.get("offset", 0) + (7 if key == "siguiente" else -7)
                    )
                else:
                    state["offset"] = 0
                    state["filter"] = "" if key in ("no", "lista", "clientes") else key
                form.update(action="browse")
        elif (
            key.startswith("editar ")
            and not field
            and key[7:]
            in [str(i + 1) for i in range(len(state.get("fields", drafts.QUESTIONS)))]
        ):
            form.update(
                action="edit",
                field=state.get("fields", list(drafts.QUESTIONS))[int(key[7:]) - 1],
            )
        elif not field:
            if key != "confirmar":
                return "Escribe CONFIRMAR, EDITAR seguido del número o CANCELAR."
            form["action"] = "confirm"
        elif field not in ("description", "due", "shared_percent") and key in (
            "siguiente",
            "anterior",
        ):
            state["offset"] = max(
                0, state.get("offset", 0) + (7 if key == "siguiente" else -7)
            )
            form.update(action="browse")
        else:
            if field == "contact" and key == "nuevo":
                text = "nuevo"
            if field == "due":
                if key in ("hoy", "manana"):
                    text = (
                        local_today() + timedelta(days=int(key == "manana"))
                    ).isoformat()
                elif key in ("omitir", "sin fecha", "no"):
                    text = ""
                elif re.fullmatch(r"\d{1,2}[-/]\d{1,2}[-/]\d{4}", text):
                    try:
                        text = (
                            datetime.strptime(text.replace("/", "-"), "%d-%m-%Y")
                            .date()
                            .isoformat()
                        )
                    except ValueError:
                        return "Fecha inválida. Escribe DD-MM-AAAA o Sin fecha."
            if field == "description" and len(text) > 1500:
                return "Reduce el requerimiento a 1500 caracteres."
            if field == "business_shared" and key in ("si", "sí", "no"):
                text = "yes" if key in ("si", "sí") else "no"
            if field == "technical_support_user_id" and key in (
                "ninguno",
                "no",
                "omitir",
            ):
                text = "0"
            if field not in (
                "description",
                "due",
                "shared_percent",
            ) and text not in state.get("options", {}):
                return "Elige un número de la lista o escribe Cancelar."
            form.update(
                action="answer",
                value="" if field == "due" and key == "sin fecha" else text,
            )
            state.pop("offset", None)
    state["guided"] = True
    result = drafts.process(
        db, user, "ana" if state.get("demo") else "", form, chat=True
    )
    return show_step(state, result, user)


def respond(db, link, text, state, photo=None):
    uid = link["user_id"]
    user = db.execute(
        """SELECT id,COALESCE(NULLIF(trim(first_name || ' ' || last_name),''),
        username) AS display_name FROM users WHERE id=?""",
        (uid,),
    ).fetchone()
    key = queries.clean(text)
    if "token" in state:
        if not (link["can_create"] or (link["pilot"] and state.get("demo"))):
            state.clear()
            return "Permiso de creación desactivado."
        draft = db.execute(
            "SELECT expires FROM whatsapp_drafts WHERE token=?", (state["token"],)
        ).fetchone()
        if not draft or draft[0] <= time.time():
            state.clear()
            return "El borrador venció. Escribe Menú."
        if key in ("menu", "hola", "ayuda"):
            return "Solicitud en curso. Responde al último paso o escribe Cancelar."
        return draft_turn(db, user, state, text, photo)
    if key in ("hola", "menu", "ayuda", "cancelar", "inicio"):
        state.clear()
        return menu(user, link)
    if state.get("ask") == "2" and link["can_read"] and key.isdigit():
        return search(db, link, text, state)
    if key in ("1", "nueva solicitud", "7"):
        demo = key == "7"
        if not (link["pilot"] if demo else link["can_create"]):
            return "Opción no habilitada."
        state.clear()
        state["demo"] = demo
        return draft_turn(db, user, state, text, photo)
    if not link["can_read"]:
        return menu(user, link)
    if key in ("2", "5", "6"):
        if key == "6" and not link["pilot"]:
            return "Opción no habilitada."
        state.clear()
        state["ask"] = key
        return {
            "2": "Escribe el número o el folio, por ejemplo 4018 o ITS-SOL-004018.",
            "5": "Escribe el nombre del cliente.",
            "6": "Escribe el nombre del vendedor.",
        }[key]
    ask = state.pop("ask", None)
    if ask:
        text = {"2": "", "5": "Cliente ", "6": "Vendedor "}[ask] + text
    else:
        text = {"3": "Mis pendientes", "4": "Cotizaciones listas"}.get(key, text)
    return search(db, link, text, state)


def incoming(db, link, text, *, image=False, photo=None):
    uid = link["user_id"]
    if not link["verified_at"]:
        code = wa.issue_in_transaction(db, link["mobile"])
        if not code:
            return "Ya se emitió un código. Revisa Mi WhatsApp en el portal ITS."
        return (
            f"Tu código ITS es {code}. Ingrésalo en Mi WhatsApp del portal. "
            "Vence en 10 minutos. No lo compartas."
        )
    row = db.execute(
        "SELECT context FROM whatsapp_chat WHERE user_id=? AND expires>?",
        (uid, int(time.time())),
    ).fetchone()
    state = json.loads(row[0]) if row else {}
    if image:
        if state.get("field") != "photo":
            return "No adjunté la imagen. Envíala cuando te pida la foto de referencia."
        if not photo or photo[:2] != (state["token"], state["revision"]):
            return "No pude cargar la foto. Reenvía un JPG o PNG o escribe SALTAR."
    result = respond(db, link, text, state, photo[2] if photo else None)
    db.execute(
        """INSERT INTO whatsapp_chat(user_id,context,expires) VALUES(?,?,?)
        ON CONFLICT(user_id) DO UPDATE SET context=excluded.context,
        expires=excluded.expires""",
        (uid, json.dumps(state), int(time.time()) + 1800),
    )
    wa.event(db, uid, "pilot_chat" if link["pilot"] else "seller_chat")
    return result

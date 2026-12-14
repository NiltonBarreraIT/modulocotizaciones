"""Consultas de solo lectura compartidas por el simulador y el futuro canal."""

import re
import unicodedata
from datetime import datetime, timedelta

from .constants import REQUEST_STATUS_LABELS
from .db import iso, now
from .deadlines import local_today
from .formatting import format_local_datetime

LABELS = {
    **REQUEST_STATUS_LABELS,
    "cancelada": "Cancelada",
    "rechazada": "Rechazada",
    "enviada": "Emitida",
}
STATUS_ICONS = {
    "registrada": "🟡",
    "pendiente_asignacion": "🟡",
    "en_cotizacion": "🔵",
    "en_correccion": "🔵",
    "requiere_informacion": "🔴",
    "entregada": "🟢",
    "enviada": "🟢",
    "cancelada": "⛔",
    "rechazada": "⛔",
}
PENDING = {
    "registrada",
    "pendiente_asignacion",
    "en_cotizacion",
    "en_correccion",
    "requiere_informacion",
}
PAGE = 5
EMPTY = "No encontré solicitudes tuyas que coincidan. Revisa el folio o el cliente."
HELP = "Prueba con «Mis pendientes», «Cliente Banco Sur» o «Cotización 4018»."


def clean(value):
    text = unicodedata.normalize("NFD", value.lower())
    return " ".join(
        re.findall(
            r"[a-z0-9]+", "".join(c for c in text if not unicodedata.combining(c))
        )
    )


def seller_rows(db, uid):
    return db.execute(
        """SELECT number,request_status,workflow_status,last_user_edit_at,
        COALESCE(NULLIF(request_submitted_at,''),created_at) AS submitted,
        json_extract(data,'$.cliente') AS client
        FROM quotes WHERE owner_id=? AND number NOT LIKE ?
        AND request_status <> 'borrador_solicitud'
        ORDER BY last_user_edit_at DESC,id DESC""",
        (uid, "ITS-LEG-%"),
    ).fetchall()


def status(row):
    if row["workflow_status"] == "rechazada":
        return "rechazada"
    if row["request_status"] == "cancelada":
        return "cancelada"
    if row["workflow_status"] == "enviada":
        return "enviada"
    return row["request_status"]


def demo_rows(profile):
    examples = {
        "ana": [
            (458, "Banco Sur", "en_cotizacion", 0),
            (457, "Clínica Norte", "requiere_informacion", 1),
            (444, "Banco Sur", "entregada", 9),
        ],
        "leo": [
            (462, "Banco Sur", "pendiente_asignacion", 0),
            (442, "Clínica Norte", "enviada", 10),
        ],
    }
    rows = []
    for number, client, state, days in examples[profile]:
        stamp = iso(now() - timedelta(days=days))
        rows.append(
            dict(
                number=f"ITS-SOL-{number:06d}",
                client=client,
                submitted=stamp,
                last_user_edit_at=stamp,
                request_status="entregada" if state == "enviada" else state,
                workflow_status="enviada" if state == "enviada" else "",
            )
        )
    return rows


def reply(rows, message, page=0):
    text = clean(message)
    folio = re.search(r"\b(?:its )?(sol|cot) (\d{1,10})\b", text)
    short = re.fullmatch(r"(\d{1,10})", text) or re.search(
        r"\b(?:cotizacion|solicitud|folio|pedido|estado)"
        r"(?: (?:numero|n|no|nro|num))? (\d{1,10})\b",
        text,
    )
    if folio:
        number = f"ITS-{folio[1].upper()}-{int(folio[2]):06d}"
        matches = [r for r in rows if r["number"] == number]
    elif short:
        suffix = f"{int(short[1]):06d}"
        numbers = {f"ITS-SOL-{suffix}", f"ITS-COT-{suffix}"}
        matches = [r for r in rows if r["number"] in numbers]
        if len(matches) > 1:
            options = " o ".join(sorted(r["number"] for r in matches))
            return f"Hay dos coincidencias. ¿Cuál quieres consultar? {options}", False
    else:
        if re.search(r"\b(its|folio|sol|cot)\b", text):
            return (
                "Escribe el número o el folio, por ejemplo 458 o ITS-SOL-000458.",
                False,
            )
        matches = list(rows)
        week = "esta semana" in text
        states = None
        if "pendiente de asignacion" in text or "pendientes de asignacion" in text:
            states = {"pendiente_asignacion"}
        elif "pendiente" in text:
            states = PENDING
        elif "lista" in text:
            states = {"entregada", "enviada"}
        elif "observacion" in text or "informacion" in text:
            states = {"requiere_informacion"}
        else:
            for key, label in LABELS.items():
                if re.search(r"\b" + clean(label) + r"s?\b", text):
                    states = {key}
                    break
        clients = {clean(str(r["client"])) for r in rows if r["client"]}
        named = [c for c in clients if c and f" {c} " in f" {text} "]
        query = re.search(r"\bcliente (.+)", text)
        if named:
            client = max(named, key=len)
            matches = [r for r in matches if clean(str(r["client"])) == client]
        elif query:
            matches = [r for r in matches if query[1] in clean(str(r["client"]))]
        elif re.search(r"\b(?:para|del|de) .+", text.replace("de asignacion", "")):
            return EMPTY, False
        elif (
            not states
            and not week
            and text not in ("mis solicitudes", "mis cotizaciones", "todas")
        ):
            return HELP, False
        if states:
            matches = [r for r in matches if status(r) in states]
        if week:
            today = local_today()
            start = today - timedelta(days=today.weekday())
            matches = [
                r
                for r in matches
                if start <= local_today(datetime.fromisoformat(r["submitted"])) <= today
            ]
    offset = page * PAGE
    if not matches[offset : offset + PAGE]:
        return EMPTY, False
    lines = []
    if len(matches) > 1:
        lines.append(
            f"📋 Solicitudes {offset + 1}–{min(offset + PAGE, len(matches))} "
            f"de {len(matches)}"
        )
    for r in matches[offset : offset + PAGE]:
        code = status(r)
        label = LABELS.get(code, "Consulta el estado en el portal")
        icon = STATUS_ICONS.get(code, "⚪")
        updated = format_local_datetime(r["last_user_edit_at"])
        lines.append(
            f"{icon} {label}\n📄 {r['number']}\n"
            f"🏢 {r['client'] or 'Sin cliente'}\n🕒 Actualización · {updated}"
        )
        if len(matches) == 1 and code == "pendiente_asignacion":
            lines.append("Falta asignar a la persona que preparará tu cotización.")
        elif len(matches) == 1 and code == "requiere_informacion":
            lines.append("Revisa en el portal qué información falta para continuar.")
    return "\n\n".join(lines), offset + PAGE < len(matches)

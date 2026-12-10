import json
from datetime import UTC, datetime

MILESTONE_LABELS = {
    "received": "Solicitud ingresada",
    "taken": "Solicitud tomada",
    "general": "Última modificación de Datos generales",
    "detail": "Último guardado del detalle",
    "review": "Oferta enviada a revisión",
    "delivered": "Oferta entregada al vendedor",
}

AUDIT_MILESTONES = {
    "crear_solicitud": "received",
    "tomar_solicitud": "taken",
    "editar_datos_comerciales": "general",
    "editar_comercial": "detail",
    "entregar_oferta": "delivered",
}

LEGACY_COMMERCIAL_FIELDS = (
    "deteccion",
    "levantamiento",
    "propuesta",
    "fabrica",
    "area",
    "rfq",
)

DURATION_STEPS = (
    ("received", "taken", "Espera hasta tomar la solicitud"),
    ("taken", "detail", "Desde la toma hasta el primer guardado del detalle"),
    ("taken", "review", "Desde la toma hasta enviar a revisión"),
    ("review", "delivered", "Desde revisión hasta entrega"),
)
REVIEW_RESET_ACTIONS = {
    "editar",
    "editar_solicitud",
    "editar_datos_comerciales",
    "guardar_datos_comerciales",
    "editar_comercial",
    "solicitar_correccion",
}


def _timestamp(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def _elapsed_label(seconds):
    minutes = int(seconds // 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} h {minutes} min" if minutes else f"{hours} h"
    return f"{minutes} min" if minutes else "Menos de 1 min"


def build_quote_timeline(rows, request_status, workflow_status):
    """Summarize the current workflow from audit rows ordered by time and ID."""
    events = {}
    first_detail = None
    assignment = None
    reassignments = []
    unrecorded = {"received"}
    legacy_edit = False
    imported = False
    for position, row in enumerate(rows):
        action = row["action"]
        if action == "retirar_solicitud":
            events.clear()
            first_detail = None
            assignment = None
            reassignments.clear()
            unrecorded.intersection_update({"received"})
            legacy_edit = False
            continue
        legacy_edit |= action == "editar"
        imported |= action == "importar"
        if action in {"tomar_solicitud", "reasignar_solicitud"}:
            before = json.loads(row["before"] or "{}")
            after = json.loads(row["after"] or "{}")
            if action == "reasignar_solicitud":
                if (
                    "estimator" in after
                    and before.get("estimator") == after["estimator"]
                ):
                    continue
                reassignments.append(position)
            assignment = {
                "action": action,
                "estimator": after.get("estimator"),
                "at": row["at"] if _timestamp(row["at"]) else None,
                "actor": row["username"],
            }
        resets_review = action in REVIEW_RESET_ACTIONS
        milestone = AUDIT_MILESTONES.get(action)
        if action == "reasignar_solicitud" and after.get("estimator"):
            milestone = "taken"
        if action == "enviar_solicitud":
            events.pop("received", None)
            milestone = "received"
        if action == "editar":
            before = json.loads(row["before"] or "{}")
            after = json.loads(row["after"] or "{}")
            if any(
                before.get(key, "") != after.get(key, "")
                for key in LEGACY_COMMERCIAL_FIELDS
            ):
                milestone = "general"
        if action == "flujo":
            status = json.loads(row["after"] or "{}").get("workflow_status")
            resets_review = status == "borrador"
            milestone = {"en_revision": "review", "enviada": "delivered"}.get(status)
        if resets_review:
            events.pop("review", None)
            events.pop("delivered", None)
            unrecorded.difference_update(("review", "delivered"))
        if milestone:
            timestamp = _timestamp(row["at"])
            if timestamp is None:
                unrecorded.add(milestone)
            else:
                entry = (position, row, timestamp)
                if milestone == "detail" and first_detail is None:
                    first_detail = entry
                if milestone in {"general", "detail", "review", "delivered"}:
                    events[milestone] = entry
                else:
                    events.setdefault(milestone, entry)

    if imported:
        unrecorded.update(MILESTONE_LABELS)
    if request_status not in {"registrada", "pendiente_asignacion"}:
        unrecorded.add("taken")
    if legacy_edit:
        unrecorded.add("general")
    if workflow_status in {"en_revision", "aprobada", "rechazada", "enviada"}:
        unrecorded.update(("detail", "review"))
    else:
        events.pop("review", None)
        unrecorded.discard("review")
    if request_status == "entregada" or workflow_status == "enviada":
        unrecorded.update(("detail", "delivered"))
    else:
        events.pop("delivered", None)
        unrecorded.discard("delivered")

    milestones = []
    for key, label in MILESTONE_LABELS.items():
        row = events[key][1] if key in events else None
        milestones.append(
            {
                "key": key,
                "label": label,
                "at": row["at"] if row else None,
                "action": row["action"] if row else None,
                "estimator": json.loads(row["after"] or "{}").get("estimator")
                if row and row["action"] == "reasignar_solicitud"
                else None,
                "actor": (row["username"] or "Responsable sin registro")
                if row
                else None,
                "status": "Sin registro" if key in unrecorded else "Pendiente",
            }
        )

    durations = []
    for start, end, label in DURATION_STEPS:
        if start not in events or end not in events:
            continue
        start_position, first, start_time = events[start]
        end_position, last, end_time = first_detail if end == "detail" else events[end]
        seconds = (end_time - start_time).total_seconds()
        if seconds < 0 or end_position <= start_position:
            continue
        same_estimator = (
            start == "taken"
            and first["user_id"] is not None
            and first["user_id"] == last["user_id"]
            and not any(
                start_position < point < end_position for point in reassignments
            )
        )
        durations.append(
            {
                "milestone": end,
                "label": label,
                "elapsed": _elapsed_label(seconds),
                "actor": first["username"] if same_estimator else None,
                "case_only": start == "taken" and not same_estimator,
            }
        )

    return milestones, durations, assignment

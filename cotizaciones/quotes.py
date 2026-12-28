import hashlib
import json
import re
import secrets
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)

from .advance_notifications import enqueue_advance_notification
from .application_sheets import CATALOG, CONTROL_MAP
from .attachments import (
    insert_attachment,
    remove_attachment,
    store_attachments,
)
from .auth import current_user, login_required
from .catalog_service import active_catalog_options, validate_catalog_selections
from .commercial_service import (
    collaboration_options,
    format_amount,
    get_commercial,
    get_items,
    parse_request_collaboration,
    save_request_collaboration,
    snapshot_quote,
)
from .constants import (
    FIELDS,
    INITIAL_STATUSES,
    REQUEST_STATUS_LABELS,
    SELLER_COMMERCIAL_STATUSES,
    STATUS_TRANSITIONS,
    STATUSES,
)
from .db import connection, iso, now
from .deadlines import (
    ACTIVE_DUE_STATUSES,
    assignment_cutoff,
    delivery_compliance,
    local_today,
    overdue_sql_condition,
    overdue_sql_parameters,
    quote_timing,
)
from .formatting import format_local_date, format_local_datetime
from .numbering import next_correlative, quote_number
from .quote_timeline import build_quote_timeline
from .status_webhooks import enqueue_quote_status_event

bp = Blueprint("quotes", __name__)

CLIENT_PRIMARY_ESTIMATOR_SQL = """(
    SELECT ce.user_id FROM client_estimators ce
    JOIN users ON users.id=ce.user_id
    JOIN quote_estimators qe ON qe.user_id=ce.user_id
    WHERE ce.client_id=quotes.client_id AND ce.is_primary=1
      AND users.is_active=1
)"""
OPEN_ESTIMATOR_REQUEST_SQL = f"""(
    quotes.request_status='pendiente_asignacion'
    AND quotes.estimator_id IS NULL
    AND quotes.target_estimator_id IS NULL
    AND {CLIENT_PRIMARY_ESTIMATOR_SQL} IS NULL
)"""


@bp.app_context_processor
def application_sheet_context():
    return {"abb_catalog": CATALOG, "abb_controls": CONTROL_MAP}


FIELD_LABELS = {key: label for key, label, _ in FIELDS}
COMMERCIAL_SUMMARY_FIELDS = {
    "fecha",
    "clp",
    "usd",
    "eur",
    "margen",
    "utilidad_usd",
    "estado",
}
GENERAL_EDIT_READ_ONLY_FIELDS = COMMERCIAL_SUMMARY_FIELDS | {"solicitud", "vendedor"}
GENERAL_EDIT_FIELD_ORDER = (
    "cliente",
    "vendedor",
    "fabrica",
    "area",
    "rfq",
    "deteccion",
    "levantamiento",
    "propuesta",
    "descripcion",
)
FIELDS_BY_KEY = {field[0]: field for field in FIELDS}


@bp.get("/live/revision")
@login_required
def live_revision():
    with connection() as database:
        revision = database.execute(
            "SELECT COALESCE(MAX(id), 0) FROM audit"
        ).fetchone()[0]
    return {"revision": revision}


LEGACY_NUMBER_PREFIX = "ITS-LEG-"


def is_legacy_quote(quote):
    return quote["number"].startswith(LEGACY_NUMBER_PREFIX)


def can_edit_request_draft(quote, user):
    return (
        quote["request_status"] == "borrador_solicitud"
        and quote["owner_id"] == user["id"]
    )


def editable(quote, user):
    if (
        quote["request_status"]
        in ("borrador_solicitud", "pendiente_asignacion", "entregada")
        or quote["workflow_status"] == "rechazada"
        or (
            is_legacy_quote(quote)
            and json.loads(quote["data"]).get("estado") != "Activa"
        )
    ):
        return False
    if user["role"] == "admin":
        return True
    if quote["workflow_status"] != "borrador":
        return False
    if user["role"] == "cotizador":
        return quote["estimator_id"] == user["id"]
    return False


def can_return_request_to_draft(database, quote, user):
    if is_legacy_quote(quote) or quote["workflow_status"] != "borrador":
        return False
    if quote["request_status"] == "pendiente_asignacion" and not quote["estimator_id"]:
        allowed = quote["owner_id"] == user["id"]
    elif quote["request_status"] in ACTIVE_DUE_STATUSES and quote["estimator_id"]:
        allowed = user["role"] == "admin" or (
            user["role"] == "cotizador" and quote["estimator_id"] == user["id"]
        )
    else:
        return False
    if not allowed:
        return False
    milestone = database.execute(
        """SELECT action FROM audit WHERE quote_id=? AND action IN
            ('editar_datos_comerciales','editar_comercial','retirar_solicitud')
        ORDER BY id DESC LIMIT 1""",
        (quote["id"],),
    ).fetchone()
    return milestone is None or milestone["action"] == "retirar_solicitud"


def can_request_approval(quote, user):
    return (
        not is_legacy_quote(quote)
        and quote["request_status"] != "pendiente_asignacion"
        and quote["workflow_status"] == "borrador"
        and editable(quote, user)
    )


def _normalized_seller(value):
    return " ".join(str(value or "").split()).casefold()


def belongs_to_seller(quote, user, *, data=None):
    """Support current ownership and historical imports assigned by seller name."""
    if not is_legacy_quote(quote) and quote["owner_id"] == user["id"]:
        return True
    if data is None:
        data = json.loads(quote["data"])
    assigned_seller = _normalized_seller(data.get("vendedor"))
    identities = {
        _normalized_seller(user["display_name"]),
        _normalized_seller(user["username"]),
    }
    identities.discard("")
    return assigned_seller in identities


def can_manage_commercial_status(quote, user):
    if is_legacy_quote(quote):
        if json.loads(quote["data"]).get("estado") != "Activa":
            return False
    elif quote["workflow_status"] not in ("aprobada", "enviada"):
        return False
    return user["role"] == "admin" or (
        user["role"] == "usuario" and belongs_to_seller(quote, user)
    )


def delivery_review_deadline(quote):
    data = dict(quote)
    deliveries = [
        datetime.fromisoformat(value)
        for value in (data.get("latest_delivery_at"), data.get("sent_at"))
        if value
    ]
    if not deliveries:
        return None
    return max(deliveries) + timedelta(hours=24)


def can_request_correction(quote, user, at=None):
    if (
        user["role"] not in ("admin", "usuario")
        or quote["request_status"] != "entregada"
        or quote["workflow_status"] == "rechazada"
        or is_legacy_quote(quote)
        or (user["role"] == "usuario" and not belongs_to_seller(quote, user))
    ):
        return False
    review_deadline = delivery_review_deadline(quote)
    return bool(
        review_deadline
        and (at or datetime.now(review_deadline.tzinfo)) <= review_deadline
    )


CORRECTION_EXISTS_SQL = """EXISTS (
    SELECT 1 FROM audit
    WHERE audit.quote_id=quotes.id AND audit.action='solicitar_correccion'
)"""


def can_download_offer_pdf(quote, user):
    if quote["request_status"] in ("borrador_solicitud", "pendiente_asignacion"):
        return False
    if quote["has_requested_correction"]:
        return (
            quote["request_status"] == "entregada"
            and quote["workflow_status"] == "enviada"
            and quote["approved_version"] == quote["version"]
            and bool(quote["sent_at"])
        )
    return (
        user["role"] != "usuario"
        or is_legacy_quote(quote)
        or quote["request_status"] == "entregada"
    )


def seller_scope_sql(user, table="quotes"):
    """Return a portable SQL predicate for a salesperson's visible quotes."""
    seller_field = f"json_extract({table}.data,'$.vendedor')"
    return (
        f"(({table}.owner_id=? AND {table}.number NOT LIKE ?) OR "
        f"lower(trim(COALESCE({seller_field},''))) IN (lower(trim(?)),lower(trim(?))))",
        [
            user["id"],
            LEGACY_NUMBER_PREFIX + "%",
            user["display_name"],
            user["username"],
        ],
    )


def can_access_quote(quote, user):
    if quote["request_status"] == "borrador_solicitud":
        return can_edit_request_draft(quote, user)
    if user["role"] == "admin":
        return True
    if user["role"] == "cotizador":
        if (
            quote["estimator_id"] == user["id"]
            or quote["target_estimator_id"] == user["id"]
        ):
            return True
        return quote["client_id"] is None or (
            quote["request_status"] == "pendiente_asignacion"
            and quote["estimator_id"] is None
            and quote["target_estimator_id"] is None
            and quote["client_primary_estimator_id"] is None
        )
    return user["role"] == "usuario" and belongs_to_seller(quote, user)


DELIVERY_ALERT_EVENT = """(
    audit.action='entregar_oferta' OR
    (audit.action='flujo' AND json_extract(audit.after,'$.action')='send')
)"""


def _quote_notice_scope(user):
    role = user["role"]
    if role == "usuario":
        seller_scope, parameters = seller_scope_sql(user)
        return (
            f"""{seller_scope} AND (
                (audit.action='comentar_cotizacion'
                 AND json_extract(audit.after,'$.author_role') IN ('admin','cotizador'))
                OR audit.action='reasignar_solicitud' OR {DELIVERY_ALERT_EVENT}
            )""",
            parameters,
        )
    actions = """audit.action IN
        ('comentar_cotizacion','reasignar_solicitud','solicitar_correccion',
         'derivar_solicitud')"""
    if role == "cotizador":
        return (
            f"""(quotes.estimator_id=? OR
                (quotes.target_estimator_id=? AND audit.action='derivar_solicitud'))
                AND ({actions} OR {DELIVERY_ALERT_EVENT}
                OR (audit.action='flujo' AND (
                    (json_extract(audit.after,'$.action')='return'
                        AND quotes.workflow_status='borrador')
                    OR (json_extract(audit.after,'$.action')='reject'
                        AND quotes.workflow_status='rechazada')
                ) AND audit.id=(SELECT MAX(flow.id) FROM audit AS flow
                    WHERE flow.quote_id=quotes.id AND flow.action='flujo')))
                AND (audit.action!='reasignar_solicitud'
                     OR json_extract(audit.after,'$.estimator')=?)
                AND (audit.action!='derivar_solicitud'
                     OR CAST(json_extract(audit.after,'$.estimator_id')
                         AS INTEGER)=?)""",
            [user["id"], user["id"], user["username"], user["id"]],
        )
    return f"({actions} OR {DELIVERY_ALERT_EVENT})", []


def _unread_quote_notices(database, user, quote_id=None, through_id=None):
    scope, parameters = _quote_notice_scope(user)
    boundary = ""
    if quote_id is not None:
        boundary = "AND audit.quote_id=? AND audit.id<=?"
        parameters.extend((quote_id, through_id))
    return database.execute(
        f"""SELECT audit.id AS notice_id,audit.action AS notice_action,
            json_extract(audit.after,'$.action') AS flow_action,quotes.*,
            {CORRECTION_EXISTS_SQL} AS has_requested_correction,
            EXISTS(SELECT 1 FROM quote_items WHERE quote_items.quote_id=quotes.id)
                AS has_offer_items,
            COALESCE(NULLIF(trim(actor.first_name || ' ' || actor.last_name), ''),
                     actor.username, 'Sistema') AS notice_actor
        FROM audit JOIN quotes ON quotes.id=audit.quote_id
        LEFT JOIN users AS actor ON actor.id=audit.user_id
        LEFT JOIN quote_alert_reads AS reads
            ON reads.audit_id=audit.id AND reads.user_id=?
        WHERE reads.audit_id IS NULL AND quotes.request_status!='borrador_solicitud'
            AND (audit.user_id IS NULL OR audit.user_id!=?)
            AND {scope} {boundary}
        ORDER BY audit.id DESC""",
        (user["id"], user["id"], *parameters),
    ).fetchall()


def _alert_row(quote, timing):
    return (
        quote
        | timing
        | {
            "client": json.loads(quote["data"]).get("cliente"),
            "has_deadline": False,
            "reason": "",
            "action_label": "Ver solicitud",
            "url": url_for("quotes.detail", quote_id=quote["id"]),
            "take": False,
            "take_label": "Tomar solicitud",
            "review_label": "Revisar solicitud disponible",
            "notices": {},
            "notice_id": None,
            "followup": False,
        }
    )


def _merge_quote_notices(alerts, notices, reference, user):
    labels = {
        "comentar_cotizacion": "Comentario interno",
        "reasignar_solicitud": "Asignación actualizada",
        "derivar_solicitud": "Solicitud derivada para tomar",
        "solicitar_correccion": "Corrección solicitada",
    }
    for notice in notices:
        quote_id = notice["id"]
        alert = alerts.get(quote_id)
        if alert is None:
            quote = dict(notice)
            alert = _alert_row(quote, quote_timing(quote, reference))
            alerts[quote_id] = alert
        action = notice["notice_action"]
        label = labels.get(action)
        if action == "flujo" and notice["flow_action"] in ("return", "reject"):
            label = (
                "Oferta devuelta para corregir"
                if notice["flow_action"] == "return"
                else "Oferta rechazada"
            )
            alert["comment_url"] = url_for(
                "quotes.detail", quote_id=quote_id, _anchor="comentarios-internos"
            )
            if editable(notice, user):
                alert.update(
                    action_label="Corregir oferta",
                    url=url_for("commercial.commercial_form", quote_id=quote_id),
                )
        if label is None:
            label = (
                "Corrección entregada"
                if notice["has_requested_correction"]
                else "Oferta lista para el vendedor"
            )
            if (
                user["role"] == "usuario"
                and notice["request_status"] == "entregada"
                and not alert["followup"]
                and notice["has_offer_items"]
                and can_download_offer_pdf(notice, user)
            ):
                alert.update(
                    action_label="Descargar PDF",
                    url=url_for("commercial.quote_pdf", quote_id=quote_id),
                )
        if action == "comentar_cotizacion":
            alert["comment_url"] = url_for(
                "quotes.detail", quote_id=quote_id, _anchor="comentarios-internos"
            )
        alert["notice_id"] = alert["notice_id"] or notice["notice_id"]
        group = alert["notices"].setdefault(
            label, {"actor": notice["notice_actor"], "count": 0}
        )
        group["count"] += 1


def deadline_alerts(database, user):
    reference = now()
    today = local_today(reference)
    assignment_limit = assignment_cutoff(reference + timedelta(hours=4))
    delivery_limit = today + timedelta(days=user["alert_days"])
    role = user["role"]
    scope = "1=1"
    parameters = []
    last_action = "NULL"
    action_parameters = []
    approved = "(workflow_status='aprobada' AND approved_version=version)"
    tasks = f"""request_status IN ('pendiente_asignacion','requiere_informacion')
        OR workflow_status='en_revision' OR {approved}"""
    if role == "usuario":
        scope, parameters = seller_scope_sql(user)
        tasks = "1=0"
        if user["followup_days"]:
            tasks = """request_status='entregada' AND workflow_status='enviada'
                AND sent_at IS NOT NULL AND json_extract(data,'$.estado')='Activa'"""
    elif role == "cotizador":
        scope = f"""(estimator_id=? OR
            (estimator_id IS NULL AND request_status='pendiente_asignacion'
             AND (target_estimator_id=? OR {OPEN_ESTIMATOR_REQUEST_SQL})))"""
        parameters = [user["id"], user["id"]]
        tasks = f"""request_status IN
            ('pendiente_asignacion','en_correccion','en_cotizacion') OR {approved}"""
        last_action = """CASE WHEN quotes.request_status='en_cotizacion' THEN (
            SELECT CASE WHEN audit.action='flujo'
                AND json_extract(audit.after,'$.action')='return'
                THEN 'devolucion' ELSE audit.action END
            FROM audit WHERE audit.quote_id=quotes.id
            AND audit.action IN ('flujo','informacion_enviada','editar_comercial',
                'tomar_solicitud','reasignar_solicitud','entregar_oferta')
            AND (audit.at>=? OR audit.action='flujo')
            ORDER BY audit.id DESC LIMIT 1
        ) END"""
        action_parameters = [
            (reference - timedelta(days=7)).isoformat(timespec="seconds")
        ]
    rows = database.execute(
        f"""SELECT quotes.*, {last_action} AS last_alert_action,
        {CLIENT_PRIMARY_ESTIMATOR_SQL} AS client_primary_estimator_id FROM quotes
        WHERE workflow_status!='rechazada' AND request_status!='borrador_solicitud'
            AND COALESCE(json_extract(data,'$.estado'),'')
                NOT IN ('Anulada','Ganada','Perdida')
            AND {scope} AND (
            ({tasks})
            OR (request_status='pendiente_asignacion'
                AND COALESCE(request_submitted_at,created_at)<=?)
            OR (request_status IN
                ('en_cotizacion','requiere_informacion','en_correccion')
                AND due_date!='' AND due_date<=?)
        )""",
        (
            *action_parameters,
            *parameters,
            assignment_limit.isoformat(timespec="seconds"),
            delivery_limit.isoformat(),
        ),
    ).fetchall()

    alerts = {}
    for row in rows:
        quote = dict(row)
        quote_id = quote["id"]
        status = quote["request_status"]
        timing = quote_timing(quote, reference)
        target_at = timing["target_at"]
        target_date = timing["target_date"]
        has_deadline = (
            target_at <= reference + timedelta(hours=4)
            if target_at
            else status in ACTIVE_DUE_STATUSES
            and target_date
            and target_date <= delivery_limit
        )
        alert = _alert_row(quote, timing)
        alert["has_deadline"] = bool(has_deadline)

        if role == "usuario" and status == "entregada" and quote["sent_at"]:
            sent = datetime.fromisoformat(quote["sent_at"])
            elapsed = (today - local_today(sent)).days
            if elapsed >= user["followup_days"]:
                alert.update(
                    reason=f"Oferta entregada al vendedor hace {elapsed} días",
                    followup=True,
                    action_label="Actualizar estado comercial",
                    url=url_for(
                        "quotes.detail", quote_id=quote_id, _anchor="commercial-status"
                    ),
                )
        elif (
            quote["workflow_status"] == "aprobada"
            and quote["approved_version"] == quote["version"]
            and (
                role == "admin"
                or (role == "cotizador" and quote["estimator_id"] == user["id"])
            )
        ):
            alert.update(
                reason="Oferta aprobada, pendiente de envío",
                action_label="Revisar envío",
                url=url_for("dashboard.approvals", _anchor=f"offer-{quote_id}"),
            )
        elif role == "admin":
            if quote["workflow_status"] == "en_revision":
                alert.update(
                    reason="Oferta pendiente de aprobación",
                    action_label="Revisar oferta",
                    url=url_for("dashboard.approvals", _anchor=f"offer-{quote_id}"),
                )
            elif status == "requiere_informacion":
                alert.update(
                    reason="Información solicitada",
                    action_label="Responder",
                    url=url_for(
                        "quotes.detail",
                        quote_id=quote_id,
                        _anchor="information-response",
                    ),
                )
            elif status == "pendiente_asignacion":
                alert.update(
                    reason="Solicitud sin asignar",
                    action_label="Asignar cotizador",
                    url=url_for(
                        "quotes.detail", quote_id=quote_id, _anchor="gestion-expediente"
                    ),
                )
        elif role == "cotizador":
            if status == "pendiente_asignacion" and quote["estimator_id"] is None:
                if quote["target_estimator_id"] == user["id"]:
                    reason = (
                        "Solicitud de tu cartera"
                        if quote["client_primary_estimator_id"] == user["id"]
                        else "Solicitud dirigida a ti"
                    )
                else:
                    reason = "Solicitud disponible para cotizadores"
                take_label = {
                    "Solicitud de tu cartera": "Tomar de mi cartera",
                    "Solicitud dirigida a ti": "Aceptar solicitud",
                }.get(reason, "Tomar solicitud")
                review_label = {
                    "Solicitud de tu cartera": "Revisar solicitud de mi cartera",
                    "Solicitud dirigida a ti": "Revisar solicitud dirigida a ti",
                }.get(reason, "Revisar solicitud disponible")
                alert.update(
                    reason=reason,
                    take=True,
                    take_label=take_label,
                    review_label=review_label,
                )
            elif status == "en_correccion":
                alert["reason"] = "Corrección pendiente"
            elif quote["last_alert_action"] == "devolucion" and editable(quote, user):
                alert["reason"] = "Oferta devuelta para corregir"
                alert["comment_url"] = url_for(
                    "quotes.detail", quote_id=quote_id, _anchor="comentarios-internos"
                )
            elif quote["last_alert_action"] == "informacion_enviada":
                alert["reason"] = "Información recibida"
            if status in ("en_correccion", "en_cotizacion") and editable(quote, user):
                alert.update(
                    action_label="Continuar cotización",
                    url=url_for("commercial.commercial_form", quote_id=quote_id),
                )
        if alert["reason"] or has_deadline:
            alerts[quote_id] = alert
    _merge_quote_notices(alerts, _unread_quote_notices(database, user), reference, user)
    for alert in alerts.values():
        alert["actionable"] = bool(
            alert["take"]
            or alert["action_label"] not in ("Ver solicitud", "Descargar PDF")
        )
    return sorted(
        alerts.values(),
        key=lambda alert: (
            not alert["is_overdue"],
            not alert["has_deadline"],
            not alert["actionable"],
            (alert["target_at"].date() if alert["target_at"] else alert["target_date"])
            or date.max,
            -alert["id"],
        ),
    )


NOTIFICATION_VIEWS = {
    "all": "Todas",
    "actionable": "Requieren mi atención",
    "has_deadline": "Plazos",
    "notice_id": "Sin leer",
    "followup": "Seguimiento",
}


@bp.get("/notifications")
@login_required
def notifications():
    view = request.args.get("view", "all")
    if view not in NOTIFICATION_VIEWS:
        abort(400, "Filtro de notificaciones inválido")
    return render_template(
        "notifications.html", views=NOTIFICATION_VIEWS, selected=view
    )


@bp.post("/notifications/preferences")
@login_required
def notification_preferences():
    user = current_user()
    days = request.form.get("alert_days", type=int)
    followup = user["followup_days"]
    if user["role"] == "usuario":
        followup = request.form.get("followup_days", type=int)
    if days not in (0, 1, 3, 7, 14) or followup not in (0, 3, 7, 14, 30):
        abort(400, "Elige uno de los plazos disponibles.")
    with connection() as database:
        database.execute(
            "UPDATE users SET alert_days=?,followup_days=? WHERE id=?",
            (days, followup, user["id"]),
        )
    flash("Preferencias de notificaciones guardadas.")
    return redirect(url_for("quotes.notifications"))


@bp.post("/alerts/<int:audit_id>/read")
@login_required
def read_quote_alert(audit_id):
    user = current_user()
    with connection() as database:
        event = database.execute(
            "SELECT quote_id FROM audit WHERE id=?", (audit_id,)
        ).fetchone()
        if event is None or event["quote_id"] is None:
            abort(404)
        quote_id = event["quote_id"]
        notices = _unread_quote_notices(database, user, quote_id, audit_id)
        if not any(row["notice_id"] == audit_id for row in notices):
            already_read = database.execute(
                "SELECT 1 FROM quote_alert_reads WHERE user_id=? AND audit_id=?",
                (user["id"], audit_id),
            ).fetchone()
            if not already_read:
                abort(404)
        database.executemany(
            """INSERT INTO quote_alert_reads(user_id,audit_id) VALUES(?,?)
            ON CONFLICT(user_id,audit_id) DO NOTHING""",
            [(user["id"], row["notice_id"]) for row in notices],
        )
    flash("Avisos marcados como leídos")
    if request.form.get("view") in NOTIFICATION_VIEWS:
        return redirect(url_for("quotes.notifications", view=request.form["view"]))
    return redirect(url_for("quotes.detail", quote_id=quote_id))


def deadline(quote):
    value = datetime.fromisoformat(quote["last_user_edit_at"]) + timedelta(hours=24)
    return value.isoformat(timespec="seconds")


def load_quote(quote):
    quote_data = dict(quote)
    review_deadline = delivery_review_deadline(quote)
    loaded = quote_data | {
        "d": json.loads(quote["data"]),
        "is_legacy": is_legacy_quote(quote),
        "deadline": deadline(quote),
        "estimator_name": quote_data.get("estimator_name"),
        "request_status_label": REQUEST_STATUS_LABELS.get(
            quote["request_status"], quote["request_status"].replace("_", " ").title()
        ),
        "review_deadline": review_deadline.isoformat(timespec="seconds")
        if review_deadline
        else None,
    }
    return loaded | quote_timing(loaded)


def get_quote(quote_id):
    with connection() as database:
        quote = database.execute(
            f"""SELECT quotes.*,{CORRECTION_EXISTS_SQL} AS has_requested_correction,
            estimator.username AS estimator_username,
            COALESCE(NULLIF(trim(estimator.first_name || ' ' ||
                estimator.last_name), ''), NULLIF(trim(estimator.email), ''),
                estimator.username) AS estimator_name,
            COALESCE(NULLIF(trim(target.first_name || ' ' ||
                target.last_name), ''), NULLIF(trim(target.email), ''),
                target.username) AS target_estimator_name,
            {CLIENT_PRIMARY_ESTIMATOR_SQL} AS client_primary_estimator_id,
            COALESCE(NULLIF(trim(owner.first_name || ' ' || owner.last_name), ''),
                owner.username) AS owner_name,
            COALESCE(NULLIF(owner.email, ''), owner.username) AS owner_email,
            COALESCE(owner.phone, '') AS owner_phone
            ,(SELECT delivered_at FROM quote_deliveries
              WHERE quote_deliveries.quote_id=quotes.id
              ORDER BY quote_deliveries.id DESC LIMIT 1) AS latest_delivery_at
            FROM quotes
            JOIN users AS owner ON owner.id=quotes.owner_id
            LEFT JOIN users AS estimator ON estimator.id=quotes.estimator_id
            LEFT JOIN users AS target ON target.id=quotes.target_estimator_id
            WHERE quotes.id=?""",
            (quote_id,),
        ).fetchone()
    if not quote:
        abort(404)
    return quote


def validate_quote_data(data):
    if not data["cliente"] or not data["descripcion"]:
        abort(400, "Cliente y descripción obligatorios")
    if data["estado"] and data["estado"] not in STATUSES:
        abort(400, "Estado de cotización inválido")
    for key in ("solicitud", "fecha"):
        if data[key]:
            try:
                date.fromisoformat(data[key])
            except ValueError:
                abort(400, f"Fecha inválida: {key}")
    for key in ("clp", "usd", "eur", "utilidad_usd"):
        try:
            value = Decimal(data[key]) if data[key] else None
            if value is not None and (not value.is_finite() or value < 0):
                raise InvalidOperation
        except InvalidOperation:
            abort(400, f"Monto inválido o negativo: {key}")
    if data["margen"]:
        try:
            margin = Decimal(data["margen"])
            if not margin.is_finite() or not Decimal("0") <= margin <= Decimal("100"):
                raise InvalidOperation
        except InvalidOperation:
            abort(400, "El margen debe estar entre 0 y 100")
    return data


def form_data(*, validate=True):
    data = {key: request.form.get(key, "").strip() for key, _, _ in FIELDS}
    data["tipo_cotizacion"] = request.form.get("tipo_cotizacion", "").strip()
    return validate_quote_data(data) if validate else data


def request_contact_data(database, client_id):
    raw_contact_id = request.form.get("client_contact_id", "").strip()
    if raw_contact_id:
        try:
            contact_id = int(raw_contact_id)
        except ValueError:
            abort(400, "Contacto inválido")
        contact = database.execute(
            """SELECT id,full_name,email,phone,position FROM client_contacts
            WHERE id=? AND client_id=? AND active=1""",
            (contact_id, client_id),
        ).fetchone()
        if not contact:
            abort(400, "El contacto no pertenece al cliente seleccionado")
    else:
        contact = {
            "id": None,
            "full_name": request.form.get("client_contact_name", ""),
            "email": request.form.get("client_email", ""),
            "phone": request.form.get("client_phone", ""),
            "position": request.form.get("client_contact_position", ""),
        }
    name_parts = contact["full_name"].split()
    if len(name_parts) < 2:
        abort(400, "Ingresa el nombre y apellido de la persona de contacto")
    name = " ".join(name_parts).title()
    if len(name) > 150:
        abort(400, "El nombre del cliente no puede superar 150 caracteres")
    position = contact["position"].strip()
    if not position:
        abort(400, "El cargo del contacto es obligatorio")
    if len(position) > 150:
        abort(400, "El cargo del contacto no puede superar 150 caracteres")
    if contact["id"] is not None:
        return dict(contact) | {"full_name": name, "position": position}
    email = contact["email"].strip().lower()
    phone = contact["phone"].strip()
    if not email:
        abort(400, "El correo del cliente es obligatorio")
    if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        abort(400, "Correo del cliente inválido")
    if len(phone) > 50:
        abort(400, "El teléfono del cliente no puede superar 50 caracteres")
    return {
        "id": None,
        "full_name": name,
        "email": email,
        "phone": phone,
        "position": position,
    }


def save_request_contact(database, client_id, contact, timestamp):
    if contact["id"] or client_id is None:
        return contact["id"]
    database.execute(
        """INSERT INTO client_contacts(
            client_id,full_name,email,phone,position,created_at,updated_at
        ) VALUES(?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
        (
            client_id,
            contact["full_name"],
            contact["email"],
            contact["phone"],
            contact["position"],
            timestamp,
            timestamp,
        ),
    )
    return database.execute(
        """SELECT id FROM client_contacts WHERE client_id=? AND lower(email)=?
        ORDER BY active DESC,id LIMIT 1""",
        (client_id, contact["email"]),
    ).fetchone()["id"]


def request_clients(user, current_client_id=None):
    """Return the active client portfolio available to the connected user."""
    with connection() as database:
        if user["role"] == "admin":
            parameters = []
            condition = "clients.active=1"
            if current_client_id:
                condition = "(clients.active=1 OR clients.id=?)"
                parameters.append(current_client_id)
            return database.execute(
                f"""SELECT clients.id,clients.name,clients.tax_id,clients.active
                FROM clients WHERE {condition} ORDER BY clients.name""",
                parameters,
            ).fetchall()
        return database.execute(
            """SELECT clients.id,clients.name,clients.tax_id,clients.active
            FROM clients JOIN client_sellers
            ON client_sellers.client_id=clients.id
            WHERE client_sellers.user_id=? AND clients.active=1
            ORDER BY clients.name""",
            (user["id"],),
        ).fetchall()


def request_client_contacts(user):
    with connection() as database:
        if user["role"] == "admin":
            return database.execute(
                """SELECT contact.* FROM client_contacts AS contact
                JOIN clients ON clients.id=contact.client_id
                WHERE contact.active=1 AND clients.active=1
                ORDER BY contact.full_name,contact.id"""
            ).fetchall()
        return database.execute(
            """SELECT contact.* FROM client_contacts AS contact
            JOIN clients ON clients.id=contact.client_id
            JOIN client_sellers ON client_sellers.client_id=clients.id
            WHERE client_sellers.user_id=? AND contact.active=1 AND clients.active=1
            ORDER BY contact.full_name,contact.id""",
            (user["id"],),
        ).fetchall()


def resolve_request_client(database, user, fallback_name=""):
    """Validate the selected client against the seller's server-side portfolio."""
    raw_client_id = request.form.get("client_id", "").strip()
    if not raw_client_id:
        # Backwards compatibility for administrative integrations that predate
        # the client registry. Until the administrator creates the first client,
        # legacy requests can still arrive; the browser UI remains disabled.
        registry_is_empty = not database.execute(
            "SELECT 1 FROM clients LIMIT 1"
        ).fetchone()
        if fallback_name and (user["role"] == "admin" or registry_is_empty):
            return None, fallback_name
        abort(400, "Debe seleccionar un cliente de su cartera")
    try:
        client_id = int(raw_client_id)
    except ValueError:
        abort(400, "Cliente inválido")
    if user["role"] == "admin":
        client = database.execute(
            "SELECT id,name FROM clients WHERE id=? AND active=1", (client_id,)
        ).fetchone()
    else:
        client = database.execute(
            """SELECT clients.id,clients.name FROM clients
            JOIN client_sellers ON client_sellers.client_id=clients.id
            WHERE clients.id=? AND client_sellers.user_id=? AND clients.active=1""",
            (client_id, user["id"]),
        ).fetchone()
    if not client:
        abort(403, "El cliente no está activo o no pertenece a su cartera")
    return client["id"], client["name"]


def quote_fingerprint(data):
    normalized = [
        " ".join(str(data.get(key, "")).split()).casefold() for key, _, _ in FIELDS
    ]
    normalized.append(" ".join(str(data.get("tipo_cotizacion", "")).split()).casefold())
    content = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(content.encode()).hexdigest()


def allowed_statuses(current_status, user, creating=False):
    if user["role"] == "admin":
        return STATUSES
    if creating:
        return INITIAL_STATUSES
    transitions = STATUS_TRANSITIONS.get(current_status, [])
    return [
        status
        for status in STATUSES
        if status == current_status or status in transitions
    ]


def validate_status_transition(old_status, new_status, user):
    if user["role"] == "admin" or old_status == new_status:
        return
    if new_status not in STATUS_TRANSITIONS.get(old_status, []):
        old_label = old_status or "Sin estado"
        new_label = new_status or "Sin estado"
        abort(
            400,
            f"Transición de estado no permitida: {old_label} → {new_label}",
        )


def build_audit_events(rows):
    workflow_labels = {
        "borrador": "Borrador",
        "en_revision": "En revisión",
        "aprobada": "Aprobada",
        "rechazada": "Rechazada",
        "enviada": "Enviada",
    }
    action_summaries = {
        "crear": "Creó la cotización",
        "crear_solicitud": "Creó la solicitud",
        "importar": "Importó la cotización",
        "editar": "Actualizó los datos de la solicitud",
        "editar_solicitud": "Actualizó los datos de la solicitud",
        "guardar_datos_comerciales": "Guardó el formulario de datos comerciales",
        "editar_datos_comerciales": "Actualizó los datos comerciales",
        "editar_comercial": "Actualizó el detalle comercial",
        "tomar_solicitud": "Tomó la solicitud",
        "derivar_solicitud": "Derivó la solicitud",
        "solicitar_informacion": "Solicitó información adicional",
        "informacion_enviada": "Envió la información solicitada",
        "entregar_oferta": "Entregó la oferta comercial",
        "solicitar_correccion": "Solicitó una corrección",
        "actualizar_plazo": "Actualizó la fecha límite",
        "enviar_solicitud": "Envió la solicitud a cotización",
        "guardar_borrador_solicitud": "Guardó el borrador de la solicitud",
        "retirar_solicitud": "Devolvió la solicitud a borrador",
        "cambiar_estado_comercial": "Cambió el estado comercial",
    }

    events = []
    for row in rows:
        event = dict(row)
        event["changes"] = []
        event["summary"] = action_summaries.get(
            row["action"], "Registró una actualización"
        )
        if row["action"] == "derivar_solicitud":
            recipient = json.loads(row["after"] or "{}").get("estimator")
            if recipient:
                event["summary"] = f"Derivó la solicitud a {recipient}"
        if row["action"] in (
            "editar",
            "editar_solicitud",
            "editar_datos_comerciales",
        ):
            before = json.loads(row["before"] or "{}")
            after = json.loads(row["after"] or "{}")
            if before.get("tipo_cotizacion", "") != after.get("tipo_cotizacion", ""):
                event["changes"].append(
                    {
                        "label": "Tipo de cotización",
                        "before": before.get("tipo_cotizacion", ""),
                        "after": after.get("tipo_cotizacion", ""),
                    }
                )
            for key, label, _ in FIELDS:
                old_value = before.get(key, "")
                new_value = after.get(key, "")
                if old_value != new_value:
                    if key in ("solicitud", "fecha"):
                        old_value = format_local_date(old_value) if old_value else ""
                        new_value = format_local_date(new_value) if new_value else ""
                    elif key in ("clp", "usd", "eur"):
                        currency = key.upper()
                        old_value = (
                            format_amount(old_value, currency) if old_value else ""
                        )
                        new_value = (
                            format_amount(new_value, currency) if new_value else ""
                        )
                    event["changes"].append(
                        {"label": label, "before": old_value, "after": new_value}
                    )
        elif row["action"] == "editar_comercial":
            before = json.loads(row["before"] or "{}")
            after = json.loads(row["after"] or "{}")
            before_commercial = before.get("commercial", {})
            after_commercial = after.get("commercial", {})
            commercial_labels = {
                "currency": "Moneda",
                "global_discount": "Descuento global",
                "total": "Total",
            }
            currency = after_commercial.get("currency") or before_commercial.get(
                "currency", "CLP"
            )
            for key, label in commercial_labels.items():
                old_value = before_commercial.get(key, "")
                new_value = after_commercial.get(key, "")
                if old_value != new_value:
                    if key == "total":
                        old_value = format_amount(old_value, currency)
                        new_value = format_amount(new_value, currency)
                    elif key == "global_discount":
                        old_value = f"{old_value}%" if old_value else ""
                        new_value = f"{new_value}%" if new_value else ""
                    event["changes"].append(
                        {"label": label, "before": old_value, "after": new_value}
                    )
            old_count = len(before.get("items", []))
            new_count = len(after.get("items", []))
            if old_count != new_count:
                event["changes"].append(
                    {
                        "label": "Líneas comerciales",
                        "before": old_count,
                        "after": new_count,
                    }
                )
        elif row["action"] == "flujo":
            before = json.loads(row["before"] or "{}")
            after = json.loads(row["after"] or "{}")
            new_status = after.get("workflow_status", "")
            event["summary"] = {
                "borrador": "Reabrió la cotización como borrador",
                "en_revision": "Envió la cotización a revisión",
                "aprobada": "Aprobó la cotización",
                "rechazada": "Rechazó la cotización",
                "enviada": "Marcó la cotización como enviada",
            }.get(new_status, "Actualizó el flujo de aprobación")
            if new_status == "borrador" and after.get("action") == "return":
                event["summary"] = "Devolvió la cotización al cotizador"
            if new_status == "rechazada" and after.get("reason"):
                event["changes"].append(
                    {
                        "label": "Motivo del rechazo",
                        "before": "",
                        "after": after["reason"],
                    }
                )
            event["changes"].append(
                {
                    "label": "Flujo de aprobación",
                    "before": workflow_labels.get(
                        before.get("workflow_status", ""),
                        before.get("workflow_status", ""),
                    ),
                    "after": workflow_labels.get(new_status, new_status),
                }
            )
        elif row["action"] in ("tomar_solicitud", "reasignar_solicitud"):
            before = json.loads(row["before"] or "{}")
            after = json.loads(row["after"] or "{}")
            if row["action"] == "reasignar_solicitud":
                event["summary"] = (
                    f"Asignó la solicitud a {after['estimator']}"
                    if after.get("estimator")
                    else "Dejó la solicitud sin asignar"
                )
            event["changes"].extend(
                [
                    {
                        "label": "Cotizador",
                        "before": before.get("estimator", ""),
                        "after": after.get("estimator", ""),
                    },
                    {
                        "label": "Estado de solicitud",
                        "before": REQUEST_STATUS_LABELS.get(
                            before.get("request_status", ""),
                            before.get("request_status", ""),
                        ),
                        "after": REQUEST_STATUS_LABELS.get(
                            after.get("request_status", ""),
                            after.get("request_status", ""),
                        ),
                    },
                ]
            )
        elif row["action"] in (
            "solicitar_informacion",
            "informacion_enviada",
            "entregar_oferta",
            "solicitar_correccion",
        ):
            before = json.loads(row["before"] or "{}")
            after = json.loads(row["after"] or "{}")
            event["changes"].append(
                {
                    "label": "Estado de solicitud",
                    "before": REQUEST_STATUS_LABELS.get(
                        before.get("request_status", ""),
                        before.get("request_status", ""),
                    ),
                    "after": REQUEST_STATUS_LABELS.get(
                        after.get("request_status", ""),
                        after.get("request_status", ""),
                    ),
                }
            )
            if after.get("attachment"):
                event["changes"].append(
                    {
                        "label": "Oferta entregada",
                        "before": "",
                        "after": after["attachment"],
                    }
                )
        elif row["action"] == "actualizar_plazo":
            before = json.loads(row["before"] or "{}")
            after = json.loads(row["after"] or "{}")
            event["changes"].append(
                {
                    "label": "Fecha límite",
                    "before": format_local_date(before["due_date"])
                    if before.get("due_date")
                    else "",
                    "after": format_local_date(after["due_date"])
                    if after.get("due_date")
                    else "",
                }
            )
        elif row["action"] == "cambiar_estado_comercial":
            before = json.loads(row["before"] or "{}")
            after = json.loads(row["after"] or "{}")
            event["changes"].append(
                {
                    "label": "Estado comercial",
                    "before": before.get("estado", ""),
                    "after": after.get("estado", ""),
                }
            )
            if after.get("justificacion"):
                event["changes"].append(
                    {
                        "label": "Justificación",
                        "before": "",
                        "after": after["justificacion"],
                    }
                )
            if after.get("orden_compra"):
                event["changes"].append(
                    {
                        "label": "Orden de compra",
                        "before": "",
                        "after": after["orden_compra"],
                    }
                )
        event["change_count"] = len(event["changes"])
        events.append(event)
    return events


def excel_safe(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _validated_filter_date(value, name):
    if not value:
        return ""
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        abort(400, f"Fecha de filtro inválida: {name}")


def _validated_due_date(value, request_date=""):
    if not value:
        return None
    try:
        value = date.fromisoformat(value).isoformat()
    except ValueError:
        abort(400, "Fecha límite inválida")
    if request_date and value < request_date:
        abort(400, "La fecha límite no puede ser anterior a la solicitud")
    return value


LIST_VIEWS = {
    "": "Todas",
    "atencion": "Requieren mi atención",
    "proceso": "En proceso",
    "entregadas": "Entregadas",
}
LIST_KEYS = (
    "q",
    "cliente",
    "vendedor",
    "cotizador",
    "estado",
    "request_status",
    "timing",
    "desde",
    "hasta",
    "origen",
    "vista",
    "page",
)


def _list_scope(user):
    conditions = ["(request_status!='borrador_solicitud' OR owner_id=?)"]
    parameters = [user["id"]]
    if user["role"] == "usuario":
        seller_condition, seller_parameters = seller_scope_sql(user)
        conditions.append(seller_condition)
        parameters.extend(seller_parameters)
    elif user["role"] == "cotizador":
        conditions.append(
            f"""(estimator_id=? OR target_estimator_id=? OR
            client_id IS NULL OR {OPEN_ESTIMATOR_REQUEST_SQL})"""
        )
        parameters.extend((user["id"], user["id"]))
    return conditions, parameters


def _attention_sql(user):
    # Only actions the current profile can perform, within the visible list.
    send = "(workflow_status='aprobada' AND approved_version=version)"
    if user["role"] == "admin":
        action = (
            f"workflow_status='en_revision' OR {send} OR "
            "(workflow_status='borrador' AND request_status IN "
            "('pendiente_asignacion','requiere_informacion'))"
        )
        params = []
    elif user["role"] == "cotizador":
        action = f"""(workflow_status='borrador' AND estimator_id IS NULL
            AND request_status='pendiente_asignacion'
            AND (target_estimator_id=? OR {OPEN_ESTIMATOR_REQUEST_SQL}))
            OR (estimator_id=? AND ({send} OR (workflow_status='borrador'
            AND request_status IN ('en_cotizacion','en_correccion')
            AND (number NOT LIKE ? OR json_extract(data,'$.estado')='Activa'))))"""
        params = [user["id"], user["id"], LEGACY_NUMBER_PREFIX + "%"]
    else:
        action = (
            "COALESCE(json_extract(data,'$.estado'),'') IN ('','Activa') AND "
            "((number LIKE ? AND json_extract(data,'$.estado')='Activa') OR "
            "(number NOT LIKE ? AND (request_status='entregada' OR "
            "workflow_status IN ('aprobada','enviada'))))"
        )
        params = [LEGACY_NUMBER_PREFIX + "%"] * 2
    return (
        "(workflow_status!='rechazada' AND "
        "COALESCE(json_extract(data,'$.estado'),'')!='Anulada' AND "
        f"(request_status='borrador_solicitud' OR ({action})))",
        params,
    )


@bp.get("/solicitudes/clientes")
@login_required
def list_client_names():
    term = request.args.get("q", "").strip()
    if len(term) < 2:
        return []
    conditions, params = _list_scope(current_user())
    conditions.append("lower(json_extract(data,'$.cliente')) LIKE lower(?)")
    params.append(f"%{term}%")
    with connection() as database:
        matches = database.execute(
            "SELECT DISTINCT json_extract(data,'$.cliente') AS name FROM quotes "
            "WHERE " + " AND ".join(conditions) + " ORDER BY name LIMIT 10",
            params,
        ).fetchall()
    return [row["name"] for row in matches]


@bp.route("/")
@login_required
def index():
    user = current_user()
    filters = {
        "vista": request.args.get("vista", ""),
        "origen": request.args.get("origen", "").strip(),
        "q": request.args.get("q", "").strip(),
        "cliente": request.args.get("cliente", "").strip(),
        "vendedor": request.args.get("vendedor", "").strip(),
        "cotizador": request.args.get("cotizador", "").strip(),
        "estado": request.args.get("estado", "").strip(),
        "request_status": request.args.get("request_status", "").strip(),
        "timing": request.args.get("timing", "").strip(),
        "desde": _validated_filter_date(request.args.get("desde", ""), "desde"),
        "hasta": _validated_filter_date(request.args.get("hasta", ""), "hasta"),
    }
    if filters["estado"] and filters["estado"] not in STATUSES:
        abort(400, "Estado de filtro inválido")
    if (
        filters["request_status"]
        and filters["request_status"] not in REQUEST_STATUS_LABELS
    ):
        abort(400, "Estado de solicitud inválido")
    if filters["timing"] not in ("", "atrasadas"):
        abort(400, "Situación de plazo inválida")
    if filters["origen"] not in ("", "legado"):
        abort(400, "Origen inválido")
    try:
        page = max(1, int(request.args.get("page", "1")))
    except ValueError:
        abort(400, "Página inválida")

    conditions, parameters = _list_scope(user)
    attention, attention_params = _attention_sql(user)
    view = filters["vista"]
    if view not in LIST_VIEWS:
        abort(400, "Vista de solicitudes inválida")
    if view == "atencion":
        conditions.append(attention)
        parameters.extend(attention_params)
    elif view == "proceso":
        conditions.append(
            "request_status IN ('pendiente_asignacion','en_cotizacion',"
            "'requiere_informacion','en_correccion') AND workflow_status!='rechazada'"
            " AND COALESCE(json_extract(data,'$.estado'),'')!='Anulada'"
        )
    elif view == "entregadas":
        conditions.append("request_status='entregada'")
    if filters["origen"] == "legado":
        conditions.append("number LIKE ?")
        parameters.append(LEGACY_NUMBER_PREFIX + "%")
    if filters["q"]:
        pattern = f"%{filters['q'].lower()}%"
        matches = [
            "lower(number) LIKE ?",
            "lower(COALESCE(json_extract(data,'$.cliente'),'')) LIKE lower(?)",
            "lower(COALESCE(json_extract(data,'$.descripcion'),'')) LIKE lower(?)",
        ]
        parameters.extend([pattern, f"%{filters['q']}%", f"%{filters['q']}%"])
        rut = re.sub(r"[.\s-]", "", filters["q"].lower())
        if re.fullmatch(r"[0-9]{5,8}[0-9k]?", rut):
            matches.append(
                "client_id IN (SELECT id FROM clients WHERE "
                "lower(replace(replace(replace(tax_id,'.',''),'-',''),' ','')) LIKE ?)"
            )
            parameters.append(f"%{rut}%")
        conditions.append("(" + " OR ".join(matches) + ")")
    for key in ("cliente", "vendedor"):
        if filters[key]:
            conditions.append(
                f"lower(COALESCE(json_extract(data,'$.{key}'),'')) LIKE ?"
            )
            parameters.append(f"%{filters[key].lower()}%")
    if filters["cotizador"]:
        conditions.append(
            "lower(COALESCE((SELECT username FROM users "
            "WHERE id=quotes.estimator_id),'')) LIKE ?"
        )
        parameters.append(f"%{filters['cotizador'].lower()}%")
    if filters["estado"]:
        conditions.append("json_extract(data,'$.estado')=?")
        parameters.append(filters["estado"])
    if filters["request_status"]:
        conditions.append("request_status=?")
        parameters.append(filters["request_status"])
    if filters["timing"] == "atrasadas":
        conditions.append(overdue_sql_condition())
        parameters.extend(overdue_sql_parameters())
    if filters["desde"]:
        conditions.append("json_extract(data,'$.solicitud')>=?")
        parameters.append(filters["desde"])
    if filters["hasta"]:
        conditions.append("json_extract(data,'$.solicitud')<=?")
        parameters.append(filters["hasta"])

    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    page_size = current_app.config["QUOTE_PAGE_SIZE"]
    with connection() as database:
        total = database.execute(
            "SELECT count(*) FROM quotes" + where, parameters
        ).fetchone()[0]
        total_pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, total_pages)
        raw_quotes = database.execute(
            f"""SELECT quotes.*, {attention} AS needs_attention,
            {CORRECTION_EXISTS_SQL} AS has_requested_correction,
            EXISTS (SELECT 1 FROM quote_items WHERE quote_items.quote_id=quotes.id)
                AS has_offer_items,
            (SELECT delivered_at FROM quote_deliveries
             WHERE quote_deliveries.quote_id=quotes.id
             ORDER BY quote_deliveries.id DESC LIMIT 1) AS latest_delivery_at,
            CASE WHEN quotes.request_status='entregada' THEN (
                SELECT MIN(delivered_at) FROM quote_deliveries
                WHERE quote_deliveries.quote_id=quotes.id
            ) END AS first_delivery_at,
            CASE WHEN quotes.request_status='entregada' THEN (
                SELECT MIN(audit.at) FROM audit
                WHERE audit.quote_id=quotes.id AND audit.action='flujo'
                AND json_extract(audit.after,'$.workflow_status')='enviada'
            ) END AS first_sent_at,
            CASE WHEN quotes.request_status='entregada' THEN (
                SELECT change.before FROM audit AS change
                WHERE change.quote_id=quotes.id AND change.action='actualizar_plazo'
                AND change.id > (
                    SELECT MIN(audit.id) FROM audit WHERE audit.quote_id=quotes.id
                    AND (audit.action='entregar_oferta' OR (audit.action='flujo'
                    AND json_extract(audit.after,'$.workflow_status')='enviada'))
                )
                ORDER BY change.id LIMIT 1
            ) END AS first_delivery_deadline_change,
            (SELECT username FROM users WHERE id=quotes.estimator_id)
                AS estimator_name,
            {CLIENT_PRIMARY_ESTIMATOR_SQL} AS client_primary_estimator_id
            FROM quotes"""
            + where
            + " ORDER BY id DESC LIMIT ? OFFSET ?",
            [*attention_params, *parameters, page_size, (page - 1) * page_size],
        ).fetchall()

    active_filters = {key: value for key, value in filters.items() if value}
    filter_labels = {
        "vista": "Vista",
        "origen": "Origen",
        "q": "Búsqueda",
        "cliente": "Cliente",
        "vendedor": "Vendedor",
        "cotizador": "Cotizador",
        "estado": "Estado comercial",
        "request_status": "Estado solicitud",
        "timing": "Situación",
        "desde": "Desde",
        "hasta": "Hasta",
    }
    filter_display_values = {
        "vista": LIST_VIEWS[view],
        "origen": "Legado",
        "request_status": REQUEST_STATUS_LABELS.get(filters["request_status"], ""),
        "timing": "Atrasadas" if filters["timing"] == "atrasadas" else "",
    }
    active_filter_chips = []
    for key, value in active_filters.items():
        remaining = {name: item for name, item in active_filters.items() if name != key}
        active_filter_chips.append(
            {
                "label": filter_labels[key],
                "value": filter_display_values.get(key) or value,
                "remove_url": url_for("quotes.index", **remaining),
            }
        )
    previous_url = (
        url_for("quotes.index", page=page - 1, **active_filters) if page > 1 else None
    )
    next_url = (
        url_for("quotes.index", page=page + 1, **active_filters)
        if page < total_pages
        else None
    )
    listed_quotes = [load_quote(row) for row in raw_quotes]
    today = local_today()
    for quote in listed_quotes:
        if quote["target_date"]:
            quote["days_left"] = (quote["target_date"] - today).days
        quote["delivery_compliance"] = delivery_compliance(quote)
    return render_template(
        "index.html",
        quotes=listed_quotes,
        list_context=active_filters | ({"page": page} if page > 1 else {}),
        list_views=LIST_VIEWS,
        filters=filters,
        can_edit=editable,
        can_request_correction=can_request_correction,
        can_download_offer_pdf=can_download_offer_pdf,
        can_manage_commercial_status=can_manage_commercial_status,
        page=page,
        total=total,
        total_pages=total_pages,
        previous_url=previous_url,
        next_url=next_url,
        active_filter_chips=active_filter_chips,
    )


def recovery_state(user, kind, quote=None):
    quote_id = quote["id"] if quote else 0
    slot = f"{kind}:{quote_id}"
    with connection() as database:
        row = database.execute(
            "SELECT * FROM form_recovery WHERE user_id=? AND slot=?",
            (user["id"], slot),
        ).fetchone()
    return {
        "url": url_for("quotes.autosave", kind=kind, quote_id=quote_id),
        "version": quote["version"] if quote else 0,
        "revision": row["revision"] if row else "",
        "saved": row["saved_at"] if row else None,
        "payload": json.loads(row["payload"]) if row else None,
        "stale": bool(row and quote and row["base_version"] != quote["version"]),
    }


def clear_recovery(database, user, slot):
    # A successful write must never remove a newer copy from another tab.
    if revision := request.form.get("recovery_revision"):
        deleted = database.execute(
            "DELETE FROM form_recovery WHERE user_id=? AND slot=? AND revision=?",
            (user["id"], slot, revision),
        )
        if not deleted.rowcount:
            abort(409, "Otra pestaña modificó la copia. Abre el formulario de nuevo.")


@bp.post("/recovery/<kind>/<int:quote_id>")
@login_required
def autosave(kind, quote_id):
    user = current_user()
    if kind not in ("request", "commercial") or (not quote_id and kind != "request"):
        abort(404)
    slot = f"{kind}:{quote_id}"
    revision = request.form.get("recovery_revision", "")
    version = request.form.get("base_version", type=int)
    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        if quote_id:
            quote = database.execute(
                "SELECT * FROM quotes WHERE id=?", (quote_id,)
            ).fetchone()
            if not quote or not (
                editable(quote, user)
                or (kind == "request" and can_edit_request_draft(quote, user))
            ):
                abort(403)
            if version != quote["version"]:
                abort(409)
        elif version != 0:
            abort(400)
        if request.form.get("discard") == "1":
            if not revision:
                abort(400)
            clear_recovery(database, user, slot)
            return {"discarded": True}

        payload = request.form.get("payload", "")
        if len(payload) > 1_000_000:
            abort(413)
        try:
            fields = json.loads(payload)
        except ValueError:
            abort(400)
        if (
            not isinstance(fields, dict)
            or not fields
            or not all(
                key
                not in {
                    "csrf",
                    "version",
                    "intent",
                    "submission_key",
                    "recovery_revision",
                }
                and isinstance(values, list)
                and len(values) <= 100
                and all(isinstance(value, str) for value in values)
                for key, values in fields.items()
            )
        ):
            abort(400)
        saved = iso()
        token = secrets.token_hex(16)
        if revision:
            result = database.execute(
                """UPDATE form_recovery SET revision=?,payload=?,saved_at=?
                WHERE user_id=? AND slot=? AND revision=? AND base_version=?""",
                (token, payload, saved, user["id"], slot, revision, version),
            )
        else:
            result = database.execute(
                """INSERT INTO form_recovery
                (user_id,slot,base_version,revision,payload,saved_at)
                VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,slot) DO NOTHING""",
                (user["id"], slot, version, token, payload, saved),
            )
        if not result.rowcount:
            abort(409)
    return {"revision": token, "saved": saved}


@bp.route("/new", methods=["GET", "POST"])
@login_required
def create():
    user = current_user()
    available_statuses = allowed_statuses("", user, creating=True)
    if request.method == "POST":
        submission_key = request.form.get("submission_key") or None
        if submission_key and not re.fullmatch("[a-f0-9]{32}", submission_key):
            abort(400)
        save_draft = request.form.get("intent") == "review"
        data = form_data(validate=False)
        data["solicitud"] = local_today().isoformat()
        if data["estado"] and data["estado"] not in STATUSES:
            abort(400, "Estado de cotización inválido")
        data["estado"] = ""
        submitted_quote_type = bool(data["tipo_cotizacion"])
        data["tipo_cotizacion"] = data["tipo_cotizacion"] or "Comercial"
        with connection() as database:
            client_id, client_name = resolve_request_client(
                database, user, data["cliente"]
            )
            contact = request_contact_data(database, client_id)
            try:
                collaboration = parse_request_collaboration(
                    request.form, database, user["id"]
                )
            except ValueError as error:
                abort(400, str(error))
        data["client_contact_position"] = contact["position"]
        data["cliente"] = client_name
        validate_quote_data(data)
        if submitted_quote_type:
            try:
                validate_catalog_selections(data)
            except ValueError as error:
                abort(400, str(error))
        data["vendedor"] = user["display_name"]
        due_date = _validated_due_date(
            request.form.get("due_date", "").strip(), data["solicitud"]
        )
        if data["estado"] and data["estado"] not in available_statuses:
            abort(400, "Estado inicial no permitido")
        timestamp = iso()
        serialized = json.dumps(data, ensure_ascii=False)
        initial_uploads = request.files.getlist("files")
        legacy_upload = request.files.get("file")
        if legacy_upload and legacy_upload.filename:
            initial_uploads.append(legacy_upload)
        attachments = store_attachments(initial_uploads, max_files=5)
        try:
            with connection() as database:
                database.execute("BEGIN IMMEDIATE")
                if submission_key:
                    existing = database.execute(
                        "SELECT id FROM quotes WHERE owner_id=? AND submission_key=?",
                        (user["id"], submission_key),
                    ).fetchone()
                    if existing:
                        for attachment in attachments:
                            remove_attachment(attachment)
                        return redirect(
                            url_for("quotes.detail", quote_id=existing["id"])
                        )
                clear_recovery(database, user, "request:0")
                contact_id = save_request_contact(
                    database, client_id, contact, timestamp
                )
                cursor = database.execute(
                    """INSERT INTO quotes(
                    number,owner_id,created_at,last_user_edit_at,data,fingerprint,
                    request_status,due_date,client_id,client_contact_name,
                    client_email,client_phone,client_contact_id
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        f"TEMP-{secrets.token_hex(8)}",
                        user["id"],
                        timestamp,
                        timestamp,
                        serialized,
                        quote_fingerprint(data),
                        "borrador_solicitud" if save_draft else "pendiente_asignacion",
                        due_date,
                        client_id,
                        contact["full_name"],
                        contact["email"],
                        contact["phone"],
                        contact_id,
                    ),
                )
                quote_id = cursor.lastrowid
                save_request_collaboration(database, quote_id, collaboration, timestamp)
                if not save_draft and client_id is not None:
                    database.execute(
                        """UPDATE quotes SET target_estimator_id=(
                            SELECT ce.user_id FROM client_estimators ce
                            JOIN users ON users.id=ce.user_id
                            JOIN quote_estimators qe ON qe.user_id=ce.user_id
                            WHERE ce.client_id=? AND ce.is_primary=1
                                AND users.is_active=1
                        ) WHERE id=?""",
                        (client_id, quote_id),
                    )
                correlative = next_correlative(database)
                number = quote_number("SOL", correlative)
                database.execute(
                    """UPDATE quotes SET number=?,correlative=?,submission_key=?
                    WHERE id=?""",
                    (number, correlative, submission_key, quote_id),
                )
                if not save_draft:
                    enqueue_advance_notification(
                        database,
                        quote_id,
                        timestamp,
                        "request_received",
                        "Solicitud recibida",
                    )
                database.execute(
                    """INSERT INTO audit(
                    quote_id,user_id,action,at,before,after
                    ) VALUES(?,?,?,?,?,?)""",
                    (
                        quote_id,
                        user["id"],
                        "guardar_borrador_solicitud"
                        if save_draft
                        else "crear_solicitud",
                        timestamp,
                        None,
                        serialized,
                    ),
                )
                for attachment in attachments:
                    insert_attachment(database, quote_id, user["id"], attachment)
                snapshot_quote(database, quote_id, user["id"])
        except Exception:
            for attachment in attachments:
                remove_attachment(attachment)
            raise
        flash(
            "Borrador guardado" if save_draft else "Solicitud de cotización registrada"
        )
        return redirect(url_for("quotes.detail", quote_id=quote_id))
    catalogs = active_catalog_options()
    with connection() as database:
        recommended_forms = database.execute(
            "SELECT id,title,original_name FROM library_forms "
            "ORDER BY lower(title),id DESC"
        ).fetchall()
        shared_sellers, technical_users = collaboration_options(database, user["id"])
    return render_template(
        "form.html",
        recovery=recovery_state(user, "request"),
        submission_key=secrets.token_hex(16),
        q=None,
        values={
            "solicitud": local_today().isoformat(),
            "vendedor": user["display_name"],
            "due_date": "",
        },
        title="Nueva solicitud de cotización",
        allowed_statuses=available_statuses,
        is_request_form=True,
        catalogs=catalogs,
        client_options=request_clients(user),
        contact_options=request_client_contacts(user),
        quote_types=catalogs["tipo_cotizacion"],
        recommended_forms=recommended_forms,
        shared_sellers=shared_sellers,
        technical_users=technical_users,
        collaboration=None,
    )


@bp.route("/quote/<int:quote_id>")
@login_required
def detail(quote_id):
    quote = get_quote(quote_id)
    user = current_user()
    if not can_access_quote(quote, user):
        abort(403)
    with connection() as database:
        audit_rows = database.execute(
            """SELECT audit.*,users.username FROM audit
            LEFT JOIN users ON users.id=audit.user_id
            WHERE quote_id=? ORDER BY audit.id DESC LIMIT 100""",
            (quote_id,),
        ).fetchall()
        timeline_rows = database.execute(
            """SELECT audit.action,audit.at,audit.user_id,users.username,
                      CASE WHEN audit.action IN (
                          'editar','reasignar_solicitud','derivar_solicitud'
                      )
                           THEN audit.before END AS before,
                      CASE WHEN audit.action IN (
                               'editar','flujo','tomar_solicitud',
                               'reasignar_solicitud','derivar_solicitud'
                           )
                           THEN audit.after END AS after
            FROM audit LEFT JOIN users ON users.id=audit.user_id
            WHERE audit.quote_id=? AND audit.action IN (
                'crear_solicitud','enviar_solicitud','retirar_solicitud','importar',
                'tomar_solicitud','reasignar_solicitud','derivar_solicitud',
                'editar','editar_solicitud','editar_datos_comerciales',
                'guardar_datos_comerciales','editar_comercial','flujo',
                'entregar_oferta','solicitar_correccion'
            )
            ORDER BY audit.at,audit.id""",
            (quote_id,),
        ).fetchall()
        commercial = get_commercial(database, quote_id)
        items = get_items(database, quote_id)
        comments = database.execute(
            """SELECT quote_comments.*,users.username FROM quote_comments
            LEFT JOIN users ON users.id=quote_comments.user_id
            WHERE quote_id=? ORDER BY quote_comments.id DESC""",
            (quote_id,),
        ).fetchall()
        attachments = database.execute(
            """SELECT quote_attachments.*,users.username,
            CASE WHEN integration_quote_attachments.id IS NOT NULL
                THEN 'Portal de Oportunidades'
                ELSE COALESCE(users.username,'Sistema') END AS source_label,
            CASE WHEN integration_quote_attachments.id IS NOT NULL
                THEN 1 ELSE 0 END AS is_integrated
            FROM quote_attachments
            LEFT JOIN users ON users.id=quote_attachments.user_id
            LEFT JOIN integration_quote_attachments
              ON integration_quote_attachments.attachment_id=quote_attachments.id
            WHERE quote_attachments.quote_id=? ORDER BY quote_attachments.id DESC""",
            (quote_id,),
        ).fetchall()
        versions = database.execute(
            """SELECT quote_versions.version,quote_versions.created_at,users.username
            FROM quote_versions LEFT JOIN users ON users.id=quote_versions.user_id
            WHERE quote_id=? ORDER BY quote_versions.version DESC""",
            (quote_id,),
        ).fetchall()
        deliveries = database.execute(
            """SELECT quote_deliveries.*,quote_attachments.original_name,
            quote_attachments.size,users.username
            FROM quote_deliveries
            JOIN quote_attachments
            ON quote_attachments.id=quote_deliveries.attachment_id
            LEFT JOIN users ON users.id=quote_deliveries.delivered_by
            WHERE quote_deliveries.quote_id=?
            ORDER BY quote_deliveries.id DESC""",
            (quote_id,),
        ).fetchall()
        estimators = (
            database.execute(
                """SELECT users.id,users.username,users.email,
                COALESCE(NULLIF(trim(users.first_name || ' ' || users.last_name), ''),
                    users.username) AS display_name FROM quote_estimators
                JOIN users ON users.id=quote_estimators.user_id
                WHERE users.is_active=1 ORDER BY display_name"""
            ).fetchall()
            if user["role"] == "admin"
            else []
        )
        transfer_estimators = (
            database.execute(
                """SELECT users.id,users.email,
                COALESCE(NULLIF(trim(users.first_name || ' ' || users.last_name), ''),
                    users.username) AS display_name
                FROM quote_estimators
                JOIN users ON users.id=quote_estimators.user_id
                WHERE users.is_active=1 AND users.id!=?
                ORDER BY display_name""",
                (user["id"],),
            ).fetchall()
            if user["role"] == "cotizador"
            and (
                quote["target_estimator_id"] == user["id"]
                or quote["estimator_id"] == user["id"]
            )
            and quote["request_status"] in ("pendiente_asignacion", "en_cotizacion")
            else []
        )
        can_withdraw = can_return_request_to_draft(database, quote, user)
    milestones, durations, assignment = build_quote_timeline(
        timeline_rows, quote["request_status"], quote["workflow_status"]
    )
    transfer = None
    for row in reversed(timeline_rows):
        if row["action"] in ("retirar_solicitud", "enviar_solicitud"):
            break
        if row["action"] == "derivar_solicitud":
            after = json.loads(row["after"] or "{}")
            before = json.loads(row["before"] or "{}")
            if after.get("estimator_id") == quote["target_estimator_id"]:
                transfer = {
                    "at": row["at"],
                    "actor": row["username"] or "Usuario sin registro",
                    "previous_estimator": row["username"]
                    if before.get("estimator_id") is not None
                    else None,
                    "recipient": quote["target_estimator_name"]
                    or after.get("estimator")
                    or "Cotizador sin registro",
                }
            break
    if not assignment or assignment["estimator"] != quote["estimator_username"]:
        assignment = {"action": None, "at": quote["taken_at"], "actor": None}
    assignment_labels = {
        "tomar_solicitud": "Tomada",
        "reasignar_solicitud": "Asignado desde",
    }
    return render_template(
        "detail.html",
        list_back=url_for(
            "quotes.index",
            **{k: request.args[k] for k in LIST_KEYS if request.args.get(k)},
        ),
        q=load_quote(quote),
        audit_events=build_audit_events(audit_rows),
        milestones=milestones,
        durations=durations,
        assignment=assignment,
        transfer=transfer,
        assignment_label=assignment_labels.get(
            assignment["action"], "Responsable desde"
        ),
        can_edit=editable(quote, user) or can_edit_request_draft(quote, user),
        can_withdraw=can_withdraw,
        can_request_correction=can_request_correction(quote, user),
        can_download_offer_pdf=can_download_offer_pdf(quote, user),
        can_request_approval=can_request_approval(quote, user),
        commercial=commercial,
        items=items,
        comments=comments,
        attachments=attachments,
        versions=versions,
        deliveries=deliveries,
        estimators=estimators,
        transfer_estimators=transfer_estimators,
        can_manage_commercial_status=can_manage_commercial_status(quote, user),
    )


@bp.route("/quote/<int:quote_id>/take", methods=["POST"])
@login_required
def take_request(quote_id):
    user = current_user()
    if user["role"] != "cotizador":
        abort(403)
    timestamp = iso()
    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        cursor = database.execute(
            f"""UPDATE quotes SET estimator_id=?,taken_at=?,
            request_status='en_cotizacion'
            WHERE id=? AND request_status='pendiente_asignacion'
            AND estimator_id IS NULL AND workflow_status!='rechazada'
            AND (target_estimator_id=? OR {OPEN_ESTIMATOR_REQUEST_SQL})""",
            (user["id"], timestamp, quote_id, user["id"]),
        )
        if cursor.rowcount != 1:
            quote = database.execute(
                f"""SELECT client_id,target_estimator_id,estimator_id,
                request_status,workflow_status,
                {CLIENT_PRIMARY_ESTIMATOR_SQL} AS client_primary_estimator_id
                FROM quotes WHERE id=?""",
                (quote_id,),
            ).fetchone()
            if not quote:
                abort(404)
            if quote["target_estimator_id"] != user["id"] and not (
                quote["target_estimator_id"] is None
                and quote["client_primary_estimator_id"] is None
            ):
                abort(403, "Esta solicitud está dirigida a otro cotizador")
            abort(409, "La solicitud ya no está pendiente para tomar")
        database.execute(
            """INSERT INTO audit(quote_id,user_id,action,at,before,after)
            VALUES(?,?,?,?,?,?)""",
            (
                quote_id,
                user["id"],
                "tomar_solicitud",
                timestamp,
                json.dumps(
                    {
                        "estimator": "",
                        "request_status": "pendiente_asignacion",
                    }
                ),
                json.dumps(
                    {
                        "estimator": user["username"],
                        "request_status": "en_cotizacion",
                    }
                ),
            ),
        )
        enqueue_quote_status_event(database, quote_id)
        enqueue_advance_notification(
            database, quote_id, timestamp, "request_assigned", "En cotización"
        )
    flash("Solicitud asignada correctamente")
    return redirect(url_for("quotes.detail", quote_id=quote_id))


@bp.post("/quote/<int:quote_id>/transfer")
@login_required
def transfer_request(quote_id):
    user = current_user()
    if user["role"] != "cotizador":
        abort(403)
    try:
        recipient_id = int(request.form.get("estimator_id", ""))
    except ValueError:
        abort(400, "Elige un cotizador")
    if recipient_id == user["id"]:
        abort(400, "Elige otro cotizador")
    timestamp = iso()
    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        quote = database.execute(
            "SELECT * FROM quotes WHERE id=?", (quote_id,)
        ).fetchone()
        if not quote:
            abort(404)
        if (
            quote["workflow_status"] != "borrador"
            or quote["request_status"] not in ("pendiente_asignacion", "en_cotizacion")
            or (
                quote["target_estimator_id"] != user["id"]
                and quote["estimator_id"] != user["id"]
            )
        ):
            abort(403, "Esta solicitud no está bajo tu responsabilidad")
        recipient = database.execute(
            """SELECT users.id,users.username FROM users
            JOIN quote_estimators ON quote_estimators.user_id=users.id
            WHERE users.id=? AND users.is_active=1""",
            (recipient_id,),
        ).fetchone()
        if not recipient:
            abort(400, "El cotizador seleccionado no está disponible")
        database.execute(
            """UPDATE quotes SET target_estimator_id=?,estimator_id=NULL,
            taken_at=NULL,request_status='pendiente_asignacion' WHERE id=?""",
            (recipient_id, quote_id),
        )
        database.execute(
            """INSERT INTO audit(quote_id,user_id,action,at,before,after)
            VALUES(?,?,?,?,?,?)""",
            (
                quote_id,
                user["id"],
                "derivar_solicitud",
                timestamp,
                json.dumps(
                    {
                        "estimator_id": quote["estimator_id"],
                        "target_estimator_id": quote["target_estimator_id"],
                    }
                ),
                json.dumps(
                    {
                        "estimator_id": recipient_id,
                        "estimator": recipient["username"],
                        "request_status": "pendiente_asignacion",
                    },
                    ensure_ascii=False,
                ),
            ),
        )
        enqueue_quote_status_event(database, quote_id)
        enqueue_advance_notification(
            database,
            quote_id,
            timestamp,
            "request_assignment_changed",
            "Pendiente de aceptación",
        )
    flash("Solicitud derivada. El cotizador recibirá la alerta para tomarla")
    return redirect(url_for("quotes.index"))


@bp.route("/quote/<int:quote_id>/commercial-status", methods=["POST"])
@login_required
def update_commercial_status(quote_id):
    quote = get_quote(quote_id)
    user = current_user()
    if not can_manage_commercial_status(quote, user):
        abort(403)

    new_status = request.form.get("estado", "").strip()
    if new_status not in SELLER_COMMERCIAL_STATUSES:
        abort(400, "Estado comercial inválido")
    justification = request.form.get("justificacion", "").strip()

    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        fresh = database.execute(
            "SELECT * FROM quotes WHERE id=?", (quote_id,)
        ).fetchone()
        if not fresh:
            abort(404)
        data = json.loads(fresh["data"])
        old_status = data.get("estado", "")
        if not can_manage_commercial_status(fresh, user):
            abort(409, "La cotización ya no permite cambios de estado comercial")
        if new_status == old_status:
            flash("El estado comercial no cambió")
            return redirect(url_for("quotes.detail", quote_id=quote_id))
        if not justification:
            if new_status == "Ganada":
                abort(400, "Debe ingresar la orden de compra")
            abort(400, "Debe justificar el cambio de estado comercial")

        updated_data = data | {"estado": new_status}
        audit_detail = {"estado": new_status}
        if new_status == "Ganada":
            updated_data["orden_compra"] = justification[:1000]
            audit_detail["orden_compra"] = justification[:1000]
        else:
            audit_detail["justificacion"] = justification[:1000]
        serialized = json.dumps(updated_data, ensure_ascii=False)
        database.execute(
            "UPDATE quotes SET data=?,fingerprint=? WHERE id=?",
            (serialized, quote_fingerprint(updated_data), quote_id),
        )
        if new_status in ("Ganada", "Perdida", "Anulada"):
            enqueue_advance_notification(
                database, quote_id, iso(), "commercial_result", new_status
            )
        database.execute(
            """INSERT INTO audit(quote_id,user_id,action,at,before,after)
            VALUES(?,?,?,?,?,?)""",
            (
                quote_id,
                user["id"],
                "cambiar_estado_comercial",
                iso(),
                json.dumps({"estado": old_status}, ensure_ascii=False),
                json.dumps(audit_detail, ensure_ascii=False),
            ),
        )
    flash(f"Estado comercial actualizado a {new_status}")
    return redirect(url_for("quotes.detail", quote_id=quote_id))


@bp.post("/quote/<int:quote_id>/submission")
@login_required
def change_submission(quote_id):
    user = current_user()
    action = request.form.get("action")
    if action not in ("submit", "withdraw"):
        abort(400)
    version = request.form.get("version", type=int)
    if version is None:
        abort(400)
    submitting = action == "submit"
    target = "pendiente_asignacion" if submitting else "borrador_solicitud"
    event = "enviar_solicitud" if submitting else "retirar_solicitud"
    timestamp = iso()
    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        quote = database.execute(
            "SELECT * FROM quotes WHERE id=?", (quote_id,)
        ).fetchone()
        if not quote:
            abort(404)
        allowed = (
            can_edit_request_draft(quote, user)
            if submitting
            else can_return_request_to_draft(database, quote, user)
        )
        if not allowed:
            abort(403)
        previous = quote["request_status"]
        updated = database.execute(
            """UPDATE quotes
            SET request_status=?,request_submitted_at=?,version=version+1,
                estimator_id=NULL,taken_at=NULL,
                target_estimator_id=CASE WHEN ? THEN (
                    SELECT ce.user_id FROM client_estimators ce
                    JOIN users ON users.id=ce.user_id
                    JOIN quote_estimators qe ON qe.user_id=ce.user_id
                    WHERE ce.client_id=quotes.client_id AND ce.is_primary=1
                      AND users.is_active=1
                ) ELSE NULL END
            WHERE id=? AND request_status=?
                AND workflow_status='borrador' AND version=?""",
            (
                target,
                timestamp if submitting else None,
                submitting,
                quote_id,
                previous,
                version,
            ),
        )
        if updated.rowcount != 1:
            abort(409, "La solicitud cambió. Revisa su estado antes de continuar.")
        if submitting:
            enqueue_advance_notification(
                database, quote_id, timestamp, "request_received", "Solicitud recibida"
            )
        database.execute(
            """INSERT INTO audit(quote_id,user_id,action,at,before,after)
            VALUES(?,?,?,?,?,?)""",
            (
                quote_id,
                user["id"],
                event,
                timestamp,
                json.dumps({"request_status": previous}),
                json.dumps({"request_status": target}),
            ),
        )
        snapshot_quote(database, quote_id, user["id"])
    flash(
        "Solicitud enviada a cotización"
        if action == "submit"
        else "Solicitud devuelta a borrador"
    )
    if submitting or quote["owner_id"] == user["id"]:
        return redirect(url_for("quotes.detail", quote_id=quote_id))
    return redirect(url_for("quotes.index"))


@bp.route("/quote/<int:quote_id>/reassign", methods=["POST"])
@login_required
def reassign_request(quote_id):
    user = current_user()
    if user["role"] != "admin":
        abort(403)
    raw_estimator_id = request.form.get("estimator_id", "").strip()
    try:
        estimator_id = int(raw_estimator_id) if raw_estimator_id else None
    except ValueError:
        abort(400, "Cotizador inválido")
    timestamp = iso()
    with connection() as database:
        database.execute("BEGIN IMMEDIATE")
        quote = database.execute(
            """SELECT quotes.*,
            (SELECT username FROM users WHERE id=quotes.estimator_id)
            AS estimator_name FROM quotes WHERE quotes.id=?""",
            (quote_id,),
        ).fetchone()
        if not quote:
            abort(404)
        if quote["request_status"] == "borrador_solicitud":
            abort(409, "El vendedor todavía no ha enviado la solicitud")
        if quote["workflow_status"] == "rechazada":
            abort(403, "La cotización fue cerrada por rechazo")
        estimator = None
        if estimator_id is not None:
            estimator = database.execute(
                """SELECT users.id,users.username FROM quote_estimators
                JOIN users ON users.id=quote_estimators.user_id
                WHERE users.id=? AND users.is_active=1""",
                (estimator_id,),
            ).fetchone()
            if not estimator:
                abort(400, "El usuario seleccionado no es cotizador")
        primary = database.execute(
            """SELECT ce.user_id FROM client_estimators ce
            JOIN users ON users.id=ce.user_id
            JOIN quote_estimators qe ON qe.user_id=ce.user_id
            WHERE ce.client_id=? AND ce.is_primary=1 AND users.is_active=1""",
            (quote["client_id"],),
        ).fetchone()
        new_target_id = (
            estimator_id if estimator else (primary["user_id"] if primary else None)
        )
        if estimator_id == quote["estimator_id"] and (
            new_target_id == quote["target_estimator_id"]
        ):
            return redirect(url_for("quotes.detail", quote_id=quote_id))
        new_status = "en_cotizacion" if estimator else "pendiente_asignacion"
        database.execute(
            """UPDATE quotes SET estimator_id=?,taken_at=?,request_status=?,
            target_estimator_id=?
            WHERE id=?""",
            (
                estimator["id"] if estimator else None,
                timestamp if estimator else None,
                new_status,
                new_target_id,
                quote_id,
            ),
        )
        database.execute(
            """INSERT INTO audit(quote_id,user_id,action,at,before,after)
            VALUES(?,?,?,?,?,?)""",
            (
                quote_id,
                user["id"],
                "reasignar_solicitud",
                timestamp,
                json.dumps(
                    {
                        "estimator": quote["estimator_name"] or "",
                        "request_status": quote["request_status"],
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "estimator": estimator["username"] if estimator else "",
                        "request_status": new_status,
                    },
                    ensure_ascii=False,
                ),
            ),
        )
        enqueue_quote_status_event(database, quote_id)
        enqueue_advance_notification(
            database, quote_id, timestamp, "request_assignment_changed", new_status
        )
    flash("Asignación actualizada")
    return redirect(url_for("quotes.detail", quote_id=quote_id))


@bp.route("/quote/<int:quote_id>/edit", methods=["GET", "POST"])
@login_required
def edit(quote_id):
    quote = get_quote(quote_id)
    user = current_user()
    if not (editable(quote, user) or can_edit_request_draft(quote, user)):
        abort(
            403,
            "Edición restringida: ventana de 24 horas vencida o usuario no autorizado",
        )
    current_data = json.loads(quote["data"])
    if request.method == "POST":
        request_only_fields = {
            "recovery_revision",
            "csrf",
            "version",
            "solicitud",
            "due_date",
            "client_id",
            "cliente",
            "descripcion",
            "client_contact_name",
            "client_email",
            "client_phone",
            "client_contact_id",
            "client_contact_position",
            "tipo_cotizacion",
            "business_shared",
            "shared_user_id",
            "shared_percent",
            "technical_support_user_id",
        }
        is_draft = quote["request_status"] == "borrador_solicitud"
        is_simple_request = quote["request_status"] in (
            "borrador_solicitud",
            "pendiente_asignacion",
        ) and set(request.form).issubset(request_only_fields)
        if is_draft and not is_simple_request:
            abort(400)
        data = form_data(validate=not is_simple_request)
        data["solicitud"] = current_data.get("solicitud", "")
        submitted_quote_type = bool(data["tipo_cotizacion"])
        data["tipo_cotizacion"] = (
            data["tipo_cotizacion"]
            or current_data.get("tipo_cotizacion")
            or "Comercial"
        )
        for key in COMMERCIAL_SUMMARY_FIELDS:
            data[key] = current_data.get(key, "")
        data["vendedor"] = current_data.get("vendedor", "")
        selected_client_id = quote["client_id"]
        client_contact_name = quote["client_contact_name"]
        client_email = quote["client_email"]
        client_phone = quote["client_phone"]
        contact_id = quote["client_contact_id"]
        data["client_contact_position"] = current_data.get(
            "client_contact_position", ""
        )
        if is_simple_request:
            with connection() as database:
                selected_client_id, client_name = resolve_request_client(
                    database, user, data["cliente"]
                )
                contact = request_contact_data(database, selected_client_id)
            client_contact_name = contact["full_name"]
            client_email = contact["email"]
            client_phone = contact["phone"]
            data = current_data | {
                "solicitud": current_data.get("solicitud", ""),
                "vendedor": current_data.get("vendedor", user["username"]),
                "cliente": client_name,
                "descripcion": data["descripcion"],
                "tipo_cotizacion": data["tipo_cotizacion"],
                "client_contact_position": contact["position"],
            }
            validate_quote_data(data)
        if "abb_sheets" in current_data:
            data["abb_sheets"] = current_data["abb_sheets"]
        catalog_previous = dict(current_data)
        if not submitted_quote_type:
            catalog_previous["tipo_cotizacion"] = data["tipo_cotizacion"]
        try:
            validate_catalog_selections(data, catalog_previous)
        except ValueError as error:
            abort(400, str(error))
        due_date = (
            _validated_due_date(
                request.form.get("due_date", "").strip(), data["solicitud"]
            )
            if "due_date" in request.form
            else quote["due_date"]
        )
        try:
            submitted_version = int(request.form.get("version", ""))
        except ValueError:
            abort(400, "Versión de cotización inválida")
        timestamp = iso()
        serialized = json.dumps(data, ensure_ascii=False)
        with connection() as database:
            database.execute("BEGIN IMMEDIATE")
            fresh = database.execute(
                "SELECT * FROM quotes WHERE id=?", (quote_id,)
            ).fetchone()
            if not (editable(fresh, user) or can_edit_request_draft(fresh, user)):
                abort(403, "Plazo vencido al guardar")
            if submitted_version != fresh["version"]:
                return (
                    render_template(
                        "conflict.html",
                        q=load_quote(fresh),
                        submitted=data,
                    ),
                    409,
                )
            clear_recovery(database, user, f"request:{quote_id}")
            fresh_data = json.loads(fresh["data"])
            validate_status_transition(
                fresh_data.get("estado", ""), data.get("estado", ""), user
            )
            last_user_edit_at = (
                timestamp if user["role"] == "usuario" else fresh["last_user_edit_at"]
            )
            if is_simple_request:
                contact_id = save_request_contact(
                    database, selected_client_id, contact, timestamp
                )
                collaboration = None
                if any(
                    key in request.form
                    for key in (
                        "business_shared",
                        "shared_user_id",
                        "shared_percent",
                        "technical_support_user_id",
                    )
                ):
                    try:
                        collaboration = parse_request_collaboration(
                            request.form, database, user["id"]
                        )
                    except ValueError as error:
                        abort(400, str(error))
            cursor = database.execute(
                """UPDATE quotes SET data=?,last_user_edit_at=?,due_date=?,client_id=?,
                client_contact_name=?,client_email=?,client_phone=?,client_contact_id=?,
                version=version+1,fingerprint=?,workflow_status='borrador',
                approved_by=NULL,approved_at=NULL,approved_version=NULL,sent_at=NULL,
                request_status=CASE
                    WHEN request_status='entregada' AND estimator_id IS NOT NULL
                    THEN 'en_cotizacion'
                    WHEN request_status='entregada' THEN 'registrada'
                    ELSE request_status END
                WHERE id=? AND version=?""",
                (
                    serialized,
                    last_user_edit_at,
                    due_date,
                    selected_client_id,
                    client_contact_name,
                    client_email,
                    client_phone,
                    contact_id,
                    quote_fingerprint(data),
                    quote_id,
                    submitted_version,
                ),
            )
            if cursor.rowcount != 1:
                abort(409, "La cotización cambió durante el guardado")
            if is_simple_request and collaboration is not None:
                save_request_collaboration(database, quote_id, collaboration, timestamp)
            audit_action = "editar_solicitud"
            if fresh["request_status"] not in (
                "borrador_solicitud",
                "pendiente_asignacion",
            ):
                previous = json.loads(fresh["data"])
                general_fields = (*FIELD_LABELS, "tipo_cotizacion")
                changed = any(
                    data.get(key, "") != previous.get(key, "")
                    for key in general_fields
                    if key not in GENERAL_EDIT_READ_ONLY_FIELDS
                )
                audit_action = (
                    "editar_datos_comerciales"
                    if changed
                    else "guardar_datos_comerciales"
                )
            database.execute(
                """INSERT INTO audit(
                quote_id,user_id,action,at,before,after
                ) VALUES(?,?,?,?,?,?)""",
                (
                    quote_id,
                    user["id"],
                    audit_action,
                    timestamp,
                    fresh["data"],
                    serialized,
                ),
            )
            if due_date != fresh["due_date"]:
                database.execute(
                    """INSERT INTO audit(
                    quote_id,user_id,action,at,before,after
                    ) VALUES(?,?,?,?,?,?)""",
                    (
                        quote_id,
                        user["id"],
                        "actualizar_plazo",
                        timestamp,
                        json.dumps({"due_date": fresh["due_date"]}),
                        json.dumps({"due_date": due_date}),
                    ),
                )
            snapshot_quote(database, quote_id, user["id"])
        flash("Cotización actualizada")
        return redirect(url_for("quotes.detail", quote_id=quote_id))
    catalogs = active_catalog_options()
    is_request_form = quote["request_status"] in (
        "borrador_solicitud",
        "pendiente_asignacion",
    )
    technical_responsibles = []
    shared_sellers = []
    technical_users = []
    collaboration = None
    if is_request_form:
        with connection() as database:
            shared_sellers, technical_users = collaboration_options(
                database, quote["owner_id"]
            )
            collaboration = get_commercial(database, quote_id)
    if not is_request_form:
        with connection() as database:
            technical_responsibles = database.execute(
                """SELECT DISTINCT
                    COALESCE(NULLIF(trim(first_name || ' ' || last_name), ''),
                        username) AS display_name
                FROM users WHERE is_active=1 ORDER BY display_name"""
            ).fetchall()
    return render_template(
        "form.html",
        recovery=recovery_state(user, "request", quote),
        q=load_quote(quote),
        values=current_data
        | {
            "due_date": quote["due_date"] or "",
            "client_contact_name": quote["client_contact_name"],
            "client_email": quote["client_email"],
            "client_phone": quote["client_phone"],
        },
        title="Editar " + quote["number"],
        fields=[FIELDS_BY_KEY[key] for key in GENERAL_EDIT_FIELD_ORDER],
        is_request_form=is_request_form,
        technical_responsibles=technical_responsibles,
        catalogs=catalogs,
        client_options=request_clients(user, quote["client_id"]),
        contact_options=request_client_contacts(user),
        quote_types=catalogs["tipo_cotizacion"],
        shared_sellers=shared_sellers,
        technical_users=technical_users,
        collaboration=collaboration,
    )


@bp.route("/export")
@login_required
def export():
    from openpyxl import Workbook

    user = current_user()
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Cotizaciones"
    sheet.append(
        ["Número", "Tipo de cotización"]
        + [label for _, label, _ in FIELDS]
        + [
            "Nombre contacto cliente",
            "Correo cliente",
            "Teléfono cliente",
            "Estado solicitud",
            "Fecha límite",
            "Creado (hora Santiago)",
            "Última edición (hora Santiago)",
            "Versión",
            "Negocio compartido con",
            "Porcentaje compartido %",
            "Apoyo Técnico PM",
        ]
    )
    export_query = """SELECT quotes.*,
        COALESCE(quote_commercial.shared_percent, '') AS shared_percent,
        COALESCE(NULLIF(trim(shared_user.first_name || ' ' ||
            shared_user.last_name), ''),
            shared_user.username, '') AS shared_user_name,
        COALESCE(NULLIF(trim(technical_user.first_name || ' ' ||
            technical_user.last_name), ''),
            technical_user.username, '') AS technical_support_user_name
        FROM quotes
        LEFT JOIN quote_commercial ON quote_commercial.quote_id=quotes.id
        LEFT JOIN users AS shared_user
        ON shared_user.id=quote_commercial.shared_user_id
        LEFT JOIN users AS technical_user
        ON technical_user.id=quote_commercial.technical_support_user_id"""
    with connection() as database:
        if user["role"] in ("admin", "cotizador"):
            rows = database.execute(
                export_query + " WHERE (quotes.request_status!='borrador_solicitud'"
                " OR quotes.owner_id=?) ORDER BY quotes.id",
                (user["id"],),
            ).fetchall()
        else:
            seller_condition, seller_parameters = seller_scope_sql(user)
            rows = database.execute(
                export_query
                + " WHERE "
                + seller_condition
                + " AND (quotes.request_status!='borrador_solicitud'"
                " OR quotes.owner_id=?)"
                " ORDER BY quotes.id",
                [*seller_parameters, user["id"]],
            ).fetchall()
    for quote in rows:
        data = json.loads(quote["data"])
        sheet.append(
            [quote["number"], excel_safe(data.get("tipo_cotizacion", ""))]
            + [
                excel_safe(
                    format_local_date(data.get(key, ""))
                    if key in ("solicitud", "fecha") and data.get(key)
                    else data.get(key, "")
                )
                for key, _, _ in FIELDS
            ]
            + [
                excel_safe(quote["client_contact_name"]),
                excel_safe(quote["client_email"]),
                excel_safe(quote["client_phone"]),
                REQUEST_STATUS_LABELS.get(
                    quote["request_status"], quote["request_status"]
                ),
                format_local_date(quote["due_date"]) if quote["due_date"] else "",
                format_local_datetime(quote["created_at"]),
                format_local_datetime(quote["last_user_edit_at"]),
                quote["version"],
                excel_safe(quote["shared_user_name"]),
                quote["shared_percent"],
                excel_safe(quote["technical_support_user_name"]),
            ]
        )
    content = BytesIO()
    workbook.save(content)
    workbook.close()
    content.seek(0)
    return send_file(
        content,
        as_attachment=True,
        download_name="cotizaciones_ITS.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

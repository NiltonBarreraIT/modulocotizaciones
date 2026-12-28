import json
import re
from collections import Counter, defaultdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from flask import Blueprint, abort, render_template, request

from .auth import current_user, login_required
from .constants import STATUSES
from .db import connection, now
from .deadlines import ACTIVE_DUE_STATUSES, local_today, quote_timing
from .quotes import (
    belongs_to_seller,
    can_manage_commercial_status,
    editable,
    is_legacy_quote,
)

bp = Blueprint("dashboard", __name__)


def _positive_decimal(value):
    try:
        amount = Decimal(str(value or "0"))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and amount > 0 else None


def _approval_clp_breakdown(quote):
    if quote.get("currency") != "CLP":
        return None
    try:
        total = Decimal(str(quote.get("total") or ""))
        profit_percent = Decimal(str(quote.get("profit_percent") or ""))
    except InvalidOperation:
        return None
    if (
        not total.is_finite()
        or not profit_percent.is_finite()
        or total < 0
        or profit_percent < 0
    ):
        return None
    peso = Decimal("1")
    final_clp = total.quantize(peso, rounding=ROUND_HALF_UP)
    cost_clp = (total / (Decimal("1") + profit_percent / Decimal("100"))).quantize(
        peso, rounding=ROUND_HALF_UP
    )
    return {
        "cost_clp": cost_clp,
        "profit_clp": final_clp - cost_clp,
        "final_clp": final_clp,
    }


def _display_amount(quote):
    commercial_total = _positive_decimal(quote.get("total"))
    if commercial_total is not None and quote.get("currency"):
        return quote["currency"], commercial_total
    for currency, key in (("CLP", "clp"), ("USD", "usd"), ("EUR", "eur")):
        historical_total = _positive_decimal(quote["d"].get(key))
        if historical_total is not None:
            return currency, historical_total
    return "", None


def _quote_year(quote):
    for value in (
        quote["d"].get("fecha"),
        quote["d"].get("solicitud"),
        quote.get("created_at"),
    ):
        match = re.search(r"(?:^|\D)((?:19|20)\d{2})(?:\D|$)", str(value or ""))
        if match:
            return int(match.group(1))
    return None


@bp.route("/approvals")
@login_required
def approvals():
    user = current_user()
    is_admin = user["role"] == "admin"
    if not is_admin and user["role"] != "cotizador":
        abort(403)
    with connection() as database:
        rows = database.execute(
            """SELECT quotes.*,quote_commercial.currency,quote_commercial.total,
            quote_commercial.delivery_time,quote_commercial.payment_terms,
            quote_commercial.supply_scope,
            quote_commercial.profit_percent,
            COALESCE(NULLIF(trim(owner.first_name || ' ' || owner.last_name), ''),
                owner.username) AS seller_name,
            COALESCE(NULLIF(trim(estimator.first_name || ' ' ||
                estimator.last_name), ''),
                estimator.username, 'Sin asignar') AS estimator_name,
            (SELECT max(at) FROM audit
             WHERE audit.quote_id=quotes.id AND audit.action='flujo'
             AND audit.after LIKE ?) AS requested_at
            FROM quotes
            JOIN users AS owner ON owner.id=quotes.owner_id
            LEFT JOIN users AS estimator ON estimator.id=quotes.estimator_id
            LEFT JOIN quote_commercial ON quote_commercial.quote_id=quotes.id
            WHERE (quotes.workflow_status='en_revision' AND ?)
               OR (quotes.workflow_status='aprobada'
                   AND quotes.approved_version=quotes.version
                   AND (? OR quotes.estimator_id=?))
            ORDER BY requested_at,quotes.id""",
            ("%en_revision%", is_admin, is_admin, user["id"]),
        ).fetchall()
        history = (
            database.execute(
                """SELECT quotes.id,quotes.number,audit.at,users.username AS sent_by,
                      json_extract(audit.after,'$.version') AS version
            FROM audit JOIN quotes ON quotes.id=audit.quote_id
            LEFT JOIN users ON users.id=audit.user_id
            WHERE audit.action='flujo'
              AND json_extract(audit.after,'$.workflow_status')='enviada'
            ORDER BY audit.at DESC,audit.id DESC"""
            ).fetchall()
            if is_admin
            else []
        )
    offers = []
    for row in rows:
        quote = dict(row) | {"d": json.loads(row["data"])}
        quote["clp_breakdown"] = _approval_clp_breakdown(quote)
        offers.append(quote)
    pending_count = sum(quote["workflow_status"] == "en_revision" for quote in offers)
    return render_template(
        "approvals.html", offers=offers, pending_count=pending_count, history=history
    )


def _home_task(row, user):
    """Choose one next step for an already visible request."""
    role = user["role"]
    status = row["request_status"]
    workflow = row["workflow_status"]
    if workflow == "rechazada" or row["d"].get("estado") == "Anulada":
        return None
    if status == "borrador_solicitud":
        return "draft"
    if role == "usuario":
        if status == "requiere_informacion":
            return "waiting"
        if row["d"].get("estado") in (None, "", "Activa"):
            if status == "entregada" and not is_legacy_quote(row):
                return "delivered"
            if can_manage_commercial_status(row, user):
                return "follow"
        if status in ("pendiente_asignacion", "en_cotizacion", "en_correccion"):
            return "tracking"
        return None

    assigned = row["estimator_id"] == user["id"]
    if workflow == "en_revision" and role == "admin":
        return "review"
    if (
        workflow == "aprobada"
        and row["approved_version"] == row["version"]
        and (role == "admin" or assigned)
    ):
        return "send"
    if workflow != "borrador":
        return None
    if role == "admin":
        if status == "requiere_informacion":
            return "reply"
        if status == "pendiente_asignacion":
            return "assign"
        if row["is_overdue"] or row["is_due_soon"]:
            return "deadline"
        if status in ("en_cotizacion", "en_correccion"):
            return "in_progress"
    if role == "cotizador":
        if status == "pendiente_asignacion" and not row["estimator_id"]:
            return "available"
        if assigned and status == "requiere_informacion":
            return "waiting"
        if status in ("en_cotizacion", "en_correccion") and editable(row, user):
            return "correct" if status == "en_correccion" else "prepare"
    return None


def _home_groups(rows, user):
    groups = defaultdict(list)
    for row in rows:
        task = _home_task(row, user)
        if task:
            groups[task].append(row)

    def urgency(row):
        return (
            not row["is_overdue"],
            not row["is_due_soon"],
            row["target_date"] is None,
            row["target_date"],
            -row["id"],
        )

    for items in groups.values():
        items.sort(key=urgency)
    return sorted(
        groups.items(),
        key=lambda group: (
            group[0] in ("waiting", "tracking"),
            *urgency(group[1][0])[:2],
            group[0] in ("available", "deadline"),
            *urgency(group[1][0])[2:],
        ),
    )


@bp.get("/help")
@login_required
def help_center():
    template = "help_topics.html" if request.args.get("panel") == "1" else "help.html"
    return render_template(template)


@bp.post("/help/tour")
@login_required
def finish_tour():
    user = current_user()
    with connection() as database:
        database.execute(
            "UPDATE users SET tour_role=? WHERE id=?", (user["role_code"], user["id"])
        )
    return {"saved": True}


@bp.route("/dashboard")
@login_required
def dashboard():
    user = current_user()
    with connection() as database:
        quotes = database.execute(
            """SELECT quotes.id,quotes.number,quotes.owner_id,quotes.data,
            quotes.request_status,quotes.request_submitted_at,quotes.created_at,
            quotes.estimator_id,quotes.target_estimator_id,quotes.client_id,
            (SELECT ce.user_id FROM client_estimators ce
             JOIN users AS primary_user ON primary_user.id=ce.user_id
             JOIN quote_estimators qe ON qe.user_id=ce.user_id
             WHERE ce.client_id=quotes.client_id AND ce.is_primary=1
               AND primary_user.is_active=1) AS client_primary_estimator_id,
            quotes.workflow_status,quotes.approved_version,
            quotes.version,quotes.due_date,quote_commercial.currency,
            quote_commercial.total,
            COALESCE(NULLIF(trim(owner.first_name || ' ' ||
                owner.last_name), ''), owner.username) AS seller_name,
            COALESCE(NULLIF(trim(estimator.first_name || ' ' ||
                estimator.last_name), ''), estimator.username)
                AS estimator_name
            FROM quotes JOIN users AS owner ON owner.id=quotes.owner_id
            LEFT JOIN users AS estimator ON estimator.id=quotes.estimator_id
            LEFT JOIN quote_commercial
            ON quote_commercial.quote_id=quotes.id
            ORDER BY quotes.id DESC"""
        ).fetchall()

    reference = now()
    today = local_today(reference)
    global_enriched = []
    enriched = []
    for row in quotes:
        if (
            row["request_status"] == "borrador_solicitud"
            and row["owner_id"] != user["id"]
        ):
            continue
        if user["role"] == "cotizador" and row["client_id"] is not None:
            own = (
                row["estimator_id"] == user["id"]
                or row["target_estimator_id"] == user["id"]
            )
            open_request = (
                row["request_status"] == "pendiente_asignacion"
                and row["estimator_id"] is None
                and row["target_estimator_id"] is None
                and row["client_primary_estimator_id"] is None
            )
            if not own and not open_request:
                continue
        quote = dict(row) | {"d": json.loads(row["data"])}
        quote["commercial_year"] = _quote_year(quote)
        global_enriched.append(quote)
        if user["role"] == "usuario" and not belongs_to_seller(
            quote, user, data=quote["d"]
        ):
            continue
        enriched_quote = quote | quote_timing(quote, reference)
        target_date = enriched_quote["target_date"]
        days_to_due = (target_date - today).days if target_date else None
        enriched_quote["days_to_due"] = days_to_due
        enriched_quote["is_due_soon"] = (
            not enriched_quote["is_overdue"]
            and enriched_quote["request_status"] in ACTIVE_DUE_STATUSES
            and days_to_due is not None
            and 0 <= days_to_due <= 7
        )
        enriched.append(enriched_quote)

    recent = enriched[:8]
    for row in recent:
        row["display_currency"], row["display_total"] = _display_amount(row)
    seller_legacy = (
        [row for row in enriched if is_legacy_quote(row)]
        if user["role"] == "usuario"
        else []
    )

    available_years = sorted(
        {row["commercial_year"] for row in enriched if row["commercial_year"]},
        reverse=True,
    )
    requested_year = request.args.get("year", type=int)
    selected_year = (
        requested_year
        if requested_year in available_years
        else today.year
        if today.year in available_years
        else available_years[0]
        if available_years
        else today.year
    )
    commercial_rows = [
        row
        for row in enriched
        if row["commercial_year"] == selected_year
        and row["request_status"] != "borrador_solicitud"
        and row["d"].get("estado") != "Anulada"
    ]
    status_counts = Counter(
        row["d"].get("estado") or "Sin estado" for row in commercial_rows
    )
    active_business_count = status_counts["Activa"]
    overdue = [row for row in enriched if row["is_overdue"]]
    commercial_labels = [*STATUSES, "Sin estado"]
    commercial_total_quotes = len(commercial_rows)
    commercial_breakdown = [
        {
            "label": label,
            "count": status_counts[label],
            "percent": round(status_counts[label] * 100 / commercial_total_quotes),
        }
        for label in commercial_labels
        if status_counts[label]
    ]
    won_count = status_counts["Ganada"]
    non_reference_count = commercial_total_quotes - status_counts["Referencial"]
    win_rate = (
        round(won_count * 100 / non_reference_count) if non_reference_count else None
    )
    seller_wins = Counter()
    seller_labels = {}
    seller_totals = defaultdict(lambda: defaultdict(Decimal))
    for row in global_enriched:
        if (
            row["commercial_year"] != selected_year
            or row["d"].get("estado") != "Ganada"
        ):
            continue
        seller = " ".join(
            str(row["d"].get("vendedor") or row.get("seller_name") or "").split()
        )
        if not seller:
            continue
        seller_key = seller.casefold()
        seller_wins[seller_key] += 1
        currency, total = _display_amount(row)
        if currency and total is not None:
            seller_totals[seller_key][currency] += total
        current_label = seller_labels.get(seller_key, "")
        if seller_key not in seller_labels or sum(
            character.isupper() for character in seller
        ) > sum(character.isupper() for character in current_label):
            seller_labels[seller_key] = seller
    ranked_sellers = sorted(
        seller_wins.items(),
        key=lambda item: (-item[1], seller_labels[item[0]].casefold()),
    )[:5]
    top_seller_count = ranked_sellers[0][1] if ranked_sellers else 0
    top_sellers = [
        {
            "name": seller_labels[key],
            "count": count,
            "percent": round(count * 100 / top_seller_count),
            "amounts": [
                {"currency": currency, "total": seller_totals[key][currency]}
                for currency in ("CLP", "USD", "EUR")
                if seller_totals[key][currency]
            ],
        }
        for key, count in ranked_sellers
    ]
    return render_template(
        "dashboard.html",
        year_quote_count=commercial_total_quotes,
        commercial_breakdown=commercial_breakdown,
        available_years=available_years or [selected_year],
        selected_year=selected_year,
        win_rate=win_rate,
        won_count=won_count,
        non_reference_count=non_reference_count,
        active_business_count=active_business_count,
        top_sellers=top_sellers,
        overdue_count=len(overdue),
        home_groups=_home_groups(enriched, user),
        recent=recent,
        seller_legacy=seller_legacy[:8],
        seller_legacy_count=len(seller_legacy),
    )

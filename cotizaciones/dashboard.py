import json
import re
from collections import Counter, defaultdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from flask import Blueprint, abort, render_template, request

from .auth import current_user, login_required
from .constants import STATUSES
from .db import connection
from .deadlines import ACTIVE_DUE_STATUSES, local_today, quote_timing
from .quotes import (
    belongs_to_seller,
    can_request_correction,
    delivery_review_deadline,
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
        history = database.execute(
            """SELECT quotes.id,quotes.number,audit.at,users.username AS sent_by,
                      json_extract(audit.after,'$.version') AS version
            FROM audit JOIN quotes ON quotes.id=audit.quote_id
            LEFT JOIN users ON users.id=audit.user_id
            WHERE audit.action='flujo'
              AND json_extract(audit.after,'$.workflow_status')='enviada'
            ORDER BY audit.at DESC,audit.id DESC"""
        ).fetchall() if is_admin else []
    offers = []
    for row in rows:
        quote = dict(row) | {"d": json.loads(row["data"])}
        quote["clp_breakdown"] = _approval_clp_breakdown(quote)
        offers.append(quote)
    pending_count = sum(quote["workflow_status"] == "en_revision" for quote in offers)
    return render_template(
        "approvals.html", offers=offers, pending_count=pending_count, history=history
    )


@bp.route("/dashboard")
@login_required
def dashboard():
    user = current_user()
    with connection() as database:
        quotes = database.execute(
            """SELECT quotes.*,quote_commercial.currency,
            quote_commercial.total,
            CASE WHEN quotes.request_status='entregada' THEN (
                SELECT delivered_at FROM quote_deliveries
                WHERE quote_deliveries.quote_id=quotes.id
                ORDER BY quote_deliveries.id DESC LIMIT 1
            ) END AS latest_delivery_at,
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

    today = local_today()
    global_enriched = []
    for row in quotes:
        quote = dict(row) | {"d": json.loads(row["data"])}
        enriched_quote = quote | quote_timing(quote)
        target_date = enriched_quote["target_date"]
        days_to_due = (target_date - today).days if target_date else None
        enriched_quote["days_to_due"] = days_to_due
        enriched_quote["is_due_soon"] = (
            not enriched_quote["is_overdue"]
            and enriched_quote["request_status"] in ACTIVE_DUE_STATUSES
            and days_to_due is not None
            and 0 <= days_to_due <= 7
        )
        display_currency, display_total = _display_amount(enriched_quote)
        enriched_quote["display_currency"] = display_currency
        enriched_quote["display_total"] = display_total
        enriched_quote["commercial_year"] = _quote_year(enriched_quote)
        global_enriched.append(enriched_quote)

    enriched = (
        [row for row in global_enriched if belongs_to_seller(row, user)]
        if user["role"] == "usuario"
        else global_enriched
    )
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
        and row["d"].get("estado") != "Anulada"
    ]
    status_counts = Counter(
        row["d"].get("estado") or "Sin estado" for row in commercial_rows
    )
    active_business_count = status_counts["Activa"]
    pending_count = sum(
        row["request_status"] == "pendiente_asignacion" for row in enriched
    )
    in_progress_count = sum(
        row["request_status"]
        in ("en_cotizacion", "requiere_informacion", "en_correccion")
        for row in enriched
    )
    overdue = [row for row in enriched if row["is_overdue"]]
    priority = sorted(
        (
            row
            for row in enriched
            if row["is_overdue"]
            or row["request_status"] == "pendiente_asignacion"
            or row["is_due_soon"]
        ),
        key=lambda row: (
            0
            if row["is_overdue"]
            else 1
            if row["request_status"] == "pendiente_asignacion"
            else 2,
            row["target_date"] or today,
            row["id"],
        ),
    )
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
    global_commercial_rows = [
        row
        for row in global_enriched
        if row["commercial_year"] == selected_year
        and row["d"].get("estado") != "Anulada"
    ]
    seller_wins = Counter()
    seller_labels = {}
    seller_totals = defaultdict(lambda: defaultdict(Decimal))
    for row in global_commercial_rows:
        if row["d"].get("estado") != "Ganada":
            continue
        seller = " ".join(
            str(row["d"].get("vendedor") or row.get("seller_name") or "").split()
        )
        if not seller:
            continue
        seller_key = seller.casefold()
        seller_wins[seller_key] += 1
        if row["display_currency"] and row["display_total"] is not None:
            seller_totals[seller_key][row["display_currency"]] += row["display_total"]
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
        pending_count=pending_count,
        in_progress_count=in_progress_count,
        overdue_count=len(overdue),
        priority=priority[:8],
        recent=enriched[:8],
        correction_quotes=[
            row | {"correction_deadline": delivery_review_deadline(row).isoformat()}
            for row in enriched
            if can_request_correction(row, user)
        ],
        seller_legacy=seller_legacy[:8],
        seller_legacy_count=len(seller_legacy),
    )

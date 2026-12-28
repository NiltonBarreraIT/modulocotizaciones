import os
import secrets
from pathlib import Path

from flask import Flask, request, send_from_directory, session

from . import admin, auth, commercial, dashboard, integration, library, quotes
from .commercial_service import format_amount
from .constants import (
    FIELDS,
    REQUEST_STATUS_LABELS,
    SELLER_COMMERCIAL_STATUSES,
    STATUSES,
)
from .db import connection, migrate_database
from .errors import register_error_handlers
from .formatting import format_file_size_mb, format_local_date, format_local_datetime
from .security import register_security


def _env_int(name, default):
    return int(os.environ.get(name, str(default)))


def _env_id_set(name):
    values = os.environ.get(name, "")
    parsed = set()
    for value in values.split(","):
        value = value.strip()
        if value.isdigit() and int(value) > 0:
            parsed.add(int(value))
    return frozenset(parsed)


def _platform_version(project_root):
    configured = os.environ.get("PLATFORM_VERSION", "").strip()
    if configured:
        return configured
    try:
        git_dir = project_root / ".git"
        if git_dir.is_file():
            git_dir = (
                project_root / git_dir.read_text().split("gitdir:", 1)[1].strip()
            ).resolve()
        head = (git_dir / "HEAD").read_text().strip()
        if head.startswith("ref: "):
            ref = head[5:]
            ref_file = git_dir / ref
            if ref_file.exists():
                head = ref_file.read_text().strip()
            else:
                packed = (git_dir / "packed-refs").read_text().splitlines()
                head = next(
                    line.split(" ", 1)[0] for line in packed if line.endswith(" " + ref)
                )
        return head[:8] if len(head) >= 8 else "local"
    except (OSError, StopIteration, IndexError):
        return "local"


def create_app(test_config=None):
    project_root = Path(__file__).resolve().parent.parent
    app = Flask(
        __name__,
        template_folder=str(project_root / "templates"),
    )
    app.config.from_mapping(
        PLATFORM_VERSION=_platform_version(project_root),
        SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
        WHATSAPP_PILOT_ONLY=os.getenv("WHATSAPP_PILOT_ONLY", "1") == "1",
        WHATSAPP_ACCESS_TOKEN=os.getenv("WHATSAPP_ACCESS_TOKEN"),
        WHATSAPP_PILOT_EMAIL=os.getenv("WHATSAPP_PILOT_EMAIL", "").strip().lower(),
        WHATSAPP_VERIFY_TOKEN=os.getenv("WHATSAPP_VERIFY_TOKEN"),
        WHATSAPP_APP_SECRET=os.getenv("WHATSAPP_APP_SECRET"),
        WHATSAPP_PHONE_NUMBER_ID=os.getenv("WHATSAPP_PHONE_NUMBER_ID"),
        WHATSAPP_ADVANCE_NOTIFICATIONS_ENABLED=os.getenv(
            "WHATSAPP_ADVANCE_NOTIFICATIONS_ENABLED", "0"
        )
        == "1",
        WHATSAPP_ADVANCE_ALLOWED_USER_IDS=_env_id_set(
            "WHATSAPP_ADVANCE_ALLOWED_USER_IDS"
        ),
        WHATSAPP_ADVANCE_TEMPLATE=os.getenv("WHATSAPP_ADVANCE_TEMPLATE", ""),
        WHATSAPP_ADVANCE_TEMPLATE_LANGUAGE=os.getenv(
            "WHATSAPP_ADVANCE_TEMPLATE_LANGUAGE", "es_CL"
        ),
        WHATSAPP_AI_KEY=os.getenv("WHATSAPP_AI_KEY"),
        WHATSAPP_AI_MODEL=os.getenv("WHATSAPP_AI_MODEL"),
        DATABASE_URL=os.environ.get("DATABASE_URL"),
        DATABASE_PATH=os.environ.get(
            "DATABASE_PATH", str(project_root / "cotizaciones.db")
        ),
        UPLOAD_FOLDER=os.environ.get(
            "UPLOAD_FOLDER", str(project_root / "data" / "attachments")
        ),
        COMMERCIAL_OFFER_TEMPLATE=os.environ.get(
            "COMMERCIAL_OFFER_TEMPLATE",
            str(
                project_root
                / "resources"
                / "commercial_offer"
                / "formato_oferta_comercial_ITS.docx"
            ),
        ),
        MIGRATIONS_PATH=str(project_root / "migrations"),
        POSTGRES_MIGRATIONS_PATH=str(project_root / "migrations_postgresql"),
        ADMIN_USER=os.environ.get("ADMIN_USER", "admin"),
        ADMIN_PASSWORD=os.environ.get("ADMIN_PASSWORD"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
        MAX_CONTENT_LENGTH=20 * 1024 * 1024,
        LOGIN_MAX_ATTEMPTS=_env_int("LOGIN_MAX_ATTEMPTS", 5),
        LOGIN_WINDOW_MINUTES=_env_int("LOGIN_WINDOW_MINUTES", 15),
        LOGIN_LOCK_MINUTES=_env_int("LOGIN_LOCK_MINUTES", 15),
        MICROSOFT_CLIENT_ID=os.environ.get("MICROSOFT_CLIENT_ID", ""),
        MICROSOFT_CLIENT_SECRET=os.environ.get("MICROSOFT_CLIENT_SECRET", ""),
        MICROSOFT_TENANT_ID=os.environ.get("MICROSOFT_TENANT_ID", ""),
        OAUTH_ALLOWED_DOMAINS=os.environ.get("OAUTH_ALLOWED_DOMAINS", ""),
        MAIL_MICROSOFT_CLIENT_ID=os.environ.get("MAIL_MICROSOFT_CLIENT_ID", ""),
        MAIL_MICROSOFT_CLIENT_SECRET=os.environ.get("MAIL_MICROSOFT_CLIENT_SECRET", ""),
        MAIL_MICROSOFT_TENANT_ID=os.environ.get("MAIL_MICROSOFT_TENANT_ID", ""),
        MAIL_SENDER_ADDRESS=os.environ.get(
            "MAIL_SENDER_ADDRESS", "no-reply@its-dataforge.online"
        ),
        PASSWORD_RESET_BASE_URL=os.environ.get("PASSWORD_RESET_BASE_URL", ""),
        PASSWORD_RESET_EXPIRY_MINUTES=_env_int("PASSWORD_RESET_EXPIRY_MINUTES", 15),
        PASSWORD_RESET_WINDOW_MINUTES=_env_int("PASSWORD_RESET_WINDOW_MINUTES", 15),
        PASSWORD_RESET_MAX_REQUESTS=_env_int("PASSWORD_RESET_MAX_REQUESTS", 5),
        IMPORT_MAX_ROWS=_env_int("IMPORT_MAX_ROWS", 5000),
        IMPORT_PREVIEW_ROWS=_env_int("IMPORT_PREVIEW_ROWS", 100),
        IMPORT_BATCH_HOURS=_env_int("IMPORT_BATCH_HOURS", 24),
        QUOTE_PAGE_SIZE=_env_int("QUOTE_PAGE_SIZE", 25),
        QUOTE_NUMBER_START=_env_int("QUOTE_NUMBER_START", 5000),
        ASSIGNMENT_TARGET_HOURS=_env_int("ASSIGNMENT_TARGET_HOURS", 24),
        ATTACHMENT_MAX_BYTES=_env_int("ATTACHMENT_MAX_BYTES", 10 * 1024 * 1024),
        MAX_XLSX_UNCOMPRESSED=_env_int("MAX_XLSX_UNCOMPRESSED", 100 * 1024 * 1024),
        DISPLAY_TIMEZONE=os.environ.get("DISPLAY_TIMEZONE", "America/Santiago"),
        INTEGRATION_API_TOKEN=os.environ.get("INTEGRATION_API_TOKEN", ""),
        QUOTES_PUBLIC_BASE_URL=os.environ.get("QUOTES_PUBLIC_BASE_URL", ""),
        QUOTE_STATUS_WEBHOOK_URL=os.environ.get("QUOTE_STATUS_WEBHOOK_URL", ""),
        QUOTE_STATUS_WEBHOOK_SECRET=os.environ.get("QUOTE_STATUS_WEBHOOK_SECRET", ""),
    )
    if test_config:
        app.config.update(test_config)
        if "DATABASE_PATH" in test_config and "DATABASE_URL" not in test_config:
            app.config["DATABASE_URL"] = None

    register_security(app)
    auth.init_oauth(app)
    register_error_handlers(app)
    app.add_template_filter(format_local_datetime, "local_datetime")
    app.add_template_filter(format_local_date, "local_date")
    app.add_template_filter(format_file_size_mb, "file_size_mb")
    from . import whatsapp, whatsapp_webhook

    app.register_blueprint(whatsapp_webhook.bp)

    app.register_blueprint(whatsapp.bp)
    app.register_blueprint(auth.bp)
    app.register_blueprint(quotes.bp)
    app.register_blueprint(library.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(commercial.bp)
    app.register_blueprint(dashboard.bp)
    app.register_blueprint(integration.bp)

    @app.get("/platform/version")
    def platform_version():
        return {"version": app.config["PLATFORM_VERSION"]}

    @app.get("/.well-known/assetlinks.json")
    def android_assetlinks():
        return send_from_directory(
            app.static_folder, "assetlinks.json", mimetype="application/json"
        )

    @app.cli.command("deliver-status-webhooks")
    def deliver_status_webhooks_command():
        from .status_webhooks import deliver_pending_status_events

        delivered = deliver_pending_status_events()
        print(f"{delivered} evento(s) entregado(s)")

    @app.cli.command("deliver-whatsapp-advances")
    def deliver_whatsapp_advances_command():
        from .whatsapp_advance_delivery import deliver_pending_advances

        delivered = deliver_pending_advances()
        print(f"{delivered} aviso(s) aceptado(s) por WhatsApp Cloud")

    @app.cli.command("whatsapp-advance-report")
    def whatsapp_advance_report_command():
        import json

        from .whatsapp_advance_delivery import advance_delivery_report

        print(json.dumps(advance_delivery_report(), ensure_ascii=False, indent=2))

    @app.context_processor
    def inject_template_context():
        user = auth.current_user()
        pending_approval_count = 0
        platform_revision = 0
        deadline_alerts = []
        recommended_forms = []
        if user:
            with connection() as database:
                platform_revision = database.execute(
                    "SELECT COALESCE(MAX(id), 0) FROM audit"
                ).fetchone()[0]
                if request.endpoint == "quotes.create" and request.method == "GET":
                    recommended_forms = database.execute(
                        "SELECT id,title,original_name FROM library_forms "
                        "ORDER BY lower(title),id DESC"
                    ).fetchall()
                if not user["must_change_password"]:
                    deadline_alerts = quotes.deadline_alerts(database, user)
                if user["role"] == "admin":
                    pending_approval_count = database.execute(
                        "SELECT count(*) FROM quotes "
                        "WHERE workflow_status='en_revision'"
                    ).fetchone()[0]
        return {
            "me": user,
            "fields": FIELDS,
            "statuses": STATUSES,
            "request_status_labels": REQUEST_STATUS_LABELS,
            "seller_commercial_statuses": SELLER_COMMERCIAL_STATUSES,
            "format_amount": format_amount,
            "wa_pilot": bool(user and whatsapp.pilot(user)),
            "csrf": session.get("csrf", ""),
            "pending_approval_count": pending_approval_count,
            "platform_revision": platform_revision,
            "platform_version": app.config["PLATFORM_VERSION"],
            "deadline_alerts": deadline_alerts,
            "recommended_forms": recommended_forms,
        }

    with app.app_context():
        migrate_database()
    return app

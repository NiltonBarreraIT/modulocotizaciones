import secrets
from datetime import datetime, timedelta
from functools import wraps

from authlib.integrations.flask_client import OAuth
from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from .db import connection, iso, now

bp = Blueprint("auth", __name__)
oauth = OAuth()

OAUTH_PROVIDERS = {
    "google": {
        "client_id": "GOOGLE_CLIENT_ID",
        "client_secret": "GOOGLE_CLIENT_SECRET",
        "metadata_url": "https://accounts.google.com/.well-known/openid-configuration",
    },
    "microsoft": {
        "client_id": "MICROSOFT_CLIENT_ID",
        "client_secret": "MICROSOFT_CLIENT_SECRET",
    },
}


def init_oauth(app):
    """Register the OIDC providers that have complete credentials."""
    oauth.init_app(app)
    for provider, settings in OAUTH_PROVIDERS.items():
        client_id = app.config.get(settings["client_id"], "").strip()
        client_secret = app.config.get(settings["client_secret"], "").strip()
        if not client_id or not client_secret:
            continue
        metadata_url = settings.get("metadata_url")
        if provider == "microsoft":
            tenant_id = app.config.get("MICROSOFT_TENANT_ID", "").strip()
            if not tenant_id:
                continue
            metadata_url = (
                f"https://login.microsoftonline.com/{tenant_id}/v2.0/"
                ".well-known/openid-configuration"
            )
        oauth.register(
            name=provider,
            client_id=client_id,
            client_secret=client_secret,
            server_metadata_url=metadata_url,
            client_kwargs={"scope": "openid email profile"},
        )

def current_user():
    if "user_id" not in session:
        return None
    with connection() as database:
        return database.execute(
            """SELECT users.id,users.username,users.email,users.phone,
            users.must_change_password,
            COALESCE(NULLIF(trim(users.first_name || ' ' || users.last_name), ''),
                users.username) AS display_name,
            CASE WHEN quote_estimators.user_id IS NOT NULL
                THEN 'cotizador' ELSE users.role END AS role
            FROM users LEFT JOIN quote_estimators
            ON quote_estimators.user_id=users.id
            WHERE users.id=?""",
            (session["user_id"],),
        ).fetchone()


def login_required(function):
    @wraps(function)
    def inner(*args, **kwargs):
        if not current_user():
            return redirect(url_for("auth.login"))
        return function(*args, **kwargs)

    return inner


def admin_required(function):
    @wraps(function)
    def inner(*args, **kwargs):
        user = current_user()
        if not user:
            return redirect(url_for("auth.login"))
        if user["role"] != "admin":
            from flask import abort

            abort(403)
        return function(*args, **kwargs)

    return inner


@bp.before_app_request
def require_password_change():
    """Keep users with a temporary password inside the change flow."""
    if "user_id" not in session or request.endpoint in (
        "auth.change_password",
        "auth.logout",
        "static",
    ):
        return None
    user = current_user()
    if user and user["must_change_password"]:
        return redirect(url_for("auth.change_password"))
    return None


def _login_key(username):
    ip = request.remote_addr or "unknown"
    return f"{ip}|{username.casefold()}"


def _login_locked(key):
    with connection() as database:
        row = database.execute(
            "SELECT locked_until FROM login_attempts WHERE key=?", (key,)
        ).fetchone()
    return bool(
        row
        and row["locked_until"]
        and now() < datetime.fromisoformat(row["locked_until"])
    )


def _record_login_failure(key):
    current_time = now()
    window = current_time - timedelta(
        minutes=current_app.config["LOGIN_WINDOW_MINUTES"]
    )
    with connection() as database:
        row = database.execute(
            "SELECT * FROM login_attempts WHERE key=?", (key,)
        ).fetchone()
        if not row or datetime.fromisoformat(row["first_failed_at"]) < window:
            failures = 1
            first_failed_at = iso(current_time)
        else:
            failures = row["failures"] + 1
            first_failed_at = row["first_failed_at"]
        locked_until = None
        if failures >= current_app.config["LOGIN_MAX_ATTEMPTS"]:
            locked_until = iso(
                current_time
                + timedelta(minutes=current_app.config["LOGIN_LOCK_MINUTES"])
            )
        database.execute(
            """INSERT INTO login_attempts(key,failures,first_failed_at,locked_until)
            VALUES(?,?,?,?) ON CONFLICT(key) DO UPDATE SET
            failures=excluded.failures,
            first_failed_at=excluded.first_failed_at,
            locked_until=excluded.locked_until""",
            (key, failures, first_failed_at, locked_until),
        )
    return locked_until


def _clear_login_failures(key):
    with connection() as database:
        database.execute("DELETE FROM login_attempts WHERE key=?", (key,))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        key = _login_key(username)
        lock_minutes = current_app.config["LOGIN_LOCK_MINUTES"]
        if _login_locked(key):
            flash(
                f"Demasiados intentos. Intente nuevamente en {lock_minutes} minutos.",
                "error",
            )
            return (
                render_template("login.html"),
                429,
                {"Retry-After": str(lock_minutes * 60)},
            )

        with connection() as database:
            user = database.execute(
                "SELECT * FROM users WHERE username=?", (username,)
            ).fetchone()
        if user and check_password_hash(
            user["password_hash"], request.form.get("password", "")
        ):
            _clear_login_failures(key)
            session.clear()
            session["user_id"] = user["id"]
            session["csrf"] = secrets.token_urlsafe(32)
            if user["must_change_password"]:
                return redirect(url_for("auth.change_password"))
            return redirect(url_for("dashboard.dashboard"))

        locked_until = _record_login_failure(key)
        flash(
            f"Demasiados intentos. Intente nuevamente en {lock_minutes} minutos."
            if locked_until
            else "Credenciales incorrectas",
            "error",
        )
        if locked_until:
            return (
                render_template("login.html"),
                429,
                {"Retry-After": str(lock_minutes * 60)},
            )
    return render_template("login.html")


def _oauth_email(provider, userinfo):
    email = userinfo.get("email")
    if provider == "microsoft":
        email = email or userinfo.get("preferred_username")
    email = (email or "").strip().casefold()
    if not email or "@" not in email:
        return None
    if provider == "google" and userinfo.get("email_verified") not in (True, "true"):
        return None
    allowed_domains = {
        domain.strip().casefold()
        for domain in current_app.config.get("OAUTH_ALLOWED_DOMAINS", "").split(",")
        if domain.strip()
    }
    if allowed_domains and email.rsplit("@", 1)[1] not in allowed_domains:
        return None
    return email


def _oauth_userinfo(client, token):
    userinfo = token.get("userinfo")
    if userinfo:
        return userinfo
    response = client.get("userinfo", token=token)
    response.raise_for_status()
    return response.json()


@bp.get("/login/<provider>")
def oauth_login(provider):
    if provider not in OAUTH_PROVIDERS:
        return redirect(url_for("auth.login"))
    client = oauth.create_client(provider)
    if client is None:
        flash(
            f"El acceso con {provider.title()} aún no está configurado.",
            "error",
        )
        return redirect(url_for("auth.login"))
    redirect_uri = url_for("auth.oauth_callback", provider=provider, _external=True)
    return client.authorize_redirect(redirect_uri)


@bp.get("/login/<provider>/callback")
def oauth_callback(provider):
    if provider not in OAUTH_PROVIDERS:
        return redirect(url_for("auth.login"))
    client = oauth.create_client(provider)
    if client is None:
        flash("El proveedor de acceso no está configurado.", "error")
        return redirect(url_for("auth.login"))
    try:
        token = client.authorize_access_token()
        userinfo = _oauth_userinfo(client, token)
    except Exception:
        current_app.logger.exception("No se pudo completar el acceso OIDC")
        flash(
            "No fue posible validar la cuenta corporativa. Intente nuevamente.",
            "error",
        )
        return redirect(url_for("auth.login"))

    email = _oauth_email(provider, userinfo)
    if not email:
        flash("La cuenta corporativa no entregó un correo autorizado.", "error")
        return redirect(url_for("auth.login"))
    with connection() as database:
        user = database.execute(
            """SELECT * FROM users
            WHERE lower(email)=?
            OR (email='' AND lower(username)=?)""",
            (email, email),
        ).fetchone()
    if not user:
        flash(
            "La cuenta no está registrada en el portal. Contacte al administrador.",
            "error",
        )
        return redirect(url_for("auth.login"))

    session.clear()
    session["user_id"] = user["id"]
    session["csrf"] = secrets.token_urlsafe(32)
    if user["must_change_password"]:
        return redirect(url_for("auth.change_password"))
    return redirect(url_for("dashboard.dashboard"))


@bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    user = current_user()
    if not user["must_change_password"]:
        return redirect(url_for("dashboard.dashboard"))

    if request.method == "POST":
        password = request.form.get("password", "")
        confirmation = request.form.get("password_confirmation", "")
        error = None
        if len(password) < 12:
            error = "La nueva contraseña debe tener al menos 12 caracteres."
        elif password != confirmation:
            error = "Las contraseñas no coinciden."
        else:
            with connection() as database:
                stored_user = database.execute(
                    "SELECT password_hash FROM users WHERE id=?", (user["id"],)
                ).fetchone()
                if not stored_user:
                    session.clear()
                    return redirect(url_for("auth.login"))
                if check_password_hash(stored_user["password_hash"], password):
                    error = "La nueva contraseña debe ser distinta de la temporal."
                else:
                    database.execute(
                        """UPDATE users SET password_hash=?,must_change_password=0
                        WHERE id=?""",
                        (generate_password_hash(password), user["id"]),
                    )
        if error:
            flash(error, "error")
            return render_template("change_password.html"), 400

        session["csrf"] = secrets.token_urlsafe(32)
        flash("Contraseña actualizada. Ya puede usar la plataforma.")
        return redirect(url_for("dashboard.dashboard"))

    return render_template("change_password.html")


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    session.clear()
    return redirect(url_for("auth.login"))

import hashlib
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
from .password_reset import MailDeliveryError, send_password_reset_email

bp = Blueprint("auth", __name__)
oauth = OAuth()

OAUTH_PROVIDERS = {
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
    identity = (session["user_id"], session.get("auth_version", 0))
    cached = request.environ.get("its.authenticated_user")
    if cached is not None and cached[0] == identity:
        return cached[1]
    with connection() as database:
        user = database.execute(
            """SELECT users.id,users.username,users.email,users.phone,
            users.must_change_password,users.auth_version,
            users.alert_days,users.followup_days,users.tour_role,
            COALESCE(NULLIF(trim(users.first_name || ' ' || users.last_name), ''),
                users.username) AS display_name,
            access.profile AS role, access.code AS role_code, access.name AS role_name
            FROM users JOIN effective_user_roles AS access ON access.user_id=users.id
            WHERE users.id=? AND users.is_active=1""",
            (identity[0],),
        ).fetchone()
    if not user or identity[1] != user["auth_version"]:
        session.clear()
        return None
    request.environ["its.authenticated_user"] = (identity, user)
    return user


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
        if user["role_code"] != "superadmin":
            from flask import abort

            abort(403)
        return function(*args, **kwargs)

    return inner


@bp.before_app_request
def require_password_change():
    """Keep users with a temporary password inside the change flow."""
    if "user_id" not in session or request.endpoint in (
        "auth.change_password",
        "auth.forgot_password",
        "auth.reset_password",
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
                "SELECT * FROM users WHERE username=? AND is_active=1", (username,)
            ).fetchone()
        if user and check_password_hash(
            user["password_hash"], request.form.get("password", "")
        ):
            _clear_login_failures(key)
            session.clear()
            session["user_id"] = user["id"]
            session["auth_version"] = user["auth_version"]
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


def _reset_request_keys(email):
    values = [f"email|{email}"]
    ip = request.remote_addr or "unknown"
    if ip not in ("127.0.0.1", "::1", "unknown"):
        values.append(f"ip|{ip}")
    return [hashlib.sha256(value.encode()).hexdigest() for value in values]


def _record_reset_request(email):
    current_time = now()
    cutoff = iso(
        current_time
        - timedelta(minutes=current_app.config["PASSWORD_RESET_WINDOW_MINUTES"])
    )
    keys = _reset_request_keys(email)
    with connection() as database:
        database.execute(
            "DELETE FROM password_reset_requests WHERE requested_at<?",
            (iso(current_time - timedelta(days=1)),),
        )
        limited = any(
            database.execute(
                """SELECT count(*) FROM password_reset_requests
                WHERE request_key=? AND requested_at>=?""",
                (key, cutoff),
            ).fetchone()[0]
            >= current_app.config["PASSWORD_RESET_MAX_REQUESTS"]
            for key in keys
        )
        if limited:
            return False
        database.executemany(
            """INSERT INTO password_reset_requests(request_key,requested_at)
            VALUES(?,?)""",
            [(key, iso(current_time)) for key in keys],
        )
    return True


def _create_reset_token(user_id):
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    current_time = now()
    expires_at = current_time + timedelta(
        minutes=current_app.config["PASSWORD_RESET_EXPIRY_MINUTES"]
    )
    with connection() as database:
        database.execute(
            """UPDATE password_reset_tokens SET used_at=?
            WHERE user_id=? AND used_at IS NULL""",
            (iso(current_time), user_id),
        )
        database.execute(
            """INSERT INTO password_reset_tokens(
            user_id,token_hash,created_at,expires_at,used_at
            ) VALUES(?,?,?,?,NULL)""",
            (user_id, token_hash, iso(current_time), iso(expires_at)),
        )
    return token


def _reset_link(token):
    base_url = current_app.config.get("PASSWORD_RESET_BASE_URL", "").strip()
    if not base_url:
        if not current_app.config.get("TESTING"):
            raise MailDeliveryError("PASSWORD_RESET_BASE_URL no está configurado")
        base_url = request.url_root
    return f"{base_url.rstrip('/')}{url_for('auth.reset_password', token=token)}"


@bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    submitted = False
    if request.method == "POST":
        submitted = True
        email = request.form.get("email", "").strip().casefold()
        if email and _record_reset_request(email):
            with connection() as database:
                user = database.execute(
                    """SELECT id,email FROM users
                    WHERE lower(email)=? AND is_active=1
                    OR (email='' AND lower(username)=?)""",
                    (email, email),
                ).fetchone()
            if user:
                token = _create_reset_token(user["id"])
                try:
                    send_password_reset_email(
                        email,
                        _reset_link(token),
                        current_app.config["PASSWORD_RESET_EXPIRY_MINUTES"],
                    )
                except MailDeliveryError:
                    current_app.logger.exception(
                        "No se pudo enviar recuperación para user_id=%s", user["id"]
                    )
                    with connection() as database:
                        database.execute(
                            """UPDATE password_reset_tokens SET used_at=?
                            WHERE token_hash=?""",
                            (iso(), hashlib.sha256(token.encode()).hexdigest()),
                        )
        return render_template("forgot_password.html", submitted=submitted)
    return render_template("forgot_password.html", submitted=submitted)


def _reset_token_user(token):
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with connection() as database:
        row = database.execute(
            """SELECT password_reset_tokens.id AS token_id,users.*
            FROM password_reset_tokens JOIN users
            ON users.id=password_reset_tokens.user_id
            WHERE password_reset_tokens.token_hash=?
            AND users.is_active=1
            AND password_reset_tokens.used_at IS NULL
            AND password_reset_tokens.expires_at>?""",
            (token_hash, iso()),
        ).fetchone()
    return row


@bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    user = _reset_token_user(token)
    if not user:
        flash("El enlace no es válido o ya expiró. Solicite uno nuevo.", "error")
        return redirect(url_for("auth.forgot_password"))
    if request.method == "POST":
        password = request.form.get("password", "")
        confirmation = request.form.get("password_confirmation", "")
        error = None
        if len(password) < 12:
            error = "La nueva contraseña debe tener al menos 12 caracteres."
        elif password != confirmation:
            error = "Las contraseñas no coinciden."
        elif check_password_hash(user["password_hash"], password):
            error = "La nueva contraseña debe ser distinta de la actual."
        if error:
            flash(error, "error")
            return render_template("reset_password.html", token=token), 400

        timestamp = iso()
        with connection() as database:
            consumed = database.execute(
                """UPDATE password_reset_tokens SET used_at=?
                WHERE id=? AND used_at IS NULL AND expires_at>?""",
                (timestamp, user["token_id"], timestamp),
            )
            if consumed.rowcount != 1:
                flash("El enlace ya fue utilizado. Solicite uno nuevo.", "error")
                return redirect(url_for("auth.forgot_password"))
            database.execute(
                """UPDATE users SET password_hash=?,must_change_password=0,
                auth_version=auth_version+1 WHERE id=?""",
                (generate_password_hash(password), user["id"]),
            )
            database.execute(
                """UPDATE password_reset_tokens SET used_at=?
                WHERE user_id=? AND used_at IS NULL""",
                (timestamp, user["id"]),
            )
            database.execute(
                """INSERT INTO audit(quote_id,user_id,action,at,before,after)
                VALUES(NULL,?,?,?,?,?)""",
                (user["id"], "restablecer_contrasena", timestamp, None, None),
            )
        session.clear()
        flash("Contraseña actualizada. Ya puede iniciar sesión.")
        return redirect(url_for("auth.login"))
    return render_template("reset_password.html", token=token)


def _oauth_email(userinfo):
    email = userinfo.get("email")
    email = email or userinfo.get("preferred_username")
    email = (email or "").strip().casefold()
    if not email or "@" not in email:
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

    email = _oauth_email(userinfo)
    if not email:
        flash("La cuenta corporativa no entregó un correo autorizado.", "error")
        return redirect(url_for("auth.login"))
    with connection() as database:
        user = database.execute(
            """SELECT * FROM users
            WHERE lower(email)=? AND is_active=1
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
    session["auth_version"] = user["auth_version"]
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
                        """UPDATE users SET password_hash=?,must_change_password=0,
                        auth_version=auth_version+1
                        WHERE id=?""",
                        (generate_password_hash(password), user["id"]),
                    )
        if error:
            flash(error, "error")
            return render_template("change_password.html"), 400

        session["csrf"] = secrets.token_urlsafe(32)
        session["auth_version"] = user["auth_version"] + 1
        flash("Contraseña actualizada. Ya puede usar la plataforma.")
        return redirect(url_for("dashboard.dashboard"))

    return render_template("change_password.html")


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    session.clear()
    return redirect(url_for("auth.login"))

from pathlib import Path

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)

from .attachments import remove_attachment, store_attachment
from .auth import admin_required, current_user, login_required
from .db import connection, iso

bp = Blueprint("library", __name__, url_prefix="/biblioteca")


@bp.get("/")
@login_required
def index():
    with connection() as database:
        forms = database.execute(
            "SELECT id,title,original_name FROM library_forms "
            "ORDER BY lower(title),id DESC"
        ).fetchall()
    return render_template("library.html", forms=forms)


@bp.post("/formularios")
@admin_required
def upload():
    title = request.form.get("title", "").strip()
    if not title or len(title) > 180:
        abort(400, "Ingresa un nombre de hasta 180 caracteres")
    file = store_attachment(
        request.files.get("file"),
        required=True,
        allowed_extensions={".xlsx", ".pdf", ".docx"},
    )
    try:
        with connection() as database:
            database.execute(
                """INSERT INTO library_forms(
                   title,original_name,stored_name,uploaded_by,created_at)
                   VALUES(?,?,?,?,?)""",
                (
                    title,
                    file["original_name"],
                    file["stored_name"],
                    current_user()["id"],
                    iso(),
                ),
            )
    except Exception:
        remove_attachment(file)
        raise
    flash("Formulario publicado en la biblioteca")
    return redirect(url_for("library.index"))


@bp.get("/formularios/<int:form_id>")
@login_required
def download(form_id):
    with connection() as database:
        file = database.execute(
            "SELECT stored_name,original_name FROM library_forms WHERE id=?", (form_id,)
        ).fetchone()
    if not file:
        abort(404)
    return send_from_directory(
        Path(current_app.config["UPLOAD_FOLDER"]).resolve(),
        file["stored_name"],
        as_attachment=True,
        download_name=file["original_name"],
    )

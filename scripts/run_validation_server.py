from __future__ import annotations

import argparse
import os
import re
import secrets
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.request import urlopen

from werkzeug.serving import make_server

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DEFAULT_ADMIN_PASSWORD = "Validation!2026"


def configure_environment(validation_root: Path, admin_password: str) -> None:
    os.environ.pop("DATABASE_URL", None)
    os.environ.update(
        {
            "ADMIN_PASSWORD": admin_password,
            "COOKIE_SECURE": "0",
            "DATABASE_PATH": str(validation_root / "validation.db"),
            "SECRET_KEY": secrets.token_urlsafe(32),
            "UPLOAD_FOLDER": str(validation_root / "attachments"),
        }
    )


def smoke_check(base_url: str) -> None:
    with urlopen(f"{base_url}/login", timeout=5) as response:
        html = response.read().decode("utf-8")
        if response.status != 200:
            raise RuntimeError(f"Login respondió HTTP {response.status}")
    static_assets = re.findall(r'(?:href|src)="(/static/[^"]+)"', html)
    for filename in ("favicon.svg", "theme.css", "app.js"):
        asset = next(
            (
                path
                for path in static_assets
                if path.split("?", 1)[0].endswith(filename)
            ),
            None,
        )
        if not asset:
            raise RuntimeError(f"No se encontró {filename} en la página de login")
        with urlopen(f"{base_url}{asset}", timeout=5) as response:
            if response.status != 200:
                raise RuntimeError(f"{filename} respondió HTTP {response.status}")


def run_server(port: int, smoke_test: bool, admin_password: str) -> Path:
    validation_root_path: Path | None = None
    with TemporaryDirectory(prefix="its-validation-") as temporary:
        validation_root_path = Path(temporary)
        configure_environment(validation_root_path, admin_password)

        from cotizaciones import create_app

        application = create_app()
        server = make_server("127.0.0.1", port, application)
        base_url = f"http://127.0.0.1:{server.server_port}"
        print(f"Validación aislada disponible en {base_url}")
        print(f"Usuario: admin · Contraseña: {admin_password}")
        print(f"Datos temporales: {validation_root_path}")

        if smoke_test:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                smoke_check(base_url)
                print("Smoke test de recursos aprobado")
            finally:
                server.shutdown()
                thread.join(timeout=5)
                server.server_close()
            if thread.is_alive():
                raise RuntimeError("El servidor de validación no se detuvo")
        else:
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print("Deteniendo validación aislada")
            finally:
                server.server_close()

    if validation_root_path.exists():
        raise RuntimeError(
            f"No se eliminaron los datos temporales: {validation_root_path}"
        )
    print("Datos temporales eliminados")
    return validation_root_path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Inicia una instancia aislada para validación visual y funcional."
    )
    parser.add_argument("--port", type=int, default=5055)
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Comprueba recursos, cierra el servidor y limpia la instancia.",
    )
    args = parser.parse_args()
    admin_password = os.environ.get("VALIDATION_ADMIN_PASSWORD", DEFAULT_ADMIN_PASSWORD)
    run_server(args.port, args.smoke_test, admin_password)


if __name__ == "__main__":
    main()

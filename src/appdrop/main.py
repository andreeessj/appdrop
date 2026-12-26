"""Punto de entrada CLI y GUI de AppDrop."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from appdrop import APP_NAME, __version__


def build_parser() -> argparse.ArgumentParser:
    """Construye el parser de argumentos de línea de comandos."""
    parser = argparse.ArgumentParser(
        prog="appdrop",
        description="Instalador universal y gestor de actualizaciones para Linux.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"{APP_NAME} {__version__}",
    )
    parser.add_argument(
        "file",
        nargs="?",
        help="Ruta opcional a un archivo descargado (.AppImage, .deb, .tar.gz, .tar.xz, .zip, .sh)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Inicia AppDrop y opcionalmente abre un paquete pasado como argumento."""
    args_list = list(argv) if argv is not None else sys.argv[1:]
    parser = build_parser()
    parsed = parser.parse_args(args_list)

    initial_file: Path | None = None
    if parsed.file:
        initial_file = Path(parsed.file).expanduser().resolve()

    from appdrop.ui.app import AppDropApplication

    app = AppDropApplication(initial_file=initial_file)
    # Pasamos solo argv[0] porque ya procesamos los argumentos con argparse
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    raise SystemExit(main())

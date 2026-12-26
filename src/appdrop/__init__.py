"""AppDrop: instalador universal y gestor de actualizaciones para Linux."""

from pathlib import Path

__version__ = "0.5.0"

APP_ID = "io.github.appdrop.AppDrop"
APP_NAME = "AppDrop"
SYSTEM_HELPER_PATH = Path("/usr/local/libexec/appdrop-helper.sh")

__all__ = ["APP_ID", "APP_NAME", "SYSTEM_HELPER_PATH", "__version__"]

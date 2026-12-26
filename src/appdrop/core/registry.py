"""Registro SQLite de aplicaciones instaladas y archivos creados por AppDrop."""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB_PATH = Path.home() / ".local" / "share" / "appdrop" / "registry.db"

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS apps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    format TEXT NOT NULL,
    version TEXT NOT NULL DEFAULT '',
    exec_path TEXT NOT NULL DEFAULT '',
    icon_path TEXT NOT NULL DEFAULT '',
    desktop_file TEXT NOT NULL DEFAULT '',
    installed_files_json TEXT NOT NULL DEFAULT '[]',
    package_name TEXT NOT NULL DEFAULT '',
    installed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_apps_format ON apps(format);
CREATE INDEX IF NOT EXISTS idx_apps_package_name ON apps(package_name);
"""


@dataclass
class InstalledApp:
    """Representa una fila registrada en la tabla `apps`."""

    id: int | None
    name: str
    format: str
    version: str = ""
    exec_path: str = ""
    icon_path: str = ""
    desktop_file: str = ""
    installed_files: list[str] = field(default_factory=list)
    package_name: str = ""
    installed_at: str = ""


class AppRegistry:
    """CRUD seguro por hilos sobre SQLite para el historial de apps de AppDrop."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self._lock = threading.Lock()
        self._is_memory = db_path == ":memory:"
        if self._is_memory:
            self._db_target = ":memory:"
        else:
            path = Path(db_path).expanduser() if db_path is not None else DEFAULT_DB_PATH
            path.parent.mkdir(parents=True, exist_ok=True)
            self._db_target = str(path)

        self._conn = sqlite3.connect(self._db_target, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA_SQL)
            self._conn.commit()

    @property
    def db_path(self) -> str:
        """Ruta al archivo SQLite o `:memory:`."""
        return self._db_target

    @staticmethod
    def _row_to_app(row: sqlite3.Row) -> InstalledApp:
        try:
            files = json.loads(row["installed_files_json"] or "[]")
            if not isinstance(files, list):
                files = []
        except json.JSONDecodeError:
            files = []
        return InstalledApp(
            id=int(row["id"]),
            name=row["name"],
            format=row["format"],
            version=row["version"],
            exec_path=row["exec_path"],
            icon_path=row["icon_path"],
            desktop_file=row["desktop_file"],
            installed_files=[str(item) for item in files],
            package_name=row["package_name"],
            installed_at=row["installed_at"],
        )

    def add_app(self, app: InstalledApp) -> int:
        """Inserta una aplicación en el registro y devuelve su `id`."""
        installed_at = app.installed_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
        files_json = json.dumps(app.installed_files, ensure_ascii=False)
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO apps (
                    name, format, version, exec_path, icon_path,
                    desktop_file, installed_files_json, package_name, installed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    app.name,
                    app.format,
                    app.version,
                    app.exec_path,
                    app.icon_path,
                    app.desktop_file,
                    files_json,
                    app.package_name,
                    installed_at,
                ),
            )
            self._conn.commit()
            app_id = int(cursor.lastrowid)
        app.id = app_id
        app.installed_at = installed_at
        return app_id

    def get_app(self, app_id: int) -> InstalledApp | None:
        """Obtiene una aplicación por su clave primaria."""
        with self._lock:
            row = self._conn.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
        return self._row_to_app(row) if row is not None else None

    def find_by_name(self, name: str) -> InstalledApp | None:
        """Busca una aplicación por nombre exacto (sin distinguir mayúsculas)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM apps WHERE LOWER(name) = LOWER(?) ORDER BY id DESC LIMIT 1",
                (name,),
            ).fetchone()
        return self._row_to_app(row) if row is not None else None

    def find_by_package_name(self, package_name: str) -> InstalledApp | None:
        """Busca un paquete `.deb` por `package_name`."""
        if not package_name:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM apps WHERE LOWER(package_name) = LOWER(?) ORDER BY id DESC LIMIT 1",
                (package_name,),
            ).fetchone()
        return self._row_to_app(row) if row is not None else None

    def list_apps(
        self,
        format_filter: str | list[str] | tuple[str, ...] | None = None,
        search: str | None = None,
    ) -> list[InstalledApp]:
        """Lista aplicaciones registradas con filtros opcionales de formato y búsqueda."""
        clauses: list[str] = []
        params: list[str] = []

        if format_filter:
            if isinstance(format_filter, str):
                clauses.append("LOWER(format) = LOWER(?)")
                params.append(format_filter)
            else:
                placeholders = ", ".join("?" for _ in format_filter)
                clauses.append(f"LOWER(format) IN ({placeholders})")
                params.extend(f.lower() for f in format_filter)

        if search and search.strip():
            like = f"%{search.strip()}%"
            clauses.append("(name LIKE ? OR package_name LIKE ? OR version LIKE ?)")
            params.extend([like, like, like])

        query = "SELECT * FROM apps"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY id DESC"

        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [self._row_to_app(row) for row in rows]

    def update_app(self, app: InstalledApp) -> bool:
        """Actualiza un registro existente. Devuelve True si se actualizó alguna fila."""
        if app.id is None:
            raise ValueError("No se puede actualizar una aplicación sin `id`.")
        files_json = json.dumps(app.installed_files, ensure_ascii=False)
        with self._lock:
            cursor = self._conn.execute(
                """
                UPDATE apps
                SET name = ?, format = ?, version = ?, exec_path = ?, icon_path = ?,
                    desktop_file = ?, installed_files_json = ?, package_name = ?, installed_at = ?
                WHERE id = ?
                """,
                (
                    app.name,
                    app.format,
                    app.version,
                    app.exec_path,
                    app.icon_path,
                    app.desktop_file,
                    files_json,
                    app.package_name,
                    app.installed_at,
                    app.id,
                ),
            )
            self._conn.commit()
            return cursor.rowcount > 0

    def delete_app(self, app_id: int) -> bool:
        """Elimina una aplicación del registro. Devuelve True si existía."""
        with self._lock:
            cursor = self._conn.execute("DELETE FROM apps WHERE id = ?", (app_id,))
            self._conn.commit()
            return cursor.rowcount > 0

    def close(self) -> None:
        """Cierra la conexión subyacente con SQLite."""
        with self._lock:
            self._conn.close()

# AppDrop

![Version](https://img.shields.io/badge/version-0.5.0-3584e4?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![GTK4 / Libadwaita](https://img.shields.io/badge/UI-GTK4%20%2F%20Libadwaita-4A86CF?style=flat-square&logo=gnome&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-2ec27e?style=flat-square)

**Instalador universal de aplicaciones y gestor de actualizaciones APT para Ubuntu y Debian**, con interfaz nativa moderna en GTK4 / Libadwaita.

AppDrop está pensado para que cualquier usuario nuevo en Linux abra la terminal **una sola vez** para instalarlo. A partir de ese momento puede arrastrar instaladores descargados (o hacer doble clic en un `.AppImage`), desinstalar aplicaciones limpiamente y mantener su sistema actualizado sin memorizar comandos.

---

## Instalación en un solo comando

```bash
curl -fsSL https://raw.githubusercontent.com/andreeessj/appdrop/main/scripts/install.sh | bash
```

También puedes instalarlo desde una copia local del repositorio:

```bash
git clone https://github.com/andreeessj/appdrop.git
cd appdrop
./scripts/install.sh
```

> El instalador comprueba que el sistema use `apt`, instala las dependencias mínimas (`python3`, `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`, `desktop-file-utils`, `file`, `pkexec` y `libfuse2t64` con fallback a `libfuse2`), instala AppDrop en `/opt/appdrop`, configura la política de Polkit y asocia el doble clic predeterminado únicamente para archivos `.AppImage`.

---

## Formatos soportados

| Formato | Qué hace AppDrop | Destino | ¿Pide contraseña? |
| :--- | :--- | :--- | :--- |
| `.AppImage` | Copia la app, asigna permisos de ejecución, extrae el `.desktop` e ícono (con fallback automático `APPIMAGE_EXTRACT_AND_RUN=1` si falta `libfuse2`) y la agrega al menú | `~/Applications/` | No |
| `.tar.gz`, `.tgz`, `.tar.xz`, `.zip` | Inspecciona el índice sin extraer, valida rutas y symlinks seguros, colapsa la carpeta raíz, reutiliza el `.desktop` e ícono si existen, detecta apps Electron/Chromium (`--no-sandbox` + `Path=`) y rechaza código fuente sin binarios | `~/.local/opt/<app>/` + acceso en `~/.local/bin/` | No |
| `.deb` | Lee metadatos con `dpkg-deb` e instala/desinstala mediante `apt-get` usando el helper seguro con Polkit (`pkexec`) | Sistema (`/usr`) | Sí |
| `.sh`, `.run` | Muestra advertencia de seguridad obligatoria y vista previa del script antes de ejecutarlo | Ejecución controlada | Depende del script |

---

## Características principales

- **Drag & Drop y doble clic:** arrastra cualquier paquete a la ventana o haz doble clic sobre un `.AppImage` (`.zip`, `.tar.gz` y `.tar.xz` quedan disponibles en *Abrir con → AppDrop* sin alterar el comportamiento de Nautilus).
- **Soporte automático para apps Electron y de terminal:** detecta aplicaciones Electron/Chromium portables (ej. BalenaEtcher) generando un wrapper con `--no-sandbox` y `Path=`, y respeta `Terminal=true` usando `gio launch` para apps como Neovim.
- **Desinstalación limpia con SQLite:** registra cada app en `~/.local/share/appdrop/registry.db` junto con la lista exacta de archivos, carpetas, enlaces simbólicos e íconos creados, mostrando barra de progreso y confirmación detallada antes de borrar.
- **Actualizador del sistema con APT y Polkit:** consulta paquetes pendientes, muestra cambios de versión (`actual → nueva`), ejecuta `apt-get upgrade` con consola técnica en vivo y permite limpiar paquetes huérfanos (`apt autoremove`) mediante un helper privilegiado estrictamente restringido (`/usr/local/libexec/appdrop-helper.sh`).
- **Diseño nativo GTK4 / Libadwaita:** soporte completo de modo claro/oscuro con conmutador en la barra superior, tarjetas limpias, insignias por formato, consola oscura desplegable y operaciones 100% asíncronas (`threading.Thread` + `GLib.idle_add`).

<!--
## Capturas de pantalla

Agrega aquí tus capturas cuando estén listas, por ejemplo:
![Pestaña Instalar](docs/screenshots/install.png)
![Pestaña Mis Apps](docs/screenshots/apps.png)
![Pestaña Actualizar Sistema](docs/screenshots/updates.png)
-->

---

## Uso rápido

- **Desde el menú de aplicaciones:** busca y abre **AppDrop**.
- **Doble clic en `.AppImage`:** se abre directamente en la pestaña *Instalar* con el análisis listo.
- **Clic derecho → Abrir con AppDrop:** en archivos `.deb`, `.tar.gz`, `.tar.xz` o `.zip`.
- **Desde terminal (opcional):**
  ```bash
  appdrop /ruta/al/archivo.AppImage
  ```

---

## Pruebas

```bash
PYTHONPATH=src pytest -v
```

Si `pytest` no está instalado en tu sistema Ubuntu/Debian:

```bash
sudo apt install python3-pytest
```

---

## Desinstalación

Para eliminar AppDrop del sistema dejando intactas tus apps instaladas:

```bash
/opt/appdrop/scripts/uninstall.sh
```

Si también deseas borrar el registro local en `~/.local/share/appdrop`:

```bash
/opt/appdrop/scripts/uninstall.sh --purge-user-data
```

---

## Arquitectura

```text
appdrop/
├── scripts/
│   ├── install.sh           # Instalador local y vía curl | bash
│   ├── uninstall.sh         # Desinstalador limpio
│   └── appdrop-helper.sh    # Helper privilegiado restringido (Polkit/pkexec)
├── data/
│   ├── io.github.appdrop.AppDrop.desktop
│   ├── io.github.appdrop.AppDrop.policy
│   └── icons/appdrop.svg
├── src/appdrop/
│   ├── main.py              # Punto de entrada CLI + GUI
│   ├── core/                # Detector, registro SQLite, .desktop y APT
│   ├── handlers/            # Manejadores por formato (AppImage, tarball/zip, deb, script)
│   └── ui/                  # Interfaz GTK4 / Libadwaita y style.css
└── tests/                   # Suite de pruebas unitarias con pytest
```

---

## Autor

**Andrés Pantigoso**
- GitHub: [@andreeessj](https://github.com/andreeessj)
- Correo: [andresdavidps6@gmail.com](mailto:andresdavidps6@gmail.com)

---

## Licencia

Distribuido bajo la licencia **MIT**. Consulta el archivo [LICENSE](LICENSE) para más detalles.

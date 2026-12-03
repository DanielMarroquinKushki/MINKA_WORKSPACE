"""/copiar (0.2.30): copia al portapapeles la última respuesta mostrada (o la última salida de /buscar,
/grep o /leer) tal como se vio: sin bordes de paneles ni pie, con sus citas archivo:línea, y SIEMPRE
pasada por `security.redact_for_screen` (nunca el texto crudo). macOS: `pbcopy` por subprocess con lista
de argumentos y sin shell; sin portapapeles, un archivo temporal 0600 y se dice dónde quedó. El contenido
no se registra en logs ni en session_log."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile

from minka.core import security

NOTHING = "Nada que copiar: aún no hay una respuesta en esta sesión."
_last: str | None = None


def remember(text: str | None) -> None:
    """Guarda en memoria (solo proceso) el texto que acaba de mostrarse."""
    global _last
    if isinstance(text, str) and text.strip():
        _last = text


def last() -> str | None:
    return _last


def forget() -> None:
    global _last
    _last = None


def to_clipboard(text: str) -> str | None:
    """Intenta `pbcopy`; devuelve None si copió o la ruta del archivo temporal (0600) si no hubo portapapeles."""
    tool = shutil.which("pbcopy")
    if tool:
        try:
            subprocess.run([tool], input=text, text=True, timeout=5, check=True, capture_output=True)
            return None
        except (OSError, subprocess.SubprocessError):
            pass
    fd, path = tempfile.mkstemp(prefix="minka-copiar-", suffix=".md")  # mkstemp nace 0600
    try:
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    return path


def copiar_ultimo() -> str:
    """Mensaje para el REPL: "Copiado: N líneas, sin bordes" o dónde quedó el archivo."""
    if not _last:
        return NOTHING
    text, _ = security.redact_for_screen(_last.strip())
    lines = text.count("\n") + 1 if text else 0
    try:
        where = to_clipboard(text + "\n")
    except Exception as exc:  # noqa: BLE001 — nunca rompe el REPL
        return f"No se pudo copiar ({type(exc).__name__})."
    if where is None:
        return f"Copiado: {lines} líneas, sin bordes"
    return f"Sin portapapeles: guardado en {where} (0600). {lines} líneas, sin bordes"

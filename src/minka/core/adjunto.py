"""adjunto — /adjuntar (0.6.0, modo libre): un archivo o texto pegado que viaja UNA vez en el próximo mensaje user de
Minga. Nunca en el system ni en las herramientas (la huella de Minga no se mueve).

Antes de leer nada: `security.is_excluded` (la política de EXCLUDE_PATTERNS de las tools) y el tope de MAX_BYTES, solo
con el nombre y `stat`. Texto (archivo UTF-8 o pegado): `security.redact` antes de armar el bloque. Imágenes png/jpg:
no se pueden redactar, por eso el REPL pide confirmación explícita antes de adjuntarlas. En el historial de libre
solo queda `[adjunto: <nombre>]`.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path

from minka.core import security

MAX_BYTES = 5 * 1024 * 1024
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
PASTE_NAME = "texto pegado"


@dataclass
class Attachment:
    name: str
    kind: str  # "imagen" | "texto"
    blocks: list[dict]
    size: int
    redacted: int = 0

    def marker(self) -> str:
        return f"[adjunto: {self.name}]"


def resolve(raw: str) -> Path:
    return Path(raw.strip().strip("\"'")).expanduser()


def is_image(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_TYPES


def rejection(path: Path, cfg=None) -> str | None:
    """Motivo para no adjuntar, o None. No abre el archivo."""
    if security.is_excluded(path, cfg):
        security.note_excluded()
        return f"adjuntar: {path.name} {security.EXCLUDED_MESSAGE} (EXCLUDE_PATTERNS); no se leyó."
    if not path.is_file():
        return f"adjuntar: no existe el archivo {path}."
    size = path.stat().st_size
    if size > MAX_BYTES:
        return f"adjuntar: {path.name} pesa {size / 1048576:.1f} MB; el tope es {MAX_BYTES // 1048576} MB. No se leyó."
    return None


def image(path: Path) -> Attachment:
    data = path.read_bytes()
    block = {"type": "image", "source": {"type": "base64", "media_type": IMAGE_TYPES[path.suffix.lower()],
                                         "data": base64.standard_b64encode(data).decode("ascii")}}
    return Attachment(path.name, "imagen", [block], len(data))


def text(name: str, content: str) -> Attachment:
    safe, counts = security.redact(content)
    block = {"type": "text", "text": f"Adjunto «{name}»:\n\n{safe}"}
    return Attachment(name, "texto", [block], len(content.encode("utf-8")), sum(counts.values()))


def text_file(path: Path) -> Attachment:
    """Lanza UnicodeDecodeError si no es texto UTF-8."""
    return text(path.name, path.read_bytes().decode("utf-8"))

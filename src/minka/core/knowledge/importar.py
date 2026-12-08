"""importar — /importar (0.5.0): guarda en el conocimiento del proyecto activo el resultado de una sesión externa
(p. ej. de Claude Code), redactado y con aprobación. No llama al modelo.

Flujo: título y cuerpo pasan por `security.redact` ANTES de cualquier otra cosa; la vista previa además por
`redact_for_screen`. Si tras redactar `security.scan_text` aún ve un secreto de alta confianza (contraseña asignada,
llave `sk-`…), no se guarda. Al aprobar se escribe `<PROJECTS_DIR>/<proyecto>/knowledge/extracted/importado/
<fecha>-<slug>.md` con encabezado (título, fecha, origen "importado de sesión externa", quién aprobó) y el cuerpo
redactado; descartar no escribe nada. Por proyecto, nunca global. MINKA_PRIVATE=1 no importa (no deja texto en disco).
La entrada se indexa en `knowledge_docs` si el RAG está activo, para que /buscar la encuentre.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from minka.core import security

ORIGIN = "importado de sesión externa"
SUBDIR = "importado"
END_MARK = "."
SLUG_CHARS = 60
_SLUG_RE = re.compile(r"[^a-z0-9]+")


@dataclass
class Entry:
    title: str
    text: str  # entrada completa ya redactada (lo único que puede tocar disco)
    redacted: int  # redacciones aplicadas (solo conteo)
    blocked: list[str]  # tipos de secreto que siguen tras redactar: si hay alguno, no se guarda


def target_dir(cfg, project: str) -> Path:
    return Path(cfg.PROJECTS_DIR) / project / "knowledge" / "extracted" / SUBDIR


def unavailable(cfg, project: str | None) -> str | None:
    """Motivo por el que no se puede importar, o None."""
    if not project:
        return "importar: no hay proyecto activo; usa --project o DEFAULT_PROJECT."
    if getattr(cfg, "PRIVATE_MODE", False):
        return "importar: apagado con MINKA_PRIVATE=1 (no se deja texto en disco)."
    return None


def collect(lines: list[str]) -> tuple[list[str], bool]:
    """Líneas del cuerpo hasta la primera que sea solo "." (excluida). (cuerpo, terminó)."""
    body: list[str] = []
    for line in lines:
        if line.strip() == END_MARK:
            return body, True
        body.append(line)
    return body, False


def slug(title: str) -> str:
    plain = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    return (_SLUG_RE.sub("-", plain).strip("-")[:SLUG_CHARS].strip("-")) or "sesion"


def build(title: str, body: str, user: str, now: datetime | None = None) -> Entry:
    """Redacta título y cuerpo antes de todo y arma la entrada Markdown."""
    safe_title, c1 = security.redact(" ".join((title or "").split()))
    safe_body, c2 = security.redact((body or "").strip("\n"))
    when = (now or datetime.now().astimezone()).strftime("%Y-%m-%d %H:%M")
    text = (
        f"# {safe_title or 'Sesión importada'}\n\n"
        f"- Fecha: {when}\n"
        f"- Origen: {ORIGIN}\n"
        f"- Aprobado por: {user}\n\n"
        f"{safe_body}\n"
    )
    text = security.redact(text)[0]
    blocked = sorted({h["kind"] for h in security.scan_text(text, "importado.md")
                      if h.get("kind") in security.HIGH_CONFIDENCE_IDS})
    return Entry(safe_title, text, sum(c1.values()) + sum(c2.values()), blocked)


def preview(entry: Entry) -> str:
    return security.redact_for_screen(entry.text)[0]


def save(cfg, project: str, entry: Entry, now: datetime | None = None) -> Path:
    """Escribe la entrada (ya redactada) sin pisar otra; devuelve la ruta. Nunca recibe texto crudo."""
    if entry.blocked:
        raise ValueError(f"secretos sin redactar: {', '.join(entry.blocked)}")
    base = target_dir(cfg, project)
    base.mkdir(parents=True, exist_ok=True)
    day = (now or datetime.now().astimezone()).strftime("%Y-%m-%d")
    stem = f"{day}-{slug(entry.title)}"
    path = base / f"{stem}.md"
    n = 2
    while path.exists():
        path = base / f"{stem}-{n}.md"
        n += 1
    path.write_text(entry.text, encoding="utf-8")
    return path


def index(cfg, project: str, path: Path) -> str:
    """Indexa la entrada en knowledge_docs para /buscar. Una línea con el resultado; nunca lanza."""
    if not getattr(cfg, "RAG_ENABLED", False):
        return "sin indexar: RAG_ENABLED=False (/buscar no la verá; /grep sí)."
    try:
        from minka.core.tools.rag import indexer

        chunks = indexer.index_knowledge_file(cfg, path, project)
    except Exception as exc:  # noqa: BLE001 — sin chromadb, sin modelo local, índice roto…
        return f"sin indexar ({type(exc).__name__}); corre `minka --index-knowledge` para que /buscar la vea."
    return f"indexada en knowledge_docs ({chunks} sección(es))."

"""ayuda — /ayuda del REPL (0.2.25): guía contextual a coste cero, sin modelo y sin tocar el router.

Con knowledge del proyecto (`knowledge/extracted/*.md` con contenido): repos y rama, la sección "Próximo
paso" del contexto vivo (redactada para pantalla) y tres preguntas sugeridas por plantilla sobre datos reales.
Sin knowledge: dos líneas sobre qué es minka y la propuesta de `minka knowledge init`. Nunca imprime un
archivo completo. Todo lo que sale a pantalla pasa por `security.redact_for_screen`; con MINKA_PRIVATE=1 no se
lee `knowledge/team/`.
"""

from __future__ import annotations

import re
from pathlib import Path

from minka._app import APP_NAME
from minka.core import security
from minka.core.memory import checkpoint
from minka.core.memory.live_context import last_real_entry

TITLE = "Ayuda"
NEXT_STEP_RE = re.compile(r"^##\s+pr[oó]ximo(?:s)?\s+paso(?:s)?\b", re.IGNORECASE)
HEADING_RE = re.compile(r"^##\s+(.+?)\s*#*\s*$")
TICKET_RE = re.compile(r"\*?\s*Ticket:\s*([^*\n—]+)")
ENTRY_DATE_RE = re.compile(r"^## (\d{4}-\d{2}-\d{2})")
NEXT_STEP_MAX_LINES = 8
NO_PROJECT = (
    f"No hay proyecto activo: `{APP_NAME} --project <nombre>` o DEFAULT_PROJECT en config_local.py. "
    f"Para crear uno: `{APP_NAME} new <nombre>` (o `--new-project`)."
)
# Encabezados que no sirven para una pregunta sugerida: se salta al siguiente.
GENERIC_HEADINGS = frozenset({"vista general", "resumen", "introducción", "introduccion", "overview", "índice", "indice", "contenido"})


def plain(text: str) -> str:
    """Texto sin la negrita de Markdown (`**`), que en la terminal se vería literal."""
    return (text or "").replace("**", "")


def knowledge_present(config, project: str | None) -> bool:
    """Hay knowledge propio si `knowledge/extracted/` tiene algún .md con contenido. Solo mira tamaños."""
    if not project:
        return False
    base = Path(config.PROJECTS_DIR) / project / "knowledge" / "extracted"
    if not base.is_dir():
        return False
    return any(p.is_file() and p.stat().st_size > 0 for p in base.glob("*.md"))


def next_step(text: str, max_lines: int = NEXT_STEP_MAX_LINES) -> list[str]:
    """Líneas de la sección "## Próximo paso" del contexto vivo, hasta el siguiente `##`, recortadas a `max_lines`."""
    lines = (text or "").splitlines()
    start = next((i for i, ln in enumerate(lines) if NEXT_STEP_RE.match(ln)), None)
    if start is None:
        return []
    out: list[str] = []
    for ln in lines[start + 1 :]:
        if ln.startswith("## "):
            break
        if ln.strip():
            out.append(ln.rstrip())
    if len(out) > max_lines:
        out = out[:max_lines] + ["…"]
    return out


def ticket(text: str) -> str | None:
    m = TICKET_RE.search(text or "")
    return m.group(1).strip() if m else None


def first_heading(config, project: str | None) -> str | None:
    """Primer `##` de knowledge/extracted/architecture.md que no sea genérico (GENERIC_HEADINGS); None si no hay."""
    if not project:
        return None
    path = Path(config.PROJECTS_DIR) / project / "knowledge" / "extracted" / "architecture.md"
    if not path.is_file():
        return None
    for ln in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        m = HEADING_RE.match(ln)
        if not m:
            continue
        heading = plain(m.group(1)).strip("` ")
        if heading and heading.lower() not in GENERIC_HEADINGS:
            return heading
    return None


def last_session_date(config, project: str | None) -> str | None:
    """Fecha de la última entrada real del session_log; None sin archivo o con MINKA_PRIVATE=1 (team/ no se lee)."""
    if not project or getattr(config, "PRIVATE_MODE", False):
        return None
    entry = last_real_entry(Path(config.PROJECTS_DIR) / project / "knowledge" / "team" / "session_log.md")
    m = ENTRY_DATE_RE.match(entry or "")
    return m.group(1) if m else None


def repo_labels(branches) -> list[str]:
    """`alias@rama` por repo a partir de RepoBranches (o vacío)."""
    infos = getattr(branches, "infos", None) or {}
    base = next((i.base for i in infos.values() if getattr(i, "base", None)), "master").removeprefix("origin/")
    return [i.label(base) for i in infos.values()]


def suggested_questions(project: str, ticket_id: str | None, repos: list[str], since: str | None, heading: str | None) -> list[str]:
    """Tres preguntas por plantilla sobre datos reales (nunca inventados): ticket, repo@rama y un tema del knowledge."""
    q1 = f"¿Qué quedó pendiente de {ticket_id}?" if ticket_id else f"¿Qué quedó pendiente en {project}?"
    repo = repos[0].split(" (")[0] if repos else project
    q2 = f"¿Qué cambió en {repo} desde {since}?" if since else f"¿Cómo está organizado {repo}?"
    q3 = f"¿Cómo funciona {heading}?" if heading else f"¿Qué riesgos tiene el código de {project}?"
    return [q1, q2, q3]


def no_knowledge_lines(project: str) -> list[str]:
    return [
        f"{APP_NAME} analiza, revisa y propone cambios en los repos de {project} con agentes que citan archivo:línea",
        "y verifican cada cita contra el código. Sin knowledge del proyecto trabaja a ciegas y gasta más.",
        f"Empieza con `{APP_NAME} knowledge init --project {project}`: genera un borrador sin modelo (árbol, módulos,",
        "imports, README y git log, con citas verificadas) y lo muestra antes de copiarlo a knowledge/extracted/.",
    ]


def build(config, project: str | None, branches=None, live=None, render_mode: bool = False) -> list[str]:
    """Líneas de /ayuda, ya redactadas para pantalla. `live` es el LiveContext de la sesión (o None). `render_mode`
    (0.4.1) añade /modo a la línea "También:" y (0.5.0, 0.6.0) /importar y /adjuntar; en crudo la ayuda es la de siempre."""
    if not project:
        return [NO_PROJECT]
    resume = checkpoint.detail_lines(checkpoint.load(config, project))  # 0.3.1; [] sin punto de control
    if not knowledge_present(config, project):
        return no_knowledge_lines(project) + resume

    repos = repo_labels(branches)
    live_text = getattr(live, "text", "") or ""
    steps = next_step(live_text)
    since = last_session_date(config, project)
    lines: list[str] = [f"Repos: {' | '.join(repos) if repos else 'sin REPOS configurados'}"]
    if since:
        lines.append(f"Última sesión registrada: {since}")
    lines.extend(resume)
    if steps:
        lines.append("Próximo paso:")
        lines.extend(f"  {s}" for s in steps)
    else:
        lines.append("Próximo paso: sin sección en el contexto vivo (active-context/<proyecto>.md).")
    lines.append("Preguntas sugeridas:")
    lines.extend(f"  · {q}" for q in suggested_questions(project, ticket(live_text), repos, since, first_heading(config, project)))
    modo = " /modo," if render_mode else ""
    importar = " /importar, /adjuntar," if render_mode else ""  # 0.5.0 y 0.6.0: ídem
    tokens = " /tokens," if render_mode else ""  # 0.8.3: ídem
    lines.append(f"También: /status, /persona,{modo} /detalle,{tokens} /bien, /mal, /buscar, /grep, /leer (sin modelo),{importar} /copiar, salir.")
    return [security.redact_for_screen(plain(ln))[0] for ln in lines]

"""shell — presentación nivel 2 del REPL (0.2.22): encabezado de arranque, barra inferior y /status en paneles.

Solo donde `render.should_render` da verdadero y el REPL corre con TTY (`nivel2` en main.py). En modo plano,
--quiet, --json-out, MINKA_SOURCE=bridge o sin TTY nada de esto se usa y la salida es la de siempre. Sin Rich Live
ni dependencias nuevas; sin red ni modelo: todo sale de config, del orquestador en memoria, de git local y del
caché local del SSO.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from rich.console import Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

TAGLINE = "minga: trabajo en equipo entre personas y agentes sobre tu código"
SHORTCUTS = "/ayuda /status /modo /detalle /bien /mal /buscar /grep /leer /copiar"
PROMPT_END = "› "
MIXED_BRANCHES = "ramas mixtas"
BRANCH_TIMEOUT = 2.0  # segundos por repo (git de solo lectura)
TOOLBAR_MIN_WIDTH = 20


def cwd_repo(cwd: Path | None = None) -> tuple[str, str] | None:
    """(nombre del repo, rama) del directorio actual si es un repositorio git; None si no. Solo git local."""
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=5)
        if top.returncode != 0 or not top.stdout.strip():
            return None
        branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=5)
        return Path(top.stdout.strip()).name, (branch.stdout.strip() if branch.returncode == 0 else "?")
    except (OSError, subprocess.SubprocessError):
        return None


def backend_label(cfg) -> str:
    if getattr(cfg, "USE_BEDROCK", False):
        return f"Bedrock · perfil {getattr(cfg, 'AWS_PROFILE', '?')}"
    return "API directa"


def header(cfg, *, version: str, repo: tuple[str, str] | None, sso_minutes: int | None, project: str | None, origin: str | None) -> Group:
    """Marca + frase y un panel con versión, proyecto (y cómo se resolvió), backend, topes y repo del cwd."""
    from minka.core.orchestrator import budget

    rows = Table.grid(padding=(0, 2))
    rows.add_column(style="dim", no_wrap=True)
    rows.add_column()
    rows.add_row("versión", version)
    rows.add_row("proyecto", f"{project} ({origin})" if project and origin else (project or "sin proyecto"))
    rows.add_row("backend", backend_label(cfg))
    if getattr(cfg, "USE_BEDROCK", False):
        sso = "token SSO vigente" if sso_minutes and sso_minutes > 0 else "sin token SSO vigente (aws sso login)"
        if sso_minutes and sso_minutes > 0:
            sso += f" · {sso_minutes} min"
        rows.add_row("sesión AWS", Text(sso, style="green" if sso_minutes and sso_minutes > 0 else "yellow"))
    daily = float(getattr(cfg, "DAILY_MAX_USD", 0) or 0)
    rows.add_row(
        "topes",
        f"sesión ${budget.session_max_usd():.2f} · ráfaga {budget.burst_n()} corridas a <{budget.burst_gap_seconds():g} s"
        + (f" · aviso diario ${daily:.2f} (solo avisa)" if daily > 0 else ""),
    )
    if repo:
        rows.add_row("repo (cwd)", f"{repo[0]}@{repo[1]}")
    title = Text.assemble(("minka", "bold blue"), ("  ", ""), (TAGLINE, "dim"))
    return Group(title, Panel(rows, border_style="blue", expand=False))


def fit(text: str, width: int | None) -> str:
    """Recorta a `width` columnas con elipsis; con ancho desconocido o mínimo devuelve el texto."""
    if not width or width < TOOLBAR_MIN_WIDTH or len(text) <= width:
        return text
    return text[: max(width - 1, 1)] + "…"


def toolbar_text(*, project: str | None, repo: tuple[str, str] | None, turns: int, session_usd: float, ceiling: float, width: int | None = None, mode: str | None = None) -> str:
    """Barra inferior: proyecto · [modo] · repo@rama · turnos · gasto/tope · atajos. Se recalcula en cada redibujo.
    `mode` (0.4.0) solo lo pasa el modo libre: en guiado la barra es la de siempre."""
    parts = [project or "sin proyecto"]
    if mode:
        parts.append(f"modo {mode}")
    if repo:
        parts.append(f"{repo[0]}@{repo[1]}")
    parts.append(f"{turns} turno{'s' if turns != 1 else ''}")
    parts.append(f"${session_usd:.2f}/{'∞' if ceiling <= 0 else f'${ceiling:.2f}'}")
    parts.append(SHORTCUTS)
    return fit(" · ".join(parts), width or shutil.get_terminal_size((0, 0)).columns)


# Estilo de la barra inferior (prompt_toolkit): sin el fondo invertido por defecto, solo los 16 colores ANSI
# (tonos tenues). Con NO_COLOR, sin color alguno.
TOOLBAR_STYLE = {
    "bottom-toolbar": "noreverse bg:ansiblack ansigray",
    "bottom-toolbar.text": "noreverse",
    "bottom-toolbar.project": "noreverse bold ansicyan",
    "bottom-toolbar.mode": "noreverse bold ansigreen",
    "bottom-toolbar.repo": "noreverse ansiyellow",
    "bottom-toolbar.turns": "noreverse ansigray",
    "bottom-toolbar.cost": "noreverse ansimagenta",
    "bottom-toolbar.keys": "noreverse ansibrightblack",
    "bottom-toolbar.sep": "noreverse ansibrightblack",
}
TOOLBAR_STYLE_NO_COLOR = {k: "noreverse" for k in TOOLBAR_STYLE}


def toolbar_style() -> dict[str, str]:
    import os

    return TOOLBAR_STYLE_NO_COLOR if os.environ.get("NO_COLOR") else TOOLBAR_STYLE
_SEGMENT_CLASSES = ("project", "repo", "turns", "cost", "keys")


def toolbar_segments(text: str) -> list[tuple[str, str]]:
    """El texto de la barra partido por " · " como pares (clase, texto) para prompt_toolkit; mismo contenido."""
    parts = text.split(" · ")
    has_mode = len(parts) > 1 and parts[1].startswith("modo ")  # 0.4.1: el segmento del modo libre tiene su clase
    rest = parts[1:] if not has_mode else parts[2:]
    if len(rest) + 1 < len(_SEGMENT_CLASSES):  # sin repo: el segundo hueco no es repo
        classes = [c for c in _SEGMENT_CLASSES if c != "repo"]
    else:
        classes = list(_SEGMENT_CLASSES)
    if has_mode:
        classes.insert(1, "mode")
    out: list[tuple[str, str]] = []
    for i, part in enumerate(parts):
        if i:
            out.append(("class:bottom-toolbar.sep", " · "))
        cls = classes[i] if i < len(classes) else "keys"
        out.append((f"class:bottom-toolbar.{cls}", part))
    return out


def _mark(text: str) -> Text:
    style = "green" if text.startswith("✓") else "red" if text.startswith("✗") else "yellow" if text.startswith("⚠") else ""
    return Text(text, style=style)


def status_panels(fields: dict) -> list[Panel]:
    """/status por secciones a partir de los mismos campos de hoy (main._status_fields); color por ✓/✗."""
    sesion = Table.grid(padding=(0, 2))
    sesion.add_column(style="dim", no_wrap=True)
    sesion.add_column()
    sesion.add_row("Sesión AWS", _mark(fields["aws"]))
    sesion.add_row("Backend", fields["backend"])
    sesion.add_row("Gasto", fields["gasto"])
    sesion.add_row("Nivel", fields["nivel"])
    proyecto = Table.grid(padding=(0, 2))
    proyecto.add_column(style="dim", no_wrap=True)
    proyecto.add_column()
    repos = Text()
    for i, part in enumerate(fields["repos"]):
        if i:
            repos.append(" | ")
        repos.append_text(_mark(part))
    proyecto.add_row("Repos", repos if fields["repos"] else Text("—"))
    proyecto.add_row("Ramas", fields["ramas"] or "—")
    proyecto.add_row("RAG", fields["rag"])
    memoria = Table.grid(padding=(0, 2))
    memoria.add_column(style="dim", no_wrap=True)
    memoria.add_column()
    memoria.add_row("Memoria", fields["memoria"])
    memoria.add_row("Feedback", fields["feedback"])
    return [
        Panel(sesion, title="Sesión", border_style="cyan", expand=False),
        Panel(proyecto, title="Proyecto y repos", border_style="cyan", expand=False),
        Panel(memoria, title="Memoria y feedback", border_style="cyan", expand=False),
    ]


# -- prompt con contexto (0.2.30): "proyecto · rama › " --------------------------------------------------


def current_branches(repos: dict | None, timeout: float = BRANCH_TIMEOUT) -> dict[str, str | None]:
    """Rama checkouteada por alias con `git rev-parse --abbrev-ref HEAD` (lista de argumentos, sin shell,
    timeout por repo). None cuando no se pudo leer. Nunca lanza."""
    out: dict[str, str | None] = {}
    for alias, path in (repos or {}).items():
        if not path:
            continue
        try:
            proc = subprocess.run(
                ["git", "-C", str(path), "rev-parse", "--abbrev-ref", "HEAD"],
                capture_output=True, text=True, timeout=timeout,
            )
            out[alias] = proc.stdout.strip() or None if proc.returncode == 0 else None
        except (OSError, subprocess.SubprocessError, ValueError):
            out[alias] = None
    return out


def prompt_text(project: str | None, branches: dict[str, str | None] | None) -> str:
    """Prompt del REPL: "proyecto · rama › " si todos los repos están en la misma rama, "proyecto · ramas
    mixtas › " si no (o si alguna no se pudo leer); sin repos, "proyecto › "; sin proyecto, el prompt de siempre."""
    if not project:
        from minka.core.repl_input import PROMPT

        return PROMPT
    values = list((branches or {}).values())
    if not values:
        return f"{project} {PROMPT_END}"
    if all(values) and len(set(values)) == 1:
        return f"{project} · {values[0]} {PROMPT_END}"
    return f"{project} · {MIXED_BRANCHES} {PROMPT_END}"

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

from rich.cells import cell_len
from rich.console import Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

TAGLINE = "personas + agentes sobre tu código"
# Logo del banner (0.8.1): tejido, marca y lema. Estilo por línea: ámbar, verde y tenue.
LOGO = (
    "   ╱╲  ╱╲",
    "  ╱  ╲╱  ╲",
    "  ╲  ╱╲  ╱",
    "   ╲╱  ╲╱",
    "█   █  ███  █   █  █   █   ███",
    "██ ██   █   ██  █  █  █   █   █",
    "█ █ █   █   █ █ █  ███   █████",
    "█   █   █   █  ██  █  █  █   █",
    "█   █  ███  █   █  █   █  █   █",
    TAGLINE,
)
_LOGO_STYLES = ("yellow",) * 4 + ("green",) * 5 + ("dim",)
LOGO_MARK = "╱╲"
BANNER_GAP = 3  # columnas entre el logo y el panel
PERSONA_DEFAULT = "por defecto"
# Los mismos comandos, en el mismo orden, que la línea "Comandos:" del arranque en modo render (main.py).
SHORTCUTS = "/ayuda /status /persona /modo /clear /detalle /tokens /blame /buscar /grep /leer /importar /adjuntar /copiar /bien /mal"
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


class Banner:
    """Encabezado de arranque (0.8.1), sin caja. Si cabe en el ancho disponible: logo a la izquierda y panel de datos
    a la derecha; si no, una sola línea compacta. Decide al dibujarse, con el ancho real de la consola."""

    def __init__(self, title: str, rows: list[tuple[str, Text]], parts: list[str]) -> None:
        self.title, self.rows, self.parts = title, rows, parts

    def compact(self, width: int) -> Text:
        """`╱╲ minka versión · proyecto · modo · persona: tono · retomando fecha` en una línea. Si no cabe caen los
        tramos del final (nunca la versión); lo que aún sobre se corta con elipsis."""
        parts = list(self.parts)
        while len(parts) > 1 and cell_len(f"{LOGO_MARK} minka " + " · ".join(parts)) > width:
            parts.pop()
        return Text.assemble((LOGO_MARK, "yellow"), " ", ("minka", "bold green"), " ", (" · ".join(parts), "dim"),
                             no_wrap=True, overflow="ellipsis")

    def wide(self) -> Table:
        logo = Text(no_wrap=True)
        for n, line in enumerate(LOGO):
            logo.append(line + ("\n" if n < len(LOGO) - 1 else ""), style=_LOGO_STYLES[n])
        data = Table.grid(padding=(0, 2))
        data.add_column(style="dim", no_wrap=True)
        data.add_column(no_wrap=True)
        for label, value in self.rows:
            data.add_row(label, value)
        grid = Table.grid(padding=(0, BANNER_GAP))
        grid.add_column(no_wrap=True)
        grid.add_column()
        grid.add_row(logo, Group(Text(self.title, style="bold cyan"), Text("─" * len(self.title), style="dim"), data))
        return grid

    def min_width(self) -> int:
        """Columnas que necesita el banner ancho sin cortar nada: logo + separación + panel."""
        panel = max(cell_len(label) for label, _ in self.rows) + 2 + max(cell_len(value.plain) for _, value in self.rows)
        return max(cell_len(line) for line in LOGO) + BANNER_GAP + max(panel, cell_len(self.title))

    def __rich_console__(self, console, options):
        yield self.wide() if options.max_width >= self.min_width() else self.compact(options.max_width)


def header(
    cfg, *, version: str, sso_minutes: int | None, project: str | None, origin: str | None,
    repo: tuple[str, str] | None = None, user: str | None = None, persona: dict | None = None, mode: str | None = None,
    last_session: str | None = None, spent_today: float | None = None, memory: str | None = None,
) -> Banner:
    """Banner de arranque: logo + panel `usuario@proyecto` con versión, proyecto (y cómo se resolvió), backend, sesión
    AWS, persona, modo, última sesión, gasto de hoy y memoria; o la línea compacta si no cabe. Los topes están en
    /status (0.7.0). `repo` se acepta por compatibilidad y ya no se muestra (0.8.1): sigue en la barra inferior.
    `persona` es la ya resuelta (`persona.resolve`) o None sin archivo; `last_session`, el `ts` del punto de control."""
    name = project or "sin proyecto"
    if getattr(cfg, "USE_BEDROCK", False):
        live = bool(sso_minutes and sso_minutes > 0)
        sso = Text(f"token SSO vigente · {sso_minutes} min" if live else "sin token SSO vigente (aws sso login)",
                   style="green" if live else "yellow")
    else:
        sso = Text("n/a (API directa)")
    mode = mode or "guiado"
    rows = [
        ("versión", Text(version)),
        ("proyecto", Text(f"{project} ({origin})" if project and origin else name)),
        ("backend", Text(backend_label(cfg))),
        ("sesión AWS", sso),
        ("persona", Text(f"{persona['tono']} · {persona['idioma']}" if persona else PERSONA_DEFAULT)),
        ("modo", Text(mode)),
        ("última ses.", Text(last_session or "—")),
        ("gasto hoy", Text("—" if spent_today is None else f"${spent_today:.2f}")),
        ("memoria", Text(memory or "—")),
    ]
    parts = [version, name, mode, f"persona: {persona['tono'] if persona else PERSONA_DEFAULT}"]
    if last_session:
        parts.append(f"retomando {last_session.split()[0]}")
    return Banner(f"{user or 'tú'}@{name}", rows, parts)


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


# Estilo de la barra inferior (prompt_toolkit): sin el fondo invertido por defecto ni fondo de color (0.8.2: se
# distingue solo por el color del texto), solo los 16 colores ANSI (tonos tenues). Con NO_COLOR, sin color alguno.
TOOLBAR_STYLE = {
    "bottom-toolbar": "noreverse ansigray",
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
    if fields.get("tokens"):
        sesion.add_row("Tokens", fields["tokens"])
    if fields.get("topes"):
        sesion.add_row("Topes", fields["topes"])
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


# -- /tokens (0.8.3): tokens por tarea de la sesión ------------------------------------------------------

TOKENS_EMPTY = "Sin tareas con agente en esta sesión."
TOKENS_TASK_CHARS = 48
TOKENS_SCOPE_NOTE = "(sin planner)"
_INPUT_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


def _thousands(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def token_counts(record: dict) -> tuple[int, int, int]:
    """(entrada, salida, leído de caché) de un registro de corrida. Entrada = todo lo enviado: sin caché + escrito a
    caché + leído de caché, los mismos campos del SDK con los que se calcula el costo."""
    tokens = record.get("tokens") or {}
    return (sum(int(tokens.get(k) or 0) for k in _INPUT_KEYS), int(tokens.get("output_tokens") or 0),
            int(tokens.get("cache_read_input_tokens") or 0))


def session_tokens(runs: list[dict]) -> int:
    """Total de tokens (entrada + salida) de las tareas con agente de la sesión."""
    return sum(sum(token_counts(run["record"])[:2]) for run in runs or ())


def tokens_view(runs: list[dict], width: int | None = None) -> Group | Text:
    """/tokens: una fila por tarea con agente (tarea, agente, entrada, salida, total, costo), la fila de total de la
    sesión y los tokens leídos de caché. `runs` = [{"task": pedido ya redactado, "agents": etiqueta, "record":
    registro}]. Con `width` (ancho de la consola) la columna de la tarea se recorta para que los números nunca se
    corten."""
    if not runs:
        return Text(TOKENS_EMPTY, style="dim")
    sums = [0, 0, 0]
    costs = [run["record"].get("cost_usd") for run in runs]
    rows = []
    for run, cost in zip(runs, costs, strict=True):
        tin, tout, cached = token_counts(run["record"])
        sums = [sums[0] + tin, sums[1] + tout, sums[2] + cached]
        rows.append([" ".join((run.get("task") or "").split()), run.get("agents") or "?", _thousands(tin),
                     _thousands(tout), _thousands(tin + tout), "$–" if cost is None else f"${cost:.2f}"])
    foot = ["total sesión", "", _thousands(sums[0]), _thousands(sums[1]), _thousands(sums[0] + sums[1]),
            f"${sum(c for c in costs if c is not None):.2f}"]
    heads = ["tarea", "agente", "entrada", "salida", "total", "costo"]
    fixed = sum(max(cell_len(r[n]) for r in [heads, foot, *rows]) for n in range(1, 6)) + 2 * 5  # columnas + separación
    task_w = min(TOKENS_TASK_CHARS, max(len(foot[0]), (width or 200) - fixed))
    table = Table(box=None, pad_edge=False, padding=(0, 2, 0, 0), header_style="dim", show_footer=True, footer_style="bold")
    for n, name in enumerate(heads):
        table.add_column(name, footer=foot[n], justify="left" if n < 2 else "right", no_wrap=True,
                         style="dim" if n == 1 else None)
    for row in rows:
        table.add_row(row[0] if len(row[0]) <= task_w else row[0][: task_w - 1] + "…", *row[1:])
    notes = Text(f"leído de caché: {_thousands(sums[2])} tokens (prefijo reutilizado) · entrada = todo lo enviado · "
                 f"costo {TOKENS_SCOPE_NOTE}", style="dim")
    return Group(table, notes)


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

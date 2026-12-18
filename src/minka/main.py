"""
dev-agent — punto de entrada.

Conversación natural en terminal con el orquestador multi-agente.

Uso:
    minka                      # modo interactivo (chat con historial)
    minka "analiza los riesgos del repo <alias>"
    minka "analiza X" --agent architecture      # salta el planner
    minka "analiza X" --agent report --json-out /tmp/r.json
    minka --debug              # muestra input/output de cada tool call
    minka --level 3
    minka --index-repos        # Nivel 4 (RAG) — indexa código Go
    minka --index-knowledge    # Nivel 4 (RAG) — indexa .md de knowledge
    minka init                 # onboarding guiado: DATA_DIR, config_local.py, .env, REPOS y backend
    minka doctor               # diagnóstico local (Python, uv, SSO, REPOS, chromadb, proyecto)
    minka --init                       # solo copia las plantillas (sin preguntas)
    minka new mi-proyecto      # crea un proyecto nuevo (alias: --new-project)
    minka knowledge check --project P  # verifica las citas archivo:línea del knowledge
    minka stats [--day YYYY-MM-DD | --month YYYY-MM] [--project P] [--agent A]
    minka stats --salud [--semana AAAA-MM-DD] [--crudo]  # salud por semana ISO; n siempre visible
    minka stats --purge --que metricas|logs|feedback|todo [--before AAAA-MM-DD] [--yes]
    minka evals routing --runs 3 [--json-out r.json]  # solo planner; cuesta tokens
    minka "analiza X" --quiet  # sin la línea final de tokens/costo (stderr)
    minka "analiza X" --plain  # respuesta sin renderizar Markdown (también MINKA_PLAIN=1;
                               # sin TTY, --json-out, --quiet y bridge ya salen crudas)
    minka "analiza X" --completo  # sin el perfil breve de las consultas puntuales
    minka --help

Comandos del modo interactivo:
    /status  — estado del sistema (sesión AWS, backend, repos, memoria, nivel)
    /clear   — limpia el historial de la sesión actual (y la investigación oculta)
    /detalle [N] — investigación de los pasos previos del último pedido (o del pedido N);
               en planes de varios agentes solo se imprime el último paso (--completo y
               --debug lo muestran todo; sin TTY, --plain o --json-out también)
    salir    — termina la sesión
    Enter envía; Alt+Enter inserta un salto de línea. Un pegado de varias líneas se
    muestra colapsado ("Pegado #N +M líneas") y se expande al enviarlo (solo con TTY).
"""

import json
import os
import re
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.prompt import Confirm
from rich.table import Table
from typer.core import TyperGroup

from minka._app import APP_NAME, PLAIN_ENV, QUIET_ENV, SOURCE_ENV
from minka.config_loader import config
from minka.core import metrics, minga, portapapeles, progress, render, sin_modelo, trace_log
from minka.core.orchestrator import budget, router


class _TaskOrCommandGroup(TyperGroup):
    """`minka stats` es un subcomando; `minka "estadísticas de hoy"` es una tarea.

    Click deja que el argumento posicional `task` del callback se coma el primer
    token, así que un subcomando nunca llegaría a despacharse. Si lo que quedó
    en `task` es el nombre de un subcomando, se reinterpreta como tal y el resto
    de tokens pasan a ser sus argumentos (--day, --month...).
    """

    def _first_positional(self, ctx, args: list[str]) -> str | None:
        value_opts = {
            opt
            for param in self.get_params(ctx)
            if getattr(param, "is_flag", None) is False
            for opt in (*param.opts, *param.secondary_opts)
        }
        expect_value = False
        for tok in args:
            if expect_value:
                expect_value = False
                continue
            if tok.startswith("-") and tok != "-":
                expect_value = tok in value_opts
                continue
            return tok
        return None

    def parse_args(self, ctx, args):
        # Con una tarea, las opciones pueden ir después (`minka "x" --agent report`,
        # como las manda el bridge); con un subcomando, lo que sigue es suyo.
        # El parser lee la bandera del contexto, no del comando.
        ctx.allow_interspersed_args = self._first_positional(ctx, args) not in self.commands
        super().parse_args(ctx, args)
        task = ctx.params.get("task")
        if task in self.commands:
            ctx.params["task"] = None
            ctx.args = [*ctx._protected_args, *ctx.args]
            ctx._protected_args = [task]
        return ctx.args


app = typer.Typer(
    cls=_TaskOrCommandGroup,
    add_completion=False,
    invoke_without_command=True,
    help="Sistema multi-agente para desarrollo asistido por IA.",
)
console = Console()
# Línea final de métricas: stderr para no mezclarse con el resultado (stdout).
stderr_console = Console(stderr=True)

# Agentes delegables con --agent. Solo lectura a propósito: ninguno pasa por el
# ApprovalGate, así que no se cuelgan esperando confirmación en stdin cuando el
# proceso corre sin terminal (llamado desde otra herramienta).
# development y debug quedan fuera: escriben, y su gate necesita un humano.
READONLY_AGENTS = tuple(a.removesuffix("_agent") for a in router.READONLY_AGENTS)


def _require_llm_backend() -> None:
    """Sale con una línea clara si no hay backend LLM configurado (no un traceback)."""
    from minka.core.agents.base_agent import backend_unavailable_message

    missing = backend_unavailable_message()
    if missing:
        typer.echo(missing, err=True)
        raise typer.Exit(code=1)


def _voice(*, completo: bool, debug: bool, plain: bool) -> str | None:
    """VOICE de config (cercana|directa); None con --completo, --debug o --plain/MINKA_PLAIN."""
    if completo or debug or plain or os.getenv(PLAIN_ENV, "").strip().lower() in ("1", "true", "yes"):
        return None
    from minka.core.orchestrator import response_profile

    voice = str(getattr(config, "VOICE", "cercana") or "cercana").strip().lower()
    return voice if voice in response_profile.VOICES else response_profile.VOICE_CERCANA


def _version_callback(value: bool) -> None:
    if value:
        from minka._app import version_text

        console.print(version_text(), markup=False, highlight=False)
        raise typer.Exit(code=0)


def _transient_errors() -> tuple:
    """Errores de red, timeout, throttling y credenciales del SDK (los que base_agent convierte en
    resultado parcial); aquí solo para el planner y otros puntos fuera del bucle del agente."""
    from minka.core.agents.base_agent import transient_error_types

    return transient_error_types()


def _hide_investigation(*, completo: bool, debug: bool, plain: bool, json_out: bool) -> bool:
    if completo or debug or plain or json_out:
        return False
    if os.getenv(PLAIN_ENV, "").strip().lower() in ("1", "true", "yes"):
        return False
    return _is_tty()


INVESTIGATION_PAGE_LINES = 60


def _print_investigation(orchestrator, arg: str) -> None:
    """/detalle [N]: imprime la investigación oculta por bloques de ~60 líneas."""
    turn = None
    if arg:
        if not arg.isdigit():
            console.print("[yellow]Uso: /detalle o /detalle N (número de pedido de la sesión).[/yellow]")
            return
        turn = int(arg)
    inv = orchestrator.investigation(turn)
    detail = list(getattr(orchestrator, "last_detail_lines", None) or []) if turn is None else []
    if inv is None and not detail:
        console.print("[dim]No hay investigación oculta para ese pedido.[/dim]")
        return
    if inv is not None:
        console.print(render.dim_line(f"Investigación del pedido {inv['turn']} · {', '.join(inv['agents'])}"))
        lines = inv["text"].split("\n")
        for start in range(0, len(lines), INVESTIGATION_PAGE_LINES):
            console.print("\n".join(lines[start : start + INVESTIGATION_PAGE_LINES]), markup=False, highlight=False)
            if start + INVESTIGATION_PAGE_LINES < len(lines):
                answer = console.input(
                    f"[dim]— {start + INVESTIGATION_PAGE_LINES}/{len(lines)} líneas · Enter sigue, q sale —[/dim] "
                )
                if answer.strip().lower() == "q":
                    break
    if detail:  # modo render: lo que fuera de render va a stderr (tokens, cache, ramas, ausencias, declarado sin leer)
        console.print(render.dim_line("Corrida"))
        for line in detail:
            console.print(render.dim_line(line))


def _make_reader():
    """Lector del REPL: prompt_toolkit solo con TTY; sin TTY, el console.input de siempre."""
    from minka.core.repl_input import ReplReader

    return ReplReader(
        console,
        tty=_is_tty(),
        collapse_lines=config.PASTE_COLLAPSE_LINES,
        collapse_chars=config.PASTE_COLLAPSE_CHARS,
        warn_tokens=config.PASTE_WARN_TOKENS,
    )


def _make_orchestrator():
    """Import perezoso del orquestador (evita cargar anthropic en --help)."""
    from minka.core.orchestrator.orchestrator import Orchestrator

    return Orchestrator(config=config)


def _write_json_out(
    path: Path,
    task: str,
    agent: str | None,
    result: str,
    ok: bool,
    usage: dict | None,
    record: dict | None = None,
) -> bool:
    """Escribe el resultado como JSON para consumo programático.

    Va a un archivo y no a stdout porque stdout lleva la UI de Rich (paneles,
    plan de ejecución) y no es parseable. Devuelve False si no pudo escribir:
    el resultado ya se imprimió, así que un fallo aquí no debe romper el run.
    Las claves de métricas (run_id, duration_s, cost_usd, baseline_usd,
    pricing_version) son adicionales: quien solo lee ok/result/usage no cambia.
    """
    try:
        metrics.mkdir_private(path.parent)
        record = record or {}
        payload = {
            "ok": ok,
            "agent": agent,
            # Modo privado: el pedido no se escribe (la respuesta sí: es la salida pedida).
            "task": None if getattr(config, "PRIVATE_MODE", False) else task,
            "result": result,
            "usage": usage or {},
            "run_id": record.get("run_id"),
            "router": record.get("router"),
            "reason": record.get("reason"),
            "confidence": record.get("confidence"),
            "duration_s": record.get("duration_s"),
            "cost_usd": record.get("cost_usd"),
            "baseline_usd": record.get("baseline_usd"),
            "pricing_version": record.get("pricing_version"),
        }
        metrics.write_private(path, json.dumps(payload, ensure_ascii=False))
        return True
    except OSError as exc:
        console.print(f"[yellow]No se pudo escribir --json-out ({exc}).[/yellow]")
        return False


def _count_go_files(repo_path: str) -> int | None:
    """Archivos .go del repo (excluye vendor/), o None si la ruta no existe."""
    root = Path(repo_path)
    if not root.is_dir():
        return None
    return sum(1 for f in root.rglob("*.go") if "vendor" not in f.parts)


def _resolve_budget_gate(orchestrator, gate, tty: bool) -> bool:
    """El orquestador frenó la corrida (tope, ráfaga o estimado). Con TTY pregunta: "sí" sube el
    tope un escalón / reinicia la ráfaga / acepta el estimado y devuelve True (relanzar); "no"
    descarta el pedido (False). Sin TTY o bridge: una línea y exit 3, sin preguntar."""
    stderr_console.print(gate.line(), markup=False, highlight=False, soft_wrap=True)
    if not tty or os.getenv(SOURCE_ENV) == "bridge":
        stderr_console.print(
            f"Sin terminal interactiva: corrida no lanzada (exit {budget.EXIT_CODE}). "
            "Ajusta SESSION_MAX_USD / BURST_N / ESTIMATE_CONFIRM_USD o usa el REPL.",
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
        raise typer.Exit(code=budget.EXIT_CODE)
    if Confirm.ask(gate.question(), default=False):
        state = getattr(gate, "state", None) or orchestrator.budget  # 0.4.0: el modo libre trae su propio estado
        console.print(f"[dim]{state.allow(gate)}[/dim]")
        return True
    console.print("[dim]Pedido descartado.[/dim]")
    return False


def _record_response_feedback(orchestrator, verdict: str, note: str) -> None:
    """`/bien` y `/mal` sobre la última respuesta: solo contadores, ids y la nota redactada."""
    from minka.core.evaluator import routing_feedback as rf

    record = getattr(orchestrator, "last_run_record", None) or {}
    try:
        path, entry = rf.write_response_feedback(config, record, verdict, note)
    except (OSError, ValueError) as exc:
        console.print(f"[yellow]No se pudo registrar: {exc}[/yellow]")
        return
    counts = getattr(orchestrator, "feedback_counts", None)
    if isinstance(counts, dict):
        counts[verdict] = counts.get(verdict, 0) + 1
    console.print(
        f"Guardado en {path.name} (0600): {verdict} · run {str(entry['run_id'])[:12]} · ruta {entry['router']} · "
        f"plan {len(entry['plan'])} paso(s) · nota {entry['note_len']} caracteres (redactada). "
        "Sin pedido, respuesta ni historial.",
        style="dim", markup=False, highlight=False,
    )


def _mark_good_response(orchestrator, rest: str) -> None:
    """Comando /bien [nota]."""
    from minka.core.evaluator import routing_feedback as rf

    record = getattr(orchestrator, "last_run_record", None) or {}
    if not record.get("run_id"):
        console.print("[yellow]No hay una corrida previa en esta sesión que marcar.[/yellow]")
        console.print(rf.USAGE_BIEN, style="dim", markup=False, highlight=False)
        return
    _record_response_feedback(orchestrator, "bien", rest)


def _mark_bad_routing(orchestrator, rest: str) -> None:
    """Comando /mal [agente] [nota] — marca la última respuesta como mala (response_feedback) y, además,
    la decisión del router como equivocada (routing_feedback, para armar casos golden)."""
    from minka.core.evaluator import routing_feedback as rf

    record = getattr(orchestrator, "last_run_record", None) or {}
    turns = getattr(getattr(orchestrator, "memory", None), "turns", None) or []
    if not record.get("run_id") or not turns:
        console.print("[yellow]No hay una corrida previa en esta sesión que marcar.[/yellow]")
        console.print(rf.USAGE, style="dim", markup=False, highlight=False)  # los [corchetes] son literales
        return
    expected, note = rf.parse_command(rest)
    _record_response_feedback(orchestrator, "mal", note)
    try:
        path = rf.write_feedback(config, record, turns[-1].request, expected, note)
    except (OSError, ValueError) as exc:
        console.print(f"[yellow]No se pudo registrar: {exc}[/yellow]")
        return
    console.print(
        f"[dim]Registrado: {record.get('router')} → esperado "
        f"{(expected or 'sin indicar').removesuffix('_agent')} en {path.name} (0600; contiene texto de "
        f"tus pedidos: no versionar). `minka evals routing --from-feedback` genera el borrador.[/dim]"
    )


def _status_fields(turns: int, session_usd: float = 0.0, branches: str = "", feedback: dict | None = None) -> dict:
    """Datos de /status (los de siempre, sin llamadas nuevas): los usa el panel de texto y el nivel 2."""
    if getattr(config, "USE_BEDROCK", False):
        token = config.get_aws_session().sso_token_status()
        if token["valid"]:
            aws_line = f"✓ válida ({token['minutes_remaining']} min restantes)"
        else:
            aws_line = f"✗ expirada — aws sso login --profile {config.AWS_PROFILE}"
        from minka.core.agents.base_agent import resolve_model_id

        backend_line = f"Bedrock — {resolve_model_id(config.ANTHROPIC_MODEL)}"
    else:
        aws_line = "n/a (API directa)"
        backend_line = f"API directa — {config.ANTHROPIC_MODEL}"

    repo_parts = []
    for alias, path in config.REPOS.items():
        count = _count_go_files(path)
        repo_parts.append(
            f"✓ {alias} ({count})" if count is not None else f"✗ {alias} (no encontrado)"
        )
    return {
        "aws": aws_line,
        "backend": backend_line,
        "repos": repo_parts,
        "ramas": branches or "",
        "feedback": f"{(feedback or {}).get('bien', 0)} /bien · {(feedback or {}).get('mal', 0)} /mal en la sesión",
        "memoria": f"{turns} turnos en sesión",
        "topes": _caps_text(),
        "gasto": f"${session_usd:.2f} en la sesión (tope ${budget.session_max_usd():.2f}, "
        f"ráfaga {budget.burst_n()} corridas a <{budget.burst_gap_seconds():g} s)",
        "rag": "activado" if config.RAG_ENABLED else "desactivado (Nivel 4)",
        "nivel": f"{config.AUTONOMY_LEVEL} — " + ("ApprovalGate activo" if config.AUTONOMY_LEVEL < 5 else "auto-aprobación"),
    }


def _caps_text() -> str:
    """Topes de la sesión para /status en paneles (0.7.0; antes en el encabezado de arranque)."""
    daily = float(getattr(config, "DAILY_MAX_USD", 0) or 0)
    return (
        f"sesión ${budget.session_max_usd():.2f} · ráfaga {budget.burst_n()} corridas a <{budget.burst_gap_seconds():g} s"
        f" · modo libre ${minga.session_max_usd():.2f}" + (f" · aviso diario ${daily:.2f} (solo avisa)" if daily > 0 else "")
    )


def _print_status(turns: int, session_usd: float = 0.0, branches: str = "", feedback: dict | None = None) -> None:
    """Comando /status — estado del sistema (panel de texto de siempre)."""
    f = _status_fields(turns, session_usd, branches, feedback)
    lines = [
        f" Sesión AWS : {f['aws']}",
        f" Backend    : {f['backend']}",
        f" Repos Go   : {' | '.join(f['repos'])}",
        f" Ramas      : {f['ramas'] or '—'}",
        f" Feedback   : {f['feedback']}",
        f" Memoria    : {f['memoria']}",
        f" Gasto      : {f['gasto']}",
        f" RAG        : {f['rag']}",
        f" Nivel      : {f['nivel']}",
    ]
    console.print(Panel("\n".join(lines), title="Estado del sistema", border_style="cyan"))


def _print_status_nivel2(turns: int, session_usd: float = 0.0, branches: str = "", feedback: dict | None = None) -> None:
    """/status en paneles por sección (solo nivel 2): mismos datos, color por estado, más los tokens de la sesión
    (0.8.3; el /status de texto no los lleva)."""
    from minka.core import shell

    fields = _status_fields(turns, session_usd, branches, feedback)
    fields["tokens"] = f"{metrics.fmt_tokens(shell.session_tokens(_LIVE_SESSION.get('runs') or []))} esta sesión"
    for panel in shell.status_panels(fields):
        console.print(panel)


def _remember_run(orchestrator, request: str) -> None:
    """Suma la corrida recién cerrada a las tareas de la sesión que lista /tokens (0.8.3): solo las que tuvieron
    agente, una vez cada una. Guarda el registro tal cual (los tokens del SDK con los que se calcula el costo) y el
    pedido redactado para pantalla. Best-effort: nunca rompe el turno."""
    try:
        record = getattr(orchestrator, "last_run_record", None)
        if not record or not record.get("plan"):
            return
        runs = _LIVE_SESSION.setdefault("runs", [])
        if runs and runs[-1]["record"] is record:
            return
        from minka.core import security

        libre = getattr(orchestrator, "last_mode", None) == minga.MODE_FREE
        runs.append({"task": security.redact_for_screen(request or "")[0],
                     "agents": minga.MODE_FREE if libre else metrics.agents_label(record), "record": record})
    except Exception as exc:  # noqa: BLE001
        render.note_render_error("remember_run", exc)


def _print_tokens() -> None:
    """/tokens (0.8.3, solo modo render): tokens por tarea de la sesión y total. Lee lo ya registrado; sin modelo."""
    from minka.core import shell

    try:
        console.print(shell.tokens_view(_LIVE_SESSION.get("runs") or [], width=console.width))
    except Exception as exc:  # noqa: BLE001
        render.note_render_error("tokens", exc)
        console.print(shell.TOKENS_EMPTY, markup=False, highlight=False)


AYUDA_FALLBACK = "/ayuda no disponible ahora; prueba /status."


def _run_local_command(line: str) -> None:
    """/buscar, /grep y /leer (core/sin_modelo.py): herramientas locales sin modelo. Texto plano ya redactado y
    recortado, más la etiqueta de coste cero; si el dibujo falla, print simple."""
    result = sin_modelo.run(line, config)
    portapapeles.remember(result.text)
    try:
        console.print(result.text, markup=False, highlight=False, soft_wrap=True)
        console.print(sin_modelo.LABEL, markup=False, highlight=False, style="dim")
    except Exception as exc:  # noqa: BLE001 — caída segura
        render.note_render_error("local", exc)
        print(result.text)
        print(sin_modelo.LABEL)


def _importar(reader, title: str) -> None:
    """/importar <título> (0.5.0): pega el resultado de una sesión externa terminando con una línea ".", revisa la
    vista previa redactada y apruébala para guardarla en knowledge/extracted/importado/ del proyecto activo.
    Sin modelo ($0.00). El cuerpo se redacta antes de todo; rechazar (el default) no escribe nada."""
    from minka.core.knowledge import importar
    from minka.core.memory import memoria

    project = getattr(config, "ACTIVE_PROJECT", None)
    reason = importar.unavailable(config, project)
    if reason:
        console.print(reason, markup=False)
        return
    if not title:
        console.print("Uso: /importar <título>, luego pega el texto y termina con una línea que tenga solo \".\".",
                      markup=False)
        return
    console.print(f"Pega el texto y termina con una línea que tenga solo \"{importar.END_MARK}\".", markup=False)
    lines: list[str] = []
    while True:
        try:
            chunk = reader.read()  # el pegado largo llega expandido (repl_input.py)
        except (EOFError, KeyboardInterrupt):
            console.print("importar: cancelado; no se guardó nada.", markup=False)
            return
        body, done = importar.collect(chunk.splitlines() or [""])
        lines.extend(body)
        if done:
            break
    entry = importar.build(title, "\n".join(lines), user=memoria.reviewer())
    console.print(importar.preview(entry), markup=False, highlight=False, soft_wrap=True)
    if entry.blocked:
        console.print(f"importar: quedan secretos tras redactar ({', '.join(entry.blocked)}); no se guarda.",
                      markup=False)
        return
    answer = typer.prompt("  a(probar) / r(echazar)", default="r").strip().lower()[:1]
    if answer != "a":
        console.print("importar: descartado; no se guardó nada.", markup=False)
        return
    path = importar.save(config, project, entry)
    console.print(
        f"importar: guardado en {path} ({entry.redacted} redacción(es)) · {importar.index(config, project, path)}",
        markup=False, soft_wrap=True,
    )


IMAGE_WARNING = ("Las imágenes NO se pueden redactar: si muestra llaves, PAN o datos de clientes, "
                 "llegará tal cual al modelo.")


def _adjuntar(orchestrator, reader, arg: str) -> None:
    """/adjuntar [<ruta>] (0.6.0): adjunta un archivo, o texto pegado hasta una línea ".", al próximo mensaje del modo
    libre. Exclusión y tope antes de leer; texto redactado; imagen solo con "s" explícito. No llama al modelo."""
    from minka.core import adjunto
    from minka.core.knowledge import importar

    if getattr(orchestrator, "mode", None) != minga.MODE_FREE:
        console.print("adjuntar: solo aplica en modo libre (/modo libre); no se adjuntó nada.", markup=False)
        return
    if not arg:
        console.print(f"Pega el texto y termina con una línea que tenga solo \"{importar.END_MARK}\".", markup=False)
        lines: list[str] = []
        while True:
            try:
                chunk = reader.read()
            except (EOFError, KeyboardInterrupt):
                console.print("adjuntar: cancelado; no se adjuntó nada.", markup=False)
                return
            body, done = importar.collect(chunk.splitlines() or [""])
            lines.extend(body)
            if done:
                break
        att = adjunto.text(adjunto.PASTE_NAME, "\n".join(lines))
    else:
        path = adjunto.resolve(arg)
        reason = adjunto.rejection(path, config)
        if reason:
            console.print(reason, markup=False, soft_wrap=True)
            return
        if adjunto.is_image(path):
            console.print(f"⚠ {IMAGE_WARNING}", markup=False, soft_wrap=True)
            if typer.prompt(f"  ¿Enviar {path.name} sin redactar? s/n", default="n").strip().lower() != "s":
                console.print("adjuntar: imagen no adjuntada.", markup=False)
                return
            att = adjunto.image(path)
        else:
            try:
                att = adjunto.text_file(path)
            except UnicodeDecodeError:
                console.print(f"adjuntar: {path.name} no es texto UTF-8 ni imagen png/jpg; no se adjuntó.",
                              markup=False)
                return
    replaced = getattr(orchestrator, "free_attachment", None)
    orchestrator.free_attachment = att
    note = f"; reemplaza a {replaced.name}" if replaced else ""
    redacted = f", {att.redacted} redacción(es)" if att.kind == "texto" else ", sin redactar"
    console.print(
        f"adjunto listo: {att.name} ({att.kind}, {att.size / 1024:.1f} KB{redacted}){note}. "
        "Viaja una sola vez con tu próximo mensaje.",
        markup=False, soft_wrap=True,
    )


def _print_ayuda(orchestrator, render_mode: bool = False) -> None:
    """/ayuda: guía contextual a coste cero (core/ayuda.py). Sin modelo, sin router; si el dibujo falla, una línea
    fija y el error en render.RENDER_ERRORS."""
    from rich.text import Text

    from minka.core import ayuda

    try:
        project = getattr(config, "ACTIVE_PROJECT", None)
        branches = orchestrator.refresh_branches() if hasattr(orchestrator, "refresh_branches") else None
        live = orchestrator.live_context() if hasattr(orchestrator, "live_context") else None
        lines = ayuda.build(config, project, branches, live, render_mode=render_mode)
        console.print(Text(ayuda.TITLE, style="bold"))
        for line in lines:
            console.print(Text(line, style="dim" if line.startswith(("También:", "Última sesión")) else ""))
    except Exception as exc:  # noqa: BLE001 — la ayuda es adicional
        render.note_render_error("ayuda", exc)
        console.print(AYUDA_FALLBACK, markup=False, highlight=False)


_APPROVED_NOTE_RE = re.compile(r"_\(aprobada \d{2}:\d{2}\)_\s*$")


def _banner_memory(project: str | None) -> str:
    """Campo "memoria" del banner: notas aprobadas en el session_log del proyecto y propuestas por revisar."""
    from datetime import date, timedelta

    from minka.core.memory import memoria

    if not memoria.enabled(config):
        return "desactivada"
    if not project:
        return "activada"
    # Sin `list_pending`: esa aplica la retención y borra archivos; el banner solo cuenta.
    cutoff = (date.today() - timedelta(days=memoria.keep_days(config))).isoformat()
    folder = memoria.pending_dir(config, project)
    pending = 0
    for path in folder.glob("*.json") if folder.is_dir() else ():
        try:
            pending += json.loads(path.read_text(encoding="utf-8")).get("fecha", "") >= cutoff
        except Exception:  # noqa: BLE001 — una propuesta ilegible no cuenta
            pass
    log = memoria.session_log_path(config, project)
    notes = sum(1 for ln in log.read_text(encoding="utf-8").splitlines() if _APPROVED_NOTE_RE.search(ln)) if log.is_file() else 0
    return f"{notes} nota{'s' if notes != 1 else ''} · {pending} por revisar"


def _banner_fields(project: str | None) -> dict:
    """Datos del banner de arranque (0.8.1), todos locales. Cada uno por separado: el que falle queda sin dato."""
    import getpass

    from minka.core import persona
    from minka.core.memory import checkpoint

    def safe(fn):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 — el banner nunca rompe el arranque
            render.note_render_error("banner", exc)
            return None

    return {
        "user": safe(lambda: os.environ.get("MINKA_USER") or getpass.getuser()),
        "persona": safe(lambda: persona.resolve(getattr(config, "PERSONA", None), getattr(config, "PERSONA_DEFAULTS", None))[0]),
        "mode": minga.MODE_GUIDED,  # el REPL siempre arranca en guiado
        "last_session": safe(lambda: (checkpoint.load(config, project) or {}).get("ts")),
        "spent_today": safe(lambda: float(metrics.aggregate(metrics.read_run_records(cfg=config))["cost_usd"] or 0.0)),
        "memory": safe(lambda: _banner_memory(project)),
    }


def _print_header_nivel2() -> None:
    """Banner de arranque del REPL (nivel 2): logo y panel, o línea compacta si no cabe. Sin red ni modelo."""
    from minka._app import version_text
    from minka.core import doctor, shell

    version = version_text().split(" · ")[0].removeprefix(f"{APP_NAME} ").strip() or "código fuente"
    minutes = doctor.sso_token_minutes() if getattr(config, "USE_BEDROCK", False) else None
    project = getattr(config, "ACTIVE_PROJECT", None)
    console.print(shell.header(
        config, version=version, sso_minutes=minutes, project=project,
        origin=getattr(config, "PROJECT_ORIGIN", None), **_banner_fields(project),
    ))


def _print_banner() -> None:
    console.print(
        Panel(
            "[bold blue]dev-agent[/bold blue]\n"
            "[dim]Sistema multi-agente para desarrollo asistido por IA[/dim]",
            border_style="blue",
        )
    )


def _is_tty() -> bool:
    """Hay un humano al otro lado (stdin y stdout son terminal)."""
    import sys

    return bool(sys.stdin.isatty() and sys.stdout.isatty())


def _activate_project(
    explicit: str | None, *, debug: bool = False, quiet: bool = False, required: bool = True
) -> str | None:
    """Fija el proyecto activo (--project > cwd > DEFAULT_PROJECT) y anuncia su origen.

    Empate: pregunta en TTY, falla con la lista sin TTY (exit 2). Sin proyecto y `required`:
    exit 2 con la pista de --project / --new-project. Devuelve el nombre o None."""
    from minka.config_loader import set_project
    from minka.core import project_resolver

    decision = project_resolver.decide(explicit)
    if debug:
        for note in decision.notices:
            stderr_console.print(f"[dim]aviso: {note}[/dim]")
    if decision.ambiguous:
        if _is_tty():
            console.print("[bold]Este repo pertenece a varios proyectos:[/bold]")
            for i, name in enumerate(decision.candidates, 1):
                console.print(f"  {i}. {name}")
            answer = console.input("¿Cuál uso? (número o nombre): ").strip()
            picked = None
            if answer.isdigit() and 1 <= int(answer) <= len(decision.candidates):
                picked = decision.candidates[int(answer) - 1]
            elif answer in decision.candidates:
                picked = answer
            if not picked:
                console.print("[red]Sin elección: usa --project <nombre>.[/red]")
                raise typer.Exit(code=2)
            decision = project_resolver.Decision(name=picked, origin="elección")
        else:
            console.print(
                "[red]Varios proyectos contienen este directorio: "
                f"{', '.join(decision.candidates)}. Indica --project <nombre> "
                "o fija DEFAULT_PROJECT en config_local.py.[/red]"
            )
            raise typer.Exit(code=2)
    if decision.error:
        if required:
            console.print(f"[red]{decision.error}[/red]")
            if decision.guide and _is_tty():  # sin TTY la salida es la de siempre, byte a byte
                for line in decision.guide:
                    console.print(line, markup=False, highlight=False)
            raise typer.Exit(code=2)
        return None
    if decision.name and decision.name != getattr(config, "ACTIVE_PROJECT", None):
        try:
            set_project(decision.name)
        except FileNotFoundError as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(code=2)
    config.PROJECT_ORIGIN = decision.origin
    if not quiet and not os.getenv(QUIET_ENV):
        console.print(f"[dim]{decision.label()}[/dim]")
    return decision.name


def _require_rag_enabled() -> None:
    """`--index-repos` / `--index-knowledge` sin RAG: mensaje claro y exit 1, nunca 'ok'."""
    if getattr(config, "RAG_ENABLED", False):
        return
    project = getattr(config, "ACTIVE_PROJECT", None)
    where = f"projects/{project}/config.py" if project else "config_local.py"
    console.print(
        f"[red]RAG desactivado: no se indexó nada.[/red] Pon [bold]RAG_ENABLED = True[/bold] en "
        f"{where} (o en config_local.py) e instala el extra [rag] "
        "(`uv tool install 'minka-workspace[rag] @ git+<url>'`); luego repite el comando."
    )
    raise typer.Exit(code=1)


def _parse_repo_flags(flags: list[str]) -> dict[str, str]:
    repos: dict[str, str] = {}
    for item in flags:
        alias, sep, path = item.partition("=")
        if not sep or not alias.strip() or not path.strip():
            console.print(f"[red]--repo espera alias=ruta, recibí: {item!r}[/red]")
            raise typer.Exit(code=2)
        repos[alias.strip()] = path.strip()
    return repos


def _opts(text: str) -> str:
    """Opciones de un prompt entre corchetes, escapadas: sin escape Rich toma `[s/N]` o
    `[go/python/node]` por una etiqueta de estilo y no las muestra."""
    return escape(f"[{text}]")


_YES_ANSWERS = ("s", "si", "sí", "y", "yes")
_NO_ANSWERS = ("n", "no")


def _ask_yes_no(prompt: str, default: bool) -> bool:
    """Sí/no con default por Enter; ante otra cosa repregunta en vez de asumir."""
    while True:
        answer = console.input(prompt).strip().lower()
        if not answer:
            return default
        if answer in _YES_ANSWERS:
            return True
        if answer in _NO_ANSWERS:
            return False
        console.print("  [yellow]No entendí la respuesta: escribe s o n.[/yellow]")


def _ask_project_name(name: str, projects_dir: Path) -> str:
    """Nombre válido antes de seguir. Un nombre tecleado que ya existe se repregunta; el que
    llegó como argumento y ya existe lo corta quien llama, como siempre."""
    from minka.core.project_scaffold import validate_project_name

    typed = False
    while True:
        if not name:
            name = console.input("[bold]Nombre del proyecto[/bold] (kebab-case, ej: mi-proyecto): ").strip()
            typed = True
        error = validate_project_name(name)
        if error is None and typed and (projects_dir / name).exists():
            error = f"El proyecto '{name}' ya existe."
        if error is None:
            return name
        console.print(f"[yellow]{escape(error)}[/yellow]")
        name = ""


def _alias_error(alias: str, repos: dict[str, str]) -> str | None:
    if not alias:
        return "falta el alias antes del '='."
    if "/" in alias or "\\" in alias or alias.startswith(("~", ".")):
        return "eso parece una ruta: escribe primero el alias (ej: api) y después la ruta, o alias=ruta."
    if any(ch.isspace() for ch in alias):
        return "el alias no lleva espacios (ej: api)."
    if alias in repos:
        return f"el alias '{alias}' ya está en la lista."
    return None


def _ask_repos_interactive() -> dict[str, str]:
    console.print(
        "\n[bold]Repos del proyecto[/bold] (alias y ruta absoluta, o alias=ruta en una línea; "
        "Enter en el alias para terminar)"
    )
    repos: dict[str, str] = {}
    while True:
        entry = console.input("  otro alias (Enter para terminar): " if repos else "  alias: ").strip()
        if not entry:
            if repos:
                return repos
            console.print("  [yellow]Hace falta al menos un repo.[/yellow]")
            continue
        alias, _, path = entry.partition("=")
        alias, path = alias.strip(), path.strip()
        error = _alias_error(alias, repos)
        if error:
            console.print(f"  [yellow]{escape(error)}[/yellow]")
            continue
        while True:
            if not path:
                path = console.input(f"  ruta de {escape(alias)}: ").strip()
                if not path:
                    break
            if Path(path).expanduser().is_dir():
                repos[alias] = path
                console.print(f"  [green]✓[/green] {escape(alias)} → {escape(path)}")
                break
            console.print("  [yellow]esa ruta no existe; vuelve a escribirla (Enter para cancelar el alias).[/yellow]")
            path = ""


def _ask_stack(survey) -> str:
    """STACK interactivo: Enter solo vale cuando todos los repos con marcador coinciden."""
    from minka.core.project_scaffold import STACKS

    single = survey.single
    options = ", ".join(STACKS)
    hint = f" (detectado: {single}) (Enter = {single})" if single else ""
    if not single and survey.stacks:
        found = ", ".join(f"{alias}={s}" for alias, s in survey.detected.items() if s)
        console.print(f"\n[yellow]Los repos tienen stacks distintos ({escape(found)}): elige uno.[/yellow]")
    elif not single:
        console.print(
            "\n[yellow]Ningún repo tiene un marcador de stack reconocido (go.mod, pyproject.toml, setup.py, "
            "requirements.txt, package.json): elige uno.[/yellow]"
        )
    while True:
        answer = console.input(f"\n[bold]STACK[/bold] {_opts('go/python/node')}{hint}: ").strip().lower()
        if not answer and single:
            return single
        if answer in STACKS:
            return answer
        console.print(
            f"  [yellow]Hace falta elegir uno: {options}.[/yellow]"
            if not answer
            else f"  [yellow]'{escape(answer)}' no es una opción: {options}.[/yellow]"
        )


def _warn_unsupported_markers(survey) -> None:
    for alias, marks in survey.unsupported.items():
        console.print(
            f"[yellow]aviso:[/yellow] {escape(alias)} tiene {', '.join(marks)}: {APP_NAME} no tiene perfil para ese "
            "stack (solo go, python y node); el STACK decide qué archivos se leen e indexan."
        )


def _new_project_flow(
    name: str,
    stack: str | None,
    repo_flags: list[str],
    compliance_flags: list[str],
    yes: bool,
    rag: bool | None = None,
) -> None:
    """`minka --new-project`: nombre, repos, STACK (detectado en todos los repos), COMPLIANCE, RAG,
    resumen con confirmación si hubo preguntas, creación, doctor del proyecto y siguientes pasos.
    Nunca sobrescribe un proyecto. Con --yes o todo por flags no pregunta ni confirma."""
    from minka.core import doctor
    from minka.core.project_scaffold import (
        STACKS,
        InvalidProjectNameError,
        ProjectExistsError,
        create_project,
        survey_stacks,
        validate_project_name,
    )

    projects_dir = Path(getattr(config, "PROJECTS_DIR", Path(config.DATA_DIR) / "projects"))
    asked = False  # hubo al menos una pregunta: antes de crear se muestra el resumen y se confirma
    if yes:
        if not name:
            console.print("[red]--new-project necesita el nombre del proyecto con --yes.[/red]")
            raise typer.Exit(code=2)
    elif not name or validate_project_name(name):
        name = _ask_project_name(name, projects_dir)
        asked = True

    if (projects_dir / name).exists():
        console.print(f"[red]El proyecto '{name}' ya existe en {projects_dir / name}. No se toca nada.[/red]")
        raise typer.Exit(code=1)

    repos = _parse_repo_flags(repo_flags)
    for alias, path in repos.items():
        if not Path(path).expanduser().is_dir():
            console.print(f"[red]La ruta del repo '{alias}' no existe. Nada creado.[/red]")
            raise typer.Exit(code=2)
    if not repos and not yes:
        repos = _ask_repos_interactive()
        asked = True

    survey = survey_stacks(repos)
    _warn_unsupported_markers(survey)
    if stack is None:
        if yes:
            # Mismo criterio de siempre: el marcador del primer repo; si no tiene, el de otro repo; si no, go.
            first = next(iter(survey.detected.values()), None)
            stack = first or (survey.stacks[0] if survey.stacks else None)
            if stack and not first:
                source = next(alias for alias, s in survey.detected.items() if s)
                console.print(
                    f"[yellow]aviso:[/yellow] el primer repo no tiene marcador de stack: se usa STACK = {stack}, "
                    f"detectado en {escape(source)}."
                )
            if stack is None:
                stack = "go"
                console.print(
                    "[yellow]aviso:[/yellow] ningún repo tiene un marcador de stack reconocido: se usa "
                    "STACK = go por defecto. Si no es Go, repite con --stack python|node o corrige STACK en "
                    "el config.py del proyecto."
                )
        else:
            stack = _ask_stack(survey)
            asked = True
    if stack not in STACKS:
        console.print(f"[red]STACK inválido: '{stack}'. Opciones: {', '.join(STACKS)}.[/red]")
        raise typer.Exit(code=2)
    mismatches = survey.mismatches(stack)
    if mismatches:
        found = ", ".join(f"{alias}={s}" for alias, s in mismatches.items())
        console.print(f"[yellow]aviso:[/yellow] STACK = {stack}, pero los marcadores dicen otra cosa en: {escape(found)}.")

    compliance = [c.strip().lower() for c in compliance_flags if c.strip()]
    if not compliance and not yes:
        compliance = ["pci"] if _ask_yes_no(f"[bold]¿Aplica PCI-DSS?[/bold] {_opts('s/N')}: ", False) else []
        asked = True

    if rag is None:
        if yes:
            rag = True
        else:
            rag = _ask_yes_no(f"[bold]¿Activar búsqueda semántica (RAG)?[/bold] {_opts('S/n')}: ", True)
            asked = True

    core_module = None
    if stack == "go" and not yes:
        core_module = (
            console.input(
                "[dim]CORE_MODULE_NAME (módulo core compartido; Enter para dejar placeholder): [/dim]"
            ).strip()
            or None
        )
        asked = True

    if asked:
        console.print("\n[bold]Resumen[/bold]")
        rows = [("Nombre", name)]
        rows += [("Repos" if i == 0 else "", f"{alias} → {path}") for i, (alias, path) in enumerate(repos.items())]
        rows += [
            ("STACK", stack),
            ("PCI", "sí" if "pci" in compliance else "no"),
            ("RAG", "sí" if rag else "no"),
        ]
        if core_module:
            rows.append(("Core", core_module))
        for label, value in rows:
            console.print(f"  {label.ljust(6)} {': ' if label else '  '}{value}", markup=False, highlight=False)
        if not _ask_yes_no(f"[bold]¿Crear el proyecto?[/bold] {_opts('S/n')}: ", True):
            console.print("[yellow]Cancelado: no se creó nada.[/yellow]")
            raise typer.Exit(code=1)

    try:
        result = create_project(
            name, core_module=core_module, stack=stack, compliance=compliance, repos=repos, rag=rag
        )
    except (ProjectExistsError, InvalidProjectNameError, FileNotFoundError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1)

    console.print(
        Panel(
            f"[green]Proyecto '{result['name']}' creado.[/green]\n"
            f"Proyecto : {result['project_dir']}\n"
            f"Contexto : {result['active_context']}\n"
            f"STACK    : {stack} · COMPLIANCE: {compliance or '[]'} · RAG: {'sí' if rag else 'no'} "
            f"· repos: {len(result['repos'])}"
            + (" (rutas relativas; REPOS_ROOT fijado en config_local.py)" if result["repos_root"] else ""),
            title="Nuevo proyecto",
            border_style="green",
        )
    )

    # Doctor del proyecto recién creado: solo ✓/✗ y qué hacer.
    from minka.config_loader import set_project

    try:
        set_project(result["name"])
        checks = doctor.run_checks(config)
        console.print(doctor.format_report(checks), markup=False, highlight=False)
    except Exception as exc:  # noqa: BLE001 — el doctor es informativo, no bloquea la creación
        console.print(f"[yellow]No se pudo correr el doctor: {exc}[/yellow]")

    console.print("\n[bold]Siguiente paso:[/bold]")
    for i, step in enumerate(result["next_steps"], 1):
        console.print(f"  {i}. {step}", markup=False)
    console.print(f"\n[dim]La próxima sesión detectará '{result['name']}' automáticamente.[/dim]")


def _check_absences(orchestrator, result) -> None:
    """Después de mostrar la respuesta: ausencias ("no existe", "no hay", "[NO ENCONTRADO") contra REPOS con
    git grep (≤ 1 s, ≤ 3 nombres). Solo conteo en el registro de la corrida; nunca toca la respuesta."""
    check = getattr(orchestrator, "check_absences", None)
    if check is not None and isinstance(result, str):
        check(result)


def _run_summary_lines(orchestrator, record: dict) -> list[str]:
    """Las mismas líneas que `_print_run_summary` manda a stderr, como texto, para /detalle en modo render."""
    lines = [metrics.format_run_summary(record)]
    if record.get("citations_total"):
        lines.append(
            f"{record['citations_total']} citas verificadas, {record.get('citations_missing') or 0} no encontradas · símbolo: ok "
            f"{record.get('citations_ok') or 0}, lejano {record.get('citations_symbol_far') or 0}, ausente {record.get('citations_symbol_absent') or 0}"
        )
    if record.get("claims_contradictory"):
        lines.append(f"contradicciones entre pasos: {record['claims_contradictory']}")
    if record.get("claims_unread"):
        lines.append(f"declarado sin leer: {record['claims_unread']}")
    if record.get("security_input_redacted"):
        lines.append(f"redactado en entrada: {record['security_input_redacted']}")
    branches = getattr(orchestrator, "branches", None)
    if branches is not None and branches.off_base():
        lines.append(f"ramas: {branches.status_line()}")
    absences = getattr(orchestrator, "last_absences", None)
    if absences is not None and absences.said:
        lines.append(absences.summary)
    return lines


BLAME_USAGE = "uso: /blame archivo:a-b (o archivo:a); solo archivos de REPOS"
_BLAME_ARG_RE = re.compile(r"^(?P<path>\S+?):(?P<start>\d+)(?:-(?P<end>\d+))?$")


def blame_text(arg: str) -> str:
    """`/blame archivo:a-b` → `git blame -L a,b --date=short` del archivo resuelto en REPOS (git_tools.git_blame:
    excluidos, tope de 60 líneas / 8 KB y redacción). Solo REPL: no es tool del agente."""
    from minka.core.tools.analysis.citations import STATUS_OK, RepoIndex
    from minka.core.tools.git import git_tools

    m = _BLAME_ARG_RE.match(arg or "")
    if not m:
        return BLAME_USAGE
    repos = getattr(config, "REPOS", {}) or {}
    index = RepoIndex(repos)
    status, matches = index.resolve(m.group("path"))
    if status != STATUS_OK or not matches:
        return f"{m.group('path')}: {status} ({BLAME_USAGE})"
    alias, real = matches[0]
    root = index.roots[alias]
    start = int(m.group("start"))
    end = int(m.group("end")) if m.group("end") else start
    return git_tools.git_blame(str(root), real.relative_to(root).as_posix(), start, end)


FOOTER_PREFS = ("compacto", "completo")


def footer_compact() -> bool:
    """PIE en <DATA_DIR>/config_local.py (0.7.0, preferencia de presentación: no viaja al modelo). "compacto" por
    defecto; cualquier valor que no sea "completo" cuenta como compacto."""
    return str(getattr(config, "PIE", FOOTER_PREFS[0]) or "").strip().lower() != FOOTER_PREFS[1]


class _RouteLineCapture:
    """Modo render (0.7.0): la línea de enrutamiento y estimado que el orquestador manda a stderr ("→ …") se guarda
    para /detalle en vez de imprimirse; todo lo demás pasa tal cual al Console real."""

    PREFIX = "→ "

    def __init__(self, inner):
        self.inner = inner
        self.lines: list[str] = []

    def print(self, *objects, **kwargs):
        if len(objects) == 1 and isinstance(objects[0], str) and objects[0].startswith(self.PREFIX):
            self.lines.append(objects[0])
            return None
        return self.inner.print(*objects, **kwargs)

    def take(self) -> list[str]:
        lines, self.lines = self.lines, []
        return lines

    def __getattr__(self, name):
        return getattr(self.inner, name)


def _take_route_lines(orchestrator) -> list[str]:
    capture = getattr(orchestrator, "_stderr", None)
    return capture.take() if isinstance(capture, _RouteLineCapture) else []


def _print_footer(orchestrator, shown: bool, text: str = "") -> None:
    """Tabla "Antes de actuar" y pie visual de una línea (`render.footer`) en stdout, solo en modo render (TTY
    interactivo) y tras `_check_absences`. Si el dibujo nuevo falla, queda el pie de texto de 0.2.22
    (`render.footer_text`). La línea de stderr no cambia; el texto del modelo tampoco."""
    record = getattr(orchestrator, "last_run_record", None)
    if not shown or not record:
        return
    absences = getattr(orchestrator, "last_absences", None)
    items = getattr(orchestrator, "last_citation_items", None)
    try:  # 0.7.0: la frase citada y los valores sin respaldo van a /detalle, no al bloque
        orchestrator.last_review_lines = render.review_details(text, items, record) if record.get("plan") else []
    except Exception as exc:  # noqa: BLE001
        render.note_render_error("review_details", exc)
    if not record.get("plan") and not record.get("cost_usd"):
        return  # 0.8.3: sin agente y a costo cero (saludo, ambiguo, estado de sesión) no hay línea de costo
    if record.get("plan"):  # respuestas sin agente con costo: pie mínimo, sin tabla
        try:
            table = render.evidence_table(text, items, absences, width=console.width, record=record)
            if table is not None:
                console.print(table)
        except Exception as exc:  # noqa: BLE001 — la tabla es adicional
            render.note_render_error("evidence_table", exc)
    profile = getattr(orchestrator, "last_profile", None)
    try:
        console.print(
            render.footer(
                record,
                profile,
                absences,
                items=items,
                session_usd=getattr(orchestrator, "session_usd", None),
                ceiling=budget.session_max_usd(),
                width=console.width,
                compact=footer_compact(),
            )
        )
        console.print()  # una línea en blanco entre el pie y el siguiente prompt
    except Exception as exc:  # noqa: BLE001 — el pie visual es adicional: cae al pie de texto de 0.2.22
        render.note_render_error("footer", exc)
        try:
            console.print(render.footer_text(record, profile, absences))
        except Exception as exc2:  # noqa: BLE001 — sin pie antes que sin respuesta
            render.note_render_error("footer_text", exc2)


def _print_run_summary(orchestrator, quiet: bool, shown: bool = False) -> None:
    """Línea final de la corrida en stderr (tokens, cache, costo, tiempo, agentes) y sus líneas tenues. En modo
    render (`shown`) no van a stderr: se guardan en `orchestrator.last_detail_lines` y las muestra /detalle; fuera
    de render salen igual que siempre."""
    if quiet or os.getenv(QUIET_ENV):
        return
    record = getattr(orchestrator, "last_run_record", None)
    if shown and record:
        try:
            lines = [*_take_route_lines(orchestrator), *_run_summary_lines(orchestrator, record),
                     *(getattr(orchestrator, "last_review_lines", None) or [])]
            orchestrator.last_review_lines = []  # de un solo turno: el siguiente (p. ej. en libre) no las hereda
            if getattr(orchestrator, "last_mode", None) == minga.MODE_FREE:
                lines.append(_free_cost_text(orchestrator))
            orchestrator.last_detail_lines = lines
        except Exception as exc:  # noqa: BLE001
            render.note_render_error("detail_lines", exc)
        return
    if record:
        # soft_wrap: una sola línea, sin cortes por ancho de terminal (parseable).
        stderr_console.print(
            metrics.format_run_summary(record),
            markup=False,
            highlight=False,
            soft_wrap=True,
            style="dim",
        )
        # Citas de la respuesta verificadas contra REPOS (solo si hubo alguna).
        if record.get("citations_total"):
            stderr_console.print(
                f"{record['citations_total']} citas verificadas, "
                f"{record.get('citations_missing') or 0} no encontradas · símbolo: ok {record.get('citations_ok') or 0}, "
                f"lejano {record.get('citations_symbol_far') or 0}, ausente {record.get('citations_symbol_absent') or 0}",
                markup=False,
                highlight=False,
                style="dim",
            )
        # Contradicciones entre pasos del plan (contradiction_check.py): solo si hubo alguna, sin ⚠.
        if record.get("claims_contradictory"):
            stderr_console.print(
                f"contradicciones entre pasos: {record['claims_contradictory']}", markup=False, highlight=False, style="dim"
            )
        # Citas a archivos que el agente no vio en la corrida (coverage_check.py): solo si hubo, sin ⚠.
        if record.get("claims_unread"):
            stderr_console.print(
                f"declarado sin leer: {record['claims_unread']}", markup=False, highlight=False, style="dim"
            )
        # Secretos redactados en knowledge/contexto antes de viajar al modelo (solo conteo).
        if record.get("security_input_redacted"):
            stderr_console.print(
                f"redactado en entrada: {record['security_input_redacted']}", markup=False, highlight=False, style="dim"
            )
        # Ramas de REPOS fuera de su base (git local, sin red): sobre qué se buscó.
        branches = getattr(orchestrator, "branches", None)
        if branches is not None and branches.off_base():
            stderr_console.print(f"ramas: {branches.status_line()}", markup=False, highlight=False, style="dim")
        # Ausencias dichas en la respuesta y contrastadas con REPOS tras mostrarla (solo conteo).
        absences = getattr(orchestrator, "last_absences", None)
        if absences is not None and absences.said:
            stderr_console.print(absences.summary, markup=False, highlight=False, style="dim")


@app.callback()
def main(
    ctx: typer.Context,
    task: str = typer.Argument(
        None, help="Tarea a ejecutar (opcional). Sin ella, entra en modo interactivo."
    ),
    interactive: bool = typer.Option(
        True, "--interactive/--no-interactive", help="Modo conversacional."
    ),
    version: bool = typer.Option(
        False, "--version", is_eager=True, callback=_version_callback,
        help="Versión instalada, commit y revisión pedida; sale.",
    ),
    quiet: bool = typer.Option(
        False, "--quiet", help="Omite las líneas de decisión y de tokens/costo (van a stderr)."
    ),
    read_only: bool = typer.Option(
        False,
        "--read-only",
        help=f"Si el router infiere un agente que escribe, responde y sale con 2. Implícito con {SOURCE_ENV}=bridge.",
    ),
    level: int = typer.Option(None, help="Override del nivel de autonomía (3-6)."),
    project: str = typer.Option(
        None, "--project", help="Proyecto activo (default: DEFAULT_PROJECT de config_local)."
    ),
    debug: bool = typer.Option(
        False, "--debug", help="Muestra input y resultado de cada tool call."
    ),
    trace: bool = typer.Option(
        False, "--trace", help="Traza local de esta corrida (ver `minka trace`). Equivale a TRACE_ENABLED."
    ),
    completo: bool = typer.Option(
        False,
        "--completo",
        help="Fuerza la respuesta completa (sin el perfil breve de las consultas puntuales).",
    ),
    plain: bool = typer.Option(
        False,
        "--plain",
        help="Imprime la respuesta sin renderizar Markdown (equivale a MINKA_PLAIN=1).",
    ),
    index_repos: bool = typer.Option(
        False, "--index-repos", help="Nivel 4: indexar repos en ChromaDB (stub)."
    ),
    index_knowledge: bool = typer.Option(
        False,
        "--index-knowledge",
        help="Nivel 4: indexar .md de knowledge en ChromaDB (knowledge_docs).",
    ),
    permitir_descarga: bool = typer.Option(
        False,
        "--permitir-descarga",
        help="Con --index-*: permite bajar UNA vez el modelo local de embeddings si no está en caché.",
    ),
    sin_team: bool = typer.Option(
        False,
        "--sin-team",
        help="Con --index-knowledge: omite knowledge/team/ y lo retira del índice (copia previa de .chromadb).",
    ),
    init: bool = typer.Option(
        False,
        "--init",
        help="Copia config_local.py y .env al directorio de datos (nunca sobrescribe) y sale. "
        "Para el onboarding guiado usa `minka init`.",
    ),
    new_project: bool = typer.Option(
        False,
        "--new-project",
        help="Crea un proyecto nuevo (nombre como argumento o interactivo): pregunta STACK, "
        "COMPLIANCE y repos, corre el doctor y sale. Con --repo/--stack/--yes no pregunta.",
    ),
    stack: str = typer.Option(
        None, "--stack", help="--new-project: go | python | node (default: detectado del primer repo)."
    ),
    repo: list[str] = typer.Option(
        None, "--repo", help="--new-project: alias=ruta del repo (repetible). La ruta debe existir."
    ),
    compliance: list[str] = typer.Option(
        None, "--compliance", help="--new-project: cumplimiento opcional, p. ej. pci (repetible)."
    ),
    yes: bool = typer.Option(
        False, "--yes", "-y", help="--new-project: sin preguntas; usa flags y defaults."
    ),
    rag: bool = typer.Option(
        None,
        "--rag/--no-rag",
        help="--new-project: activa la búsqueda semántica (RAG_ENABLED) en el proyecto. Default: sí.",
    ),
    evaluate: bool = typer.Option(
        False,
        "--evaluate",
        help="Nivel 5: corre el golden set de evals del proyecto (requiere EVALUATOR_ENABLED + LLM).",
    ),
    optimize_prompt: bool = typer.Option(
        False,
        "--optimize-prompt",
        help="Nivel 6: propone un prompt mejorado para un agente (ADR, no auto-aplica). Ej: --optimize-prompt pr_review_agent",
    ),
    push_prompts: bool = typer.Option(
        False,
        "--push-prompts",
        help="Ola 3: sube los prompts del proyecto activo al registro versionado (Langfuse).",
    ),
    no_llm_planner: bool = typer.Option(
        False, "--no-llm-planner", help="Usa routing por keywords en vez de LLM."
    ),
    agent: str = typer.Option(
        None,
        "--agent",
        "-a",
        help=f"Fuerza un agente y salta el planner. Disponibles: {', '.join(READONLY_AGENTS)}.",
    ),
    json_out: Path = typer.Option(
        None,
        "--json-out",
        help="Escribe el resultado como JSON en esta ruta (stdout lleva la UI de Rich).",
    ),
):
    # Subcomando (`minka stats`): no es una corrida, nada de lo de abajo aplica.
    if ctx.invoked_subcommand:
        return

    # Presentación nivel 2 (core/shell.py): solo REPL con TTY y should_render. Fuera de ahí, el banner de
    # siempre, byte a byte.
    nivel2 = (
        task is None and interactive and _is_tty()
        and not (init or new_project or index_repos or index_knowledge or evaluate or optimize_prompt or push_prompts)
        and render.should_render(quiet=quiet, json_out=bool(json_out), plain=plain)
    )
    if not nivel2:
        _print_banner()

    # Proyecto activo: --project > cwd > DEFAULT_PROJECT (core/project_resolver.py). Los
    # comandos de mantenimiento (--init, --new-project) no lo necesitan.
    if not (init or new_project):
        _activate_project(
            project,
            debug=debug,
            quiet=quiet,
            # Estos flags toman el proyecto del argumento o validan por su cuenta.
            required=not (evaluate or optimize_prompt or push_prompts),
        )

    if nivel2:
        _print_header_nivel2()

    if level:
        config.AUTONOMY_LEVEL = level
        console.print(f"[dim]Nivel de autonomía: {level}[/dim]")

    if debug:
        config.DEBUG = True
        console.print("[dim]Modo debug: se muestra input/resultado de cada tool call.[/dim]")

    # Nivel 4 — indexado RAG (stub controlado por flag).
    if index_repos or index_knowledge:
        _require_rag_enabled()
        from minka.core.tools.rag import indexer as _indexer

        if index_repos:
            stats = _indexer.index_repos(config, allow_download=permitir_descarga)
            label = "Indexado de código"
        else:
            if sin_team:
                backup = _indexer.backup_index(config)
                if backup:
                    console.print(f"[dim]copia previa del índice: {backup.name}[/dim]")
            stats = _indexer.index_knowledge(config, allow_download=permitir_descarga, skip_team=sin_team or None)
            label = "Indexado de knowledge"
        console.print(stats)
        if stats.get("error"):
            console.print(f"[red]{label} no se completó: {stats['error']}[/red]")
            raise typer.Exit(code=1)
        if stats.get("errors"):
            console.print(
                f"[yellow]{label} terminó con {stats['errors']} repo(s)/fuente(s) con error "
                "(ver desglose).[/yellow]"
            )
            raise typer.Exit(code=1)
        console.print(f"[green]{label} completado.[/green]")
        raise typer.Exit(code=0)

    # Scaffolding — crea el esqueleto de un proyecto nuevo (Arnés Global).
    # Usa el argumento posicional `task` como nombre; si falta, lo pregunta.
    if init:
        from minka.core.project_scaffold import init_data_dir

        result = init_data_dir()
        console.print(f"Directorio de datos: {result['data_dir']}")
        for path in result["created"]:
            console.print(f"  [green]creado[/green]   {path}")
        for path in result["skipped"]:
            console.print(f"  [yellow]ya existe[/yellow] {path} (no se toca)")
        return

    if new_project:
        _new_project_flow(
            name=(task or "").strip(),
            stack=stack,
            repo_flags=repo or [],
            compliance_flags=compliance or [],
            yes=yes,
            rag=rag,
        )
        raise typer.Exit(code=0)

    # Nivel 5 — evals de regresión de calidad (golden set por proyecto).
    if evaluate:
        proj = (task or "").strip() or getattr(config, "ACTIVE_PROJECT", None)
        if not proj:
            console.print(
                f"[red]Especifica el proyecto: {config.APP_NAME} --evaluate <proyecto> "
                "(o usa --project).[/red]"
            )
            raise typer.Exit(code=1)
        _require_llm_backend()
        from minka.core.evaluator.regression_evals import run_evaluation

        report = run_evaluation(proj)
        console.print(report)
        raise typer.Exit(code=0)

    # Nivel 6 — optimización reflexiva de prompts (propone ADR, NO auto-aplica).
    if optimize_prompt:
        agent_name = (task or "").strip()
        if not agent_name:
            console.print(
                f"[red]Especifica el agente: {config.APP_NAME} --optimize-prompt <agente>[/red]"
            )
            raise typer.Exit(code=1)
        proj = getattr(config, "ACTIVE_PROJECT", None)
        if not proj:
            console.print("[red]No hay proyecto activo (usa --project).[/red]")
            raise typer.Exit(code=1)
        try:
            from minka.core.evaluator.prompt_optimizer import PromptOptimizer

            opt = PromptOptimizer(config)
        except NotImplementedError as exc:
            console.print(f"[yellow]{exc}[/yellow]")
            raise typer.Exit(code=0)
        _require_llm_backend()
        result = opt.propose(agent_name, proj)
        if "error" in result:
            console.print(f"[red]{result['error']}[/red]")
            raise typer.Exit(code=0)
        console.print(
            Panel(
                str(result["baseline"]), title=f"Baseline evals — {agent_name}", border_style="cyan"
            )
        )
        console.print(
            Panel(
                result["proposed_prompt"],
                title="Prompt propuesto (ADR — NO aplicado)",
                border_style="green",
            )
        )
        console.print(f"[dim]{result['note']}[/dim]")
        raise typer.Exit(code=0)

    # Ola 3 — sembrar el registro versionado de prompts (Langfuse).
    if push_prompts:
        if not getattr(config, "PROMPT_REGISTRY_ENABLED", False):
            console.print(
                "[yellow]PROMPT_REGISTRY_ENABLED=False. Actívalo y configura Langfuse "
                "(LANGFUSE_*) para versionar prompts.[/yellow]"
            )
            raise typer.Exit(code=0)
        from minka.core.prompt_registry import seed_registry

        console.print(seed_registry())
        raise typer.Exit(code=0)

    if agent and agent not in READONLY_AGENTS:
        console.print(
            f"[red]Agente '{agent}' no delegable. Disponibles: "
            f"{', '.join(READONLY_AGENTS)}.[/red]\n"
            "[dim]development y debug escriben y requieren el ApprovalGate "
            "interactivo — úsalos en el modo conversacional.[/dim]"
        )
        raise typer.Exit(code=2)
    if agent and not task:
        console.print('[red]--agent requiere una tarea: minka "tarea" --agent <nombre>[/red]')
        raise typer.Exit(code=2)

    _require_llm_backend()
    orchestrator = _make_orchestrator()
    orchestrator.source = "cli" if task else "repl"
    orchestrator.quiet = quiet
    orchestrator.read_only = read_only or os.getenv(SOURCE_ENV) == "bridge"
    # --completo y --debug apagan el perfil breve (ver core/orchestrator/response_profile.py).
    orchestrator.force_full = completo or debug
    # Planes de 2+ pasos: ocultar la investigación solo con un humano mirando una terminal.
    orchestrator.hide_investigation = _hide_investigation(
        completo=completo, debug=debug, plain=plain, json_out=json_out is not None
    )
    orchestrator.voice = _voice(completo=completo, debug=debug, plain=plain)
    # Flags de runtime que leen los agentes (avisos en stderr, progreso en TTY).
    config.QUIET = quiet
    config.PROGRESS_ENABLED = json_out is None and not plain  # la línea de progreso solo con render
    # Modo render (TTY sin --plain/--quiet/--json-out/bridge): la respuesta fija de estado de la sesión
    # (router.state_reply) antepone el resumen del contexto guardado; en crudo queda byte-idéntica.
    config.RENDER_ACTIVE = render.should_render(quiet=quiet, json_out=json_out is not None, plain=plain)
    if config.RENDER_ACTIVE and hasattr(orchestrator, "_stderr"):
        orchestrator._stderr = _RouteLineCapture(orchestrator._stderr)  # 0.7.0: "→ …" va a /detalle
    if trace:
        config.TRACE_ENABLED = True

    if task:
        try:
            while True:
                try:
                    result = orchestrator.run(
                        task,
                        use_llm_planner=not no_llm_planner,
                        forced_agent=agent,
                        # Con agente forzado se salta el planner: reanudar un run previo
                        # no aplica. Sin --agent se conserva el comportamiento de siempre.
                        resume=agent is None,
                    )
                    break
                except budget.BudgetGate as gate:
                    # Freno de gasto: con TTY pregunta y relanza; si no, exit 3 (dentro del helper).
                    if not _resolve_budget_gate(orchestrator, gate, _is_tty()):
                        raise typer.Exit(code=budget.EXIT_CODE)
        except KeyboardInterrupt:
            console.print("\nSesión terminada. Hasta luego.")
            raise typer.Exit(code=130)
        except _transient_errors() as exc:
            from minka.core.agents.base_agent import describe_transient

            console.print(describe_transient(exc), markup=False, highlight=False)
            raise typer.Exit(code=1)
        # Markdown legible solo con TTY y sin --quiet/--json-out/--plain/bridge; si no, el
        # texto crudo sin marcado de Rich (no se come los [...]). Ver core/render.py.
        shown = render.should_render(quiet=quiet, json_out=json_out is not None, plain=plain)
        render.print_response(
            result, console, render=shown, citations=getattr(orchestrator, "last_citation_items", None)
        )
        _check_absences(orchestrator, result)
        _print_footer(orchestrator, shown, result if isinstance(result, str) else "")
        _print_run_summary(orchestrator, quiet, shown=shown)
        # last_run_ok distingue "corrió y respondió" de "no pudo correr"
        # (p.ej. sesión AWS expirada, que devuelve un string, no una excepción).
        ok = getattr(orchestrator, "last_run_ok", True)
        if json_out:
            _write_json_out(
                json_out,
                task,
                agent,
                result,
                ok,
                getattr(orchestrator, "last_usage", None),
                getattr(orchestrator, "last_run_record", None),
            )
        if not ok:
            raise typer.Exit(code=getattr(orchestrator, "last_exit_code", None) or 1)
        return

    if interactive:
        _LIVE_SESSION["orchestrator"] = orchestrator  # `memoria proponer` lee de aquí los turnos reales (0.2.34)
        _LIVE_SESSION["runs"] = []  # tareas con agente de esta sesión, para /tokens y /status (0.8.3)
        reader = _make_reader()
        if nivel2 and reader.tty:
            from minka.core import shell

            repo_cwd = shell.cwd_repo()
            def _toolbar() -> str:
                if getattr(orchestrator, "mode", None) == minga.MODE_FREE:  # 0.4.0: modo y gasto de libre
                    return shell.toolbar_text(
                        project=getattr(config, "ACTIVE_PROJECT", None), repo=repo_cwd,
                        turns=len(getattr(orchestrator, "free_memory", [])),
                        session_usd=float(getattr(orchestrator, "free_session_usd", 0.0) or 0.0),
                        ceiling=float(getattr(getattr(orchestrator, "free_budget", None), "ceiling", 0.0) or 0.0),
                        mode=minga.MODE_FREE,
                    )
                return shell.toolbar_text(
                    project=getattr(config, "ACTIVE_PROJECT", None), repo=repo_cwd,
                    turns=len(getattr(orchestrator, "memory", [])), session_usd=float(getattr(orchestrator, "session_usd", 0.0) or 0.0),
                    ceiling=float(getattr(getattr(orchestrator, "budget", None), "ceiling", 0.0) or 0.0),
                )

            reader.toolbar = _toolbar
            branches_now: dict = {}

            def _refresh_prompt() -> None:
                """Ramas de REPOS para el prompt (git de solo lectura, 2 s por repo); un fallo deja el prompt anterior."""
                try:
                    branches_now.clear()
                    branches_now.update(shell.current_branches(getattr(config, "REPOS", {}) or {}))
                except Exception:  # noqa: BLE001
                    pass

            _refresh_prompt()
            reader.prompt = lambda: shell.prompt_text(getattr(config, "ACTIVE_PROJECT", None), branches_now)
        else:
            def _refresh_prompt() -> None:
                return None
        if nivel2 and reader.tty:
            _print_resume_notice()  # 0.3.1: solo con punto de control del proyecto activo; si no, nada
        keys = " Enter envía; Alt+Enter, salto de línea." if reader.tty else ""
        # Dos líneas desde la columna 0: la segunda ya no nace del corte por ancho de una sola línea larga.
        console.print(f"[dim]Escribe tu pedido en español.{keys}[/dim]")
        modo = " /modo," if nivel2 and reader.tty else ""  # 0.4.1: solo en modo render; crudo, el de siempre
        importar = " /importar, /adjuntar," if nivel2 and reader.tty else ""  # 0.5.0 y 0.6.0: ídem
        tokens = " /tokens," if nivel2 and reader.tty else ""  # 0.8.3: ídem
        console.print(
            f"[dim]Comandos: /ayuda, /status, /persona,{modo} /clear, /detalle,{tokens} /blame, /buscar, /grep, /leer,{importar} /copiar, /bien, /mal, salir.[/dim]\n"
        )
        try:
            while True:
                # Texto ya expandido: la memoria y el router nunca ven el marcador del pegado.
                user_input = reader.read()
                if not user_input:
                    continue
                low = user_input.lower()
                if low in ("salir", "exit", "quit"):
                    break
                if low == "/status":
                    branches = orchestrator.refresh_branches() if hasattr(orchestrator, "refresh_branches") else None
                    (_print_status_nivel2 if nivel2 else _print_status)(
                        len(getattr(orchestrator, "memory", [])),
                        getattr(orchestrator, "session_usd", 0.0),
                        branches.status_line() if branches is not None else "",
                        getattr(orchestrator, "feedback_counts", None),
                    )
                    continue
                if low == "/mal" or low.startswith("/mal "):
                    _mark_bad_routing(orchestrator, user_input[4:])
                    continue
                if low == "/bien" or low.startswith("/bien "):
                    _mark_good_response(orchestrator, user_input[5:])
                    continue
                if low == "/clear":
                    orchestrator.clear_session()
                    console.print("[dim]Historial limpio.[/dim]")
                    continue
                if low == "/detalle" or low.startswith("/detalle "):
                    parts = user_input.split(maxsplit=1)
                    _print_investigation(orchestrator, parts[1].strip() if len(parts) > 1 else "")
                    continue
                if low == "/blame" or low.startswith("/blame "):
                    console.print(blame_text(user_input[6:].strip()), markup=False, highlight=False, soft_wrap=True)
                    continue
                if low == "/ayuda":
                    _print_ayuda(orchestrator, render_mode=nivel2 and reader.tty)
                    continue
                if low == "/tokens" and nivel2 and reader.tty:
                    _print_tokens()  # 0.8.3: solo modo render; en crudo sigue siendo comando desconocido
                    continue
                if low == "/persona":
                    _print_persona()  # solo lectura: no escribe nada ni llama al modelo
                    continue
                if low == "/modo" or low.startswith("/modo "):
                    _switch_mode(orchestrator, low[5:].strip())  # 0.4.0: libre | guiado; sin modelo
                    continue
                if low == "/importar" or low.startswith("/importar "):
                    _importar(reader, user_input[9:].strip())  # 0.5.0: sin modelo, con aprobación
                    continue
                if low == "/adjuntar" or low.startswith("/adjuntar "):
                    _adjuntar(orchestrator, reader, user_input[9:].strip())  # 0.6.0: solo libre; sin modelo aquí
                    continue
                if sin_modelo.is_local_command(user_input):
                    _run_local_command(user_input)  # coste cero: no va al modelo ni suma turnos
                    continue
                if low == "/copiar":
                    console.print(portapapeles.copiar_ultimo(), markup=False, highlight=False)  # sin modelo, sin log
                    continue
                if low.startswith("/"):
                    console.print(
                        "[yellow]Comando desconocido. Disponibles: /ayuda, /status, /persona, /clear, /detalle, /blame, "
                        "/buscar, /grep, /leer, /copiar, /bien, /mal, salir.[/yellow]"
                    )
                    continue
                if is_shell_command(user_input, getattr(config, "REPOS", {}) or {}):
                    console.print(f"[yellow]{SHELL_COMMAND_MSG}[/yellow]")  # coste cero: no va al modelo
                    continue
                # El historial vive en orchestrator.memory: aquí solo viaja el pedido crudo.
                free_mode = getattr(orchestrator, "mode", None) == minga.MODE_FREE
                _take_route_lines(orchestrator)  # un pedido descartado en el freno no deja su línea al siguiente
                progress.set_session_cost(  # ya calculado: solo se muestra (en libre, el gasto de libre)
                    getattr(orchestrator, "free_session_usd" if free_mode else "session_usd", None)
                )
                try:
                    while True:
                        try:
                            result = orchestrator.run(user_input, use_llm_planner=not no_llm_planner)
                            break
                        except budget.BudgetGate as gate:
                            # Tope/ráfaga/estimado: "sí" relanza el mismo pedido; "no" lo descarta.
                            if not _resolve_budget_gate(orchestrator, gate, reader.tty):
                                result = None
                                break
                except _transient_errors() as exc:
                    from minka.core.agents.base_agent import describe_transient

                    console.print(describe_transient(exc), markup=False, highlight=False)
                    continue  # el REPL sigue vivo
                if result is None:
                    continue
                console.print()
                shown = render.should_render(quiet=quiet, plain=plain)
                render.print_response(
                    result, console, render=shown, citations=getattr(orchestrator, "last_citation_items", None)
                )
                console.print()
                portapapeles.remember(result if isinstance(result, str) else None)
                if getattr(orchestrator, "last_mode", None) == minga.MODE_FREE:
                    _print_free_footer(orchestrator, compact=shown and footer_compact())  # 0.7.0: PIE en render
                else:
                    _check_absences(orchestrator, result)
                    _print_footer(orchestrator, shown, result if isinstance(result, str) else "")
                _print_run_summary(orchestrator, quiet, shown=shown)
                _remember_run(orchestrator, user_input)
                _refresh_prompt()
        except (KeyboardInterrupt, EOFError):
            pass
        _propose_memory_on_exit(orchestrator)
        _LIVE_SESSION.pop("orchestrator", None)
        _LIVE_SESSION.pop("runs", None)
        console.print("\nSesión terminada. Hasta luego.")


SHELL_COMMAND_MSG = "eso es un comando de la shell; sal del REPL (Ctrl-D) y córrelo"


def cli_command_names() -> dict[str, set[str]]:
    """Subcomandos del CLI derivados de la app de typer: {comando: {subcomandos}} (grupos con sus comandos;
    comandos sueltos con conjunto vacío)."""
    out: dict[str, set[str]] = {}
    for cmd in app.registered_commands:
        out[cmd.name or cmd.callback.__name__] = set()
    for group in app.registered_groups:
        inner = group.typer_instance
        out[group.name or ""] = {c.name or c.callback.__name__ for c in inner.registered_commands}
    out.pop("", None)
    return out


def is_shell_command(line: str, repos: dict | None = None) -> bool:
    """Línea del REPL que es un comando del CLI y no un pedido: empieza por `minka`, por un grupo (memoria,
    evals, knowledge) seguido de uno de sus subcomandos o una opción, o por un comando suelto (doctor, stats,
    trace, init, verificar) solo, con una opción `-…` o con un alias de REPOS. "verificar el flujo" sigue siendo
    un pedido para el modelo."""
    tokens = (line or "").strip().split()
    if not tokens:
        return False
    first = tokens[0].lower()
    if first == APP_NAME:
        return True
    names = cli_command_names()
    if first not in names:
        return False
    if len(tokens) == 1 or tokens[1].startswith("-"):
        return True
    if names[first]:
        return tokens[1].lower() in names[first]
    return tokens[1] in (repos or {})


def _print_resume_notice() -> None:
    """Aviso de arranque del REPL en modo render (0.3.1): una línea si hay punto de control del proyecto activo."""
    from minka.core.memory import checkpoint

    try:
        data = checkpoint.load(config, getattr(config, "ACTIVE_PROJECT", None))
        if data:
            with console.use_theme(render.render_theme(console)):
                console.print(render.resume_text(checkpoint.notice_line(data), data.get("ts")), highlight=False, soft_wrap=True)
    except Exception:  # noqa: BLE001 — el aviso es adicional
        pass


MODE_HELP = "Modo {mode}. Cambia con /modo libre (conversación directa con Minga) o /modo guiado (router y agentes)."


def _switch_mode(orchestrator, arg: str) -> None:
    """/modo [libre|guiado] (0.4.0): sin argumento dice el modo actual. Nunca llama al modelo."""
    current = getattr(orchestrator, "mode", minga.MODE_GUIDED)
    if not arg:
        console.print(MODE_HELP.format(mode=current), markup=False, highlight=False)
        return
    if arg not in minga.MODES:
        console.print(f"Modo desconocido: {arg}. {MODE_HELP.format(mode=current)}", markup=False, highlight=False)
        return
    orchestrator.mode = arg
    if arg == minga.MODE_FREE:
        ceiling = float(getattr(getattr(orchestrator, "free_budget", None), "ceiling", 0.0) or 0.0)
        console.print(
            f"Modo libre: conversas con Minga, sin router ni planner. Solo lee y busca; tope ${ceiling:.2f} por sesión "
            "y su propio historial. /modo guiado para volver.",
            markup=False, highlight=False,
        )
    else:
        console.print("Modo guiado: router y agentes, como siempre.", markup=False, highlight=False)


def _free_cost_text(orchestrator) -> str:
    """Costo de la respuesta y gasto de la sesión libre, como en el pie completo."""
    record = getattr(orchestrator, "last_run_record", None) or {}
    cost = record.get("cost_usd")
    budget_state = getattr(orchestrator, "free_budget", None)
    spent = float(getattr(budget_state, "session_usd", 0.0) or 0.0)
    ceiling = float(getattr(budget_state, "ceiling", 0.0) or 0.0)
    shown = f"${cost:.4f}" if isinstance(cost, (int, float)) else "sin precio"
    return f"{shown} esta respuesta · ${spent:.2f}/${ceiling:.2f} en la sesión libre"


def _print_free_footer(orchestrator, compact: bool = False) -> None:
    """Pie del modo libre: citas verificadas (0.4.1, informativo), costo de la respuesta y gasto de la sesión libre.
    Compacto (0.7.0, solo modo render con PIE="compacto"): sin costo, que queda en /detalle."""
    record = getattr(orchestrator, "last_run_record", None) or {}
    tail = "/detalle" if compact else _free_cost_text(orchestrator)
    console.print(f"libre · {free_citations_text(record)} · {tail}", markup=False, highlight=False, style="dim")


def free_citations_text(record: dict) -> str:
    """Pie de citas del modo libre (0.4.1): lo verificado contra REPOS separado del criterio del modelo."""
    total = int(record.get("citations_total") or 0)
    if not total:
        return "sin citas · todo es criterio"
    ok = int(record.get("citations_ok") or 0)
    missing = int(record.get("citations_missing") or 0)
    parts = [f"{ok}/{total} citas ✓"]
    if missing:
        parts.append(f"{missing} no encontrada{'s' if missing != 1 else ''}")
    parts.append("resto: criterio")
    return " · ".join(parts)


def _print_persona() -> None:
    """/persona (0.3.0): preferencias activas o cómo crearlas, redactado para pantalla. No escribe nada."""
    from minka.core import persona, security

    lines = persona.screen_lines(
        getattr(config, "PERSONA", None), getattr(config, "PERSONA_DEFAULTS", None),
        config.DATA_DIR, getattr(config, "PERSONA_FILENAME", "persona.py"),
    )
    for line in lines:
        console.print(security.redact_for_screen(line)[0], markup=False, highlight=False, soft_wrap=True)


# Orquestador del REPL en curso (solo en memoria del proceso). Sin REPL vivo no hay turnos que revisar.
_LIVE_SESSION: dict = {}
NO_LIVE_SESSION_MSG = (
    "memoria: no hay sesión viva en este proceso; las propuestas se generan al cerrar el REPL (salir o Ctrl-D)."
)


def _propose_memory_on_exit(orchestrator) -> None:
    """Al cerrar el REPL: propuestas de memoria en cuarentena (nunca escribe en knowledge/team/)."""
    from minka.core.memory import memoria

    project = getattr(config, "ACTIVE_PROJECT", None)
    if not project or not memoria.enabled(config):
        return
    try:
        turns = list(getattr(orchestrator, "memory", None).turns) if getattr(orchestrator, "memory", None) else []
        saved = memoria.propose_from_turns(config, project, turns, orchestrator._citation_index())
    except Exception:  # noqa: BLE001 — la memoria nunca rompe el cierre
        return
    if saved:
        console.print(
            f"[dim]{len(saved)} propuesta(s) de memoria en cuarentena · revísalas con `minka memoria revisar`.[/dim]"
        )


memoria_app = typer.Typer(help="Memoria con cuarentena: minka propone, una persona aprueba (sin LLM).")
app.add_typer(memoria_app, name="memoria")


def _memoria_project(project: str | None) -> str:
    _activate_project(project, quiet=True, required=False)
    active = getattr(config, "ACTIVE_PROJECT", None)
    if not active:
        console.print("[red]No hay proyecto activo: usa --project o DEFAULT_PROJECT.[/red]")
        raise typer.Exit(code=2)
    return active


@memoria_app.command("proponer", help="Genera propuestas desde la sesión viva del REPL (solo afirmaciones con cita verificada).")
def memoria_proponer(project: str = typer.Option(None, "--project", help="Proyecto (default: el activo).")):
    from minka.core.memory import memoria

    active = _memoria_project(project)
    if not memoria.enabled(config):
        console.print("memoria: apagada (MINKA_PRIVATE=1 o MEMORIA_ENABLED=False); no se genera nada.", markup=False)
        raise typer.Exit(code=0)
    orch = _LIVE_SESSION.get("orchestrator")
    if orch is None or getattr(orch, "memory", None) is None:
        console.print(NO_LIVE_SESSION_MSG, markup=False)
        raise typer.Exit(code=0)
    turns = list(orch.memory.turns)
    saved = memoria.propose_from_turns(config, active, turns, orch._citation_index())
    console.print(f"memoria: {len(saved)} propuesta(s) nueva(s) en cuarentena ({len(turns)} turno(s) revisados).", markup=False)


@memoria_app.command("listar", help="Pendientes en cuarentena (aplica la retención de MEMORIA_KEEP_DAYS).")
def memoria_listar(project: str = typer.Option(None, "--project", help="Proyecto (default: el activo).")):
    from minka.core.memory import memoria

    active = _memoria_project(project)
    pending = memoria.list_pending(config, active)
    if not pending:
        console.print("memoria: sin propuestas pendientes.", markup=False)
        return
    for i, prop in enumerate(pending, 1):
        console.print(memoria.format_proposal(prop, i, len(pending)), markup=False, highlight=False)


@memoria_app.command("revisar", help="Revisa cada propuesta: a(probar) / r(echazar) / e(ditar) / s(altar). Aprobar escribe en el session_log.")
def memoria_revisar(project: str = typer.Option(None, "--project", help="Proyecto (default: el activo).")):
    from minka.core.memory import memoria

    active = _memoria_project(project)
    pending = memoria.list_pending(config, active)
    if not pending:
        console.print("memoria: sin propuestas pendientes.", markup=False)
        return
    user = memoria.reviewer()
    approved = rejected = skipped = 0
    for i, prop in enumerate(pending, 1):
        console.print(memoria.format_proposal(prop, i, len(pending)), markup=False, highlight=False)
        answer = typer.prompt("  a(probar) / r(echazar) / e(ditar) / s(altar)", default="s").strip().lower()[:1]
        if answer == "a":
            memoria.approve(config, active, prop.id, user=user)
            approved += 1
        elif answer == "e":
            text = typer.prompt("  Texto final", default=prop.texto)
            try:
                memoria.approve(config, active, prop.id, text=text, user=user)
                approved += 1
            except ValueError as exc:
                console.print(f"  no aprobada: {exc}", markup=False)
                skipped += 1
        elif answer == "r":
            memoria.discard(config, active, prop.id)
            rejected += 1
        else:
            skipped += 1
    console.print(
        f"memoria: {approved} aprobada(s) → {memoria.session_log_path(config, active).name} (aprobada por {user}), "
        f"{rejected} rechazada(s) borrada(s), {skipped} pendiente(s).",
        markup=False,
    )


@memoria_app.command("descartar", help="Borra propuestas pendientes (exige --todo).")
def memoria_descartar(
    project: str = typer.Option(None, "--project", help="Proyecto (default: el activo)."),
    todo: bool = typer.Option(False, "--todo", help="Borra todas las pendientes del proyecto."),
):
    from minka.core.memory import memoria

    active = _memoria_project(project)
    if not todo:
        console.print("memoria descartar exige --todo.", markup=False)
        raise typer.Exit(code=2)
    n = memoria.discard_all(config, active)
    console.print(f"memoria: {n} propuesta(s) borrada(s).", markup=False)


@app.command("trace", help="Lee o limpia las trazas locales por corrida (output/trace, TRACE_ENABLED o --trace).")
def trace_cmd(
    run_id: str = typer.Argument(None, help="run_id (o prefijo único) de la corrida a leer."),
    last: bool = typer.Option(False, "--last", help="Lee la corrida trazada más reciente."),
    clear: bool = typer.Option(False, "--clear", help="Borra todas las trazas."),
):
    if clear:
        n = trace_log.clear(config)
        console.print(f"trace: {n} traza(s) retirada(s)." if n else "trace: no había trazas.")
        return
    if run_id:
        path = trace_log.find_run(config, run_id)
        if path is None:
            console.print(f"trace: no hay una corrida única que empiece por {run_id!r}.")
            raise typer.Exit(code=1)
    elif last:
        runs = trace_log.list_runs(config)
        if not runs:
            console.print("trace: no hay trazas. Activa TRACE_ENABLED o corre con --trace.")
            raise typer.Exit(code=1)
        path = runs[-1]
    else:
        runs = trace_log.list_runs(config)
        if not runs:
            console.print("trace: no hay trazas. Activa TRACE_ENABLED o corre con --trace.")
            return
        for p in runs[-20:]:
            console.print(f"{p.parent.name}  {p.stem}", markup=False, highlight=False)
        console.print(f"[dim]{len(runs)} traza(s); `trace <run_id>` o `trace --last` para leer una.[/dim]")
        return
    console.print(trace_log.format_run(path, trace_log.read_run(path)), markup=False, highlight=False)


def _stats_purge(que: str | None, before: str | None, yes: bool) -> None:
    """`stats --purge --que <metricas|logs|feedback|todo> [--before AAAA-MM-DD] [--yes]`: por defecto solo
    cuenta; con --yes borra. --before aplica a lo elegido (metricas: archivos de días anteriores; logs y
    feedback: líneas con ts anterior). Nunca toca baseline_v3.json."""
    from datetime import date

    if not que:
        console.print(f"[red]--purge exige --que {'|'.join(metrics.PURGE_KINDS)}[/red]")
        raise typer.Exit(code=2)
    if que not in metrics.PURGE_KINDS:
        console.print(f"[red]--que debe ser uno de: {', '.join(metrics.PURGE_KINDS)}[/red]")
        raise typer.Exit(code=2)
    limit = None
    if before:
        try:
            limit = date.fromisoformat(before)
        except ValueError:
            console.print("[red]--before debe ser AAAA-MM-DD[/red]")
            raise typer.Exit(code=2)
    plan = metrics.purge_plan(config, limit, que)
    if not plan:
        console.print("Nada que borrar.")
        return
    by_kind: dict[str, tuple[int, int]] = {}
    for item in plan:
        f, lines = by_kind.get(item.kind, (0, 0))
        by_kind[item.kind] = (f + 1, lines + item.lines)
    resumen = " · ".join(f"{k}: {f} archivo(s), {n} línea(s)" for k, (f, n) in sorted(by_kind.items()))
    alcance = f"--que {que}" + (f" --before {before}" if before else "")
    if not yes:
        console.print(
            f"Simulación (nada borrado) {alcance}: {resumen}. Añade --yes para borrar. baseline_v3.json nunca se toca.",
            soft_wrap=True, markup=False, highlight=False,
        )
        return
    removed = metrics.purge(plan, limit)
    console.print(
        f"Borrados {removed} archivo(s) {alcance}: {resumen}. baseline_v3.json intacto.",
        soft_wrap=True, markup=False, highlight=False,
    )


def _stats_health(semana: str | None, crudo: bool) -> None:
    """`stats --salud [--semana AAAA-MM-DD] [--crudo]`: categorías por semana ISO (ancla, 4 anteriores) y base v3."""
    from datetime import date

    from minka.core import health

    anchor = date.today()
    if semana:
        try:
            anchor = date.fromisoformat(semana)
        except ValueError:
            console.print("[red]--semana debe ser AAAA-MM-DD[/red]")
            raise typer.Exit(code=2)
    table = health.health_table(config, anchor)
    need = health.min_n(config)
    header, rows = health.table_rows(table, need, crudo)
    rich_table = Table(show_edge=False, pad_edge=False)
    for i, col in enumerate(header):
        rich_table.add_column(col, justify="left" if i == 0 else "right")
    for row in rows:
        rich_table.add_row(*row)
    first = table["columns"][0]
    console.print(
        f"[bold]salud · semana {first['label']} ({first['start']}..{first['end']}) y 4 anteriores[/bold] · "
        f"n mínimo por categoría {need} (HEALTH_MIN_N)" + (" · --crudo: cifras con muestra pequeña" if crudo else ""),
        soft_wrap=True,
    )
    console.print(rich_table)
    base = table.get("baseline")
    note = (
        f"base v3: {base['range'][0]}..{base['range'][1]} ({(base.get('categories') or {}).get('corridas', {}).get('n', '—')} corridas)"
        if base else "base v3: sin baseline_v3.json (minka stats --freeze-baseline)"
    )
    if base and table.get("baseline_filter_ok") is not True:
        why = "no registró su filtro de fuentes (anterior a 0.2.6)" if table.get("baseline_filter_ok") is None else (
            f"usa un filtro de fuentes distinto ({base.get('source_filter')})"
        )
        console.print(
            f"[yellow]⚠ la base v3 {why}; las columnas semanales usan {metrics.SOURCE_FILTER}: "
            "la comparación con la base no es válida. Recongela con `minka stats --freeze-baseline --force`.[/yellow]",
            soft_wrap=True, markup=True, highlight=False,
        )
    console.print(
        f"[dim]{note}     costo: mediana por corrida ok, tarifa de lista; % sobre corridas ok sin eval_quality; "
        "ausencias refutadas sobre las evaluables; /bien sobre /bien+/mal de response_feedback.jsonl[/dim]",
        soft_wrap=True,
    )


def _stats_freeze_baseline(force: bool) -> None:
    try:
        payload = metrics.freeze_baseline(config, force=force)
    except FileExistsError as exc:
        console.print(f"[yellow]Ya existe {exc}; usa --force para sobrescribirlo.[/yellow]")
        raise typer.Exit(code=1)
    cats = payload["categories"]
    console.print(
        f"baseline_v3.json escrito (0600): rango {payload['range'][0]}..{payload['range'][1]}, "
        f"{cats['corridas']['n']} corridas. {payload['note']}",
        markup=False, highlight=False, soft_wrap=True,
    )
    for name, c in cats.items():
        if name != "corridas":
            console.print(f"  {name}: {c['value'] if c['value'] is not None else '—'} (n={c['n']})", markup=False, highlight=False)


@app.command("stats", help="Tokens, cache, costo y tiempo de las corridas registradas.")
def stats(
    day: str = typer.Option(None, "--day", help="Día local YYYY-MM-DD (default: hoy)."),
    month: str = typer.Option(None, "--month", help="Mes local YYYY-MM (agrega sus días)."),
    project: str = typer.Option(None, "--project", help="Solo corridas de este proyecto."),
    agent: str = typer.Option(None, "--agent", help="Solo este agente (p.ej. development)."),
    source: str = typer.Option(
        None, "--source", help=f"Solo corridas con este origen (repl|cli|bridge o la etiqueta {SOURCE_ENV})."
    ),
    salud: bool = typer.Option(
        False, "--salud", help="Tabla de salud por semana ISO (actual, 4 anteriores y base v3); el n siempre visible."
    ),
    semana: str = typer.Option(
        None, "--semana", help="Con --salud: fecha AAAA-MM-DD cuya semana ISO ocupa la primera columna (default: hoy)."
    ),
    crudo: bool = typer.Option(
        False, "--crudo", help="Con --salud: muestra las cifras aunque n < HEALTH_MIN_N, con el aviso 'muestra pequeña'."
    ),
    purge: bool = typer.Option(False, "--purge", help="Simula el borrado (con --yes borra). Exige --que."),
    que: str = typer.Option(None, "--que", help="Con --purge (obligatorio): metricas | logs | feedback | todo."),
    before: str = typer.Option(
        None, "--before", help="Con --purge: solo lo anterior a AAAA-MM-DD (metricas: archivos por día; logs y feedback: líneas por ts)."
    ),
    yes: bool = typer.Option(False, "--yes", help="Con --purge: borra de verdad."),
    freeze_baseline: bool = typer.Option(
        False, "--freeze-baseline", help="Escribe output/metrics/baseline_v3.json desde los registros del rango v3 (no sobrescribe sin --force)."
    ),
    force: bool = typer.Option(False, "--force", help="Con --freeze-baseline: sobrescribe el baseline existente."),
):
    if purge:
        _stats_purge(que, before, yes)
        return
    if freeze_baseline:
        _stats_freeze_baseline(force)
        return
    if salud:
        _stats_health(semana, crudo)
        return
    label = f"mes {month}" if month else f"día {day or metrics.local_day()}"
    if source:
        label += f" · source {source}"
    agg = metrics.aggregate(metrics.read_run_records(day=day, month=month), project, agent, source)
    if not agg["runs"]:
        console.print(f"Sin corridas registradas para {label}.")
        return

    tokens = agg["tokens"]
    total = sum(
        tokens[k]
        for k in (
            "input_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
            "output_tokens",
        )
    )
    saving = ""
    if agg["baseline_usd"]:
        pct = (agg["baseline_usd"] - agg["cost_usd"]) / agg["baseline_usd"]
        saving = f" (baseline opus {metrics.fmt_usd(agg['baseline_usd'])}, ahorro {pct:.0%})"
    console.print(
        f"[bold]{label}[/bold] · corridas {agg['runs']} · ok {agg['ok']} · "
        f"{agg['duration_s'] / 60:.0f} min · {metrics.fmt_tokens(total)} tokens "
        f"({metrics.fmt_cache(tokens)}) · {metrics.fmt_usd(agg['cost_usd'])}{saving} "
        f"{metrics.SCOPE_NOTE}",
        soft_wrap=True,
    )
    # Tope diario: solo aviso (nunca bloquea), sobre el día y sin las corridas de eval_quality.
    daily_max = float(getattr(config, "DAILY_MAX_USD", 0) or 0)
    if not month and not source and daily_max > 0 and (agg["cost_usd"] or 0) >= daily_max:
        console.print(
            f"[yellow]⚠ aviso: el gasto del día {metrics.fmt_usd(agg['cost_usd'])} alcanza "
            f"DAILY_MAX_USD ${daily_max:.2f} (informativo, no bloquea).[/yellow]",
            soft_wrap=True,
        )

    table = Table(show_edge=False, pad_edge=False)
    for col in ("agente", "corridas", "requests", "tokens", "cache", "$", "p90 $"):
        table.add_column(col, justify="left" if col == "agente" else "right")
    for name, row in sorted(agg["agents"].items(), key=lambda kv: -kv[1]["cost_usd"]):
        row_total = sum(
            row[k]
            for k in (
                "input_tokens",
                "cache_read_input_tokens",
                "cache_creation_input_tokens",
                "output_tokens",
            )
        )
        table.add_row(
            name,
            str(row["runs"]),
            str(row["requests"]),
            metrics.fmt_tokens(row_total),
            metrics.fmt_cache(row).removeprefix("cache "),
            metrics.fmt_usd(row["cost_usd"]),
            metrics.fmt_usd(row["p90_usd"]),
        )
    console.print(table)

    routers = " · ".join(f"{k} {v}" for k, v in sorted(agg["routers"].items()))
    console.print(
        f"[dim]router: {routers}     fix-loop: {agg['fix_loop_runs']} corrida(s), "
        f"{agg['fix_loop_iters']} iteraciones     tools repetidas bloqueadas: "
        f"{agg['repeated_tool_calls']}     vueltas con tope: {agg['iterations_capped']}     "
        f"cierres recortados: {agg['closings_removed']} "
        f"({agg['ends_with_offer']} respuestas con oferta)     citas no encontradas: "
        f"{agg['citations_missing']}/{agg['citations_total']} · símbolo ok {agg['citations_ok']}, "
        f"lejano {agg['citations_symbol_far']}, ausente {agg['citations_symbol_absent']}     afirmaciones sin respaldo: "
        f"{agg['claims_unsupported']}/{agg['claims_checked']} (doc {agg['claims_doc']}, "
        f"bloques propuestos {agg['blocks_proposed']})"
        f"     contradicciones entre pasos: {agg['claims_contradictory']}"
        f"     declarado sin leer: {agg['claims_unread']}"
        f"     salidas cortadas: {agg['truncated_outputs']}"
        f"     excluidos por política: {agg['security_excluded']}     redacciones: "
        f"{' · '.join(f'{k} {v}' for k, v in sorted(agg['redactions'].items())) or 0}"
        f"     decisiones usadas: {agg['decisions_used']} · referencias sin respaldo: "
        f"{agg['decisions_unsupported']}     inferidas sin herramienta: {agg['claims_inferred']} · "
        f"inconsistentes: {agg['claims_inconsistent']} · riesgos sin catálogo: {agg['risks_unsupported']}     "
        f"interrumpidas: {agg['interrupted']} · "
        f"respuestas vacías: {agg['empty_responses']}     ausencias: {agg['absences_said']} dichas · "
        f"{agg['absences_refuted']} refutadas · {agg['absences_unclear']} no evaluables[/dim]",
        soft_wrap=True,  # una sola línea lógica: sin cortes a mitad de un contador
    )
    hashes = agg.get("prompt_hashes") or {}
    if hashes:
        listed = " · ".join(f"{h} ×{n}" for h, n in sorted(hashes.items(), key=lambda kv: -kv[1]))
        console.print(
            f"[dim]línea base (prompt_hash): {listed}"
            + ("     ⚠ más de una línea base en el rango" if len(hashes) > 1 else "")
            + "[/dim]",
            soft_wrap=True,
        )


evals_app = typer.Typer(help="Evaluaciones del motor que llaman al LLM (cuestan tokens).")
app.add_typer(evals_app, name="evals")


@evals_app.command("routing", help="Mide el planner con los casos de información (solo planner, sin agentes).")
def evals_routing(
    runs: int = typer.Option(3, "--runs", min=1, max=5, help="Corridas por caso (máx 5)."),
    json_out: Path = typer.Option(None, "--json-out", help="Escribe el reporte completo en JSON."),
    from_feedback: bool = typer.Option(
        False,
        "--from-feedback",
        help="Sin LLM: convierte evals/routing_feedback.jsonl (/mal) en evals/routing_cases.draft.json para revisar a mano.",
    ),
):
    from minka.core.evaluator import routing_evals, routing_feedback

    if from_feedback:
        try:
            path, n, skipped = routing_feedback.draft_cases(config)
        except (OSError, ValueError) as exc:
            console.print(f"[red]No se pudo generar el borrador: {exc}[/red]")
            raise typer.Exit(code=1)
        console.print(
            f"Borrador: {path} · {n} caso(s)" + (f" · {skipped} omitido(s) sin texto (solo hash)" if skipped else "")
        )
        console.print(
            "[dim]Revísalo a mano y mueve lo válido a evals/routing_cases.json del proyecto. "
            "Ambos archivos contienen texto de tus pedidos: no versionar.[/dim]"
        )
        return

    _require_llm_backend()
    if getattr(config, "USE_BEDROCK", False):
        ok, msg = config.get_aws_session().ensure_sso_login()
        if not ok:
            console.print(msg, markup=False)
            raise typer.Exit(code=1)
    cases = routing_evals.info_cases(project_path=routing_feedback.project_cases_path(config))
    console.print(
        f"[dim]{len(cases)} casos × {runs} corridas, solo el planner "
        f"({config.MODELS.get('planner', '?')}); nunca agentes.[/dim]"
    )
    report = routing_evals.evaluate(cases, runs)
    console.print(routing_evals.format_report(report), markup=False, soft_wrap=True)
    if json_out:
        metrics.mkdir_private(json_out.parent)
        metrics.write_private(json_out, json.dumps(report, ensure_ascii=False, indent=2))
        console.print(f"[dim]Reporte: {json_out}[/dim]")


@evals_app.command(
    "quality",
    help="Golden set del proyecto con verificación determinista (git grep, citas, conteos; sin juez LLM). "
    "Humo: --runs 1 y tope $6; cierre: --runs 3 con su propio --max-usd. Las corridas van con "
    "MINKA_SOURCE=eval_quality y no entran en `minka stats`.",
)
def evals_quality(
    project: str = typer.Option(None, "--project", help="Proyecto (default: el activo)."),
    runs: int = typer.Option(1, "--runs", min=1, max=5, help="Corridas por caso (humo 1, cierre 3)."),
    max_usd: float = typer.Option(None, "--max-usd", help="Tope de gasto; default 6.0 (humo) o 15.0 con --runs 3."),
    json_out: Path = typer.Option(None, "--json-out", help="Reporte completo en JSON (sin respuestas)."),
    refresh: str = typer.Option(None, "--refresh", help="Reescribe repo_commit del caso <id> tras revisión humana y sale."),
    aprobar: str = typer.Option(None, "--aprobar", help="Marca el caso <id> como revisado (copia previa cases.json.pre_<fecha>) y sale."),
    retirar: str = typer.Option(None, "--retirar", help="Quita el caso <id> del set (copia previa cases.json.pre_<fecha>) y sale."),
    draft: bool = typer.Option(False, "--draft", help="Escribe borradores 'sin revisar' desde knowledge/extracted y sale ($0)."),
    template: bool = typer.Option(False, "--template", help="Usa la plantilla genérica del paquete en vez del cases.json del proyecto."),
):
    from minka.core.evaluator import quality_evals as qe

    _activate_project(project, quiet=True, required=False)
    active = getattr(config, "ACTIVE_PROJECT", None)
    if not active and not template:
        console.print("[red]No hay proyecto activo: usa --project o DEFAULT_PROJECT.[/red]")
        raise typer.Exit(code=2)
    if refresh or aprobar or retirar:
        if refresh:
            ok, msg = qe.refresh_commit(config, active, refresh)
        elif aprobar:
            ok, msg = qe.approve_case(config, active, aprobar)
        else:
            ok, msg = qe.retire_case(config, active, retirar)
        console.print(msg, markup=False)
        raise typer.Exit(code=0 if ok else 1)
    if draft:
        _, msg = qe.draft_cases(config, active)
        console.print(msg, markup=False)
        raise typer.Exit(code=0)
    cases = qe.load_cases(active or "", config, template=template)
    if not cases:
        console.print(f"[red]Sin casos: crea projects/{active}/evals/cases.json o usa --draft.[/red]")
        raise typer.Exit(code=2)
    if max_usd is None:
        max_usd = qe.DEFAULT_MAX_USD if runs == 1 else 15.0
    _require_llm_backend()
    if getattr(config, "USE_BEDROCK", False):
        ok, msg = config.get_aws_session().ensure_sso_login()
        if not ok:
            console.print(msg, markup=False)
            raise typer.Exit(code=1)
    medians = qe.route_medians()
    console.print(
        f"[dim]{len(cases)} casos × {runs} corrida(s) · tope ${max_usd:.2f} · medianas por ruta: "
        + " · ".join(f"{k} ${v:.3f}" for k, v in sorted(medians.items())) + "[/dim]"
    )
    report = qe.evaluate(cases, getattr(config, "REPOS", {}), runs=runs, max_usd=max_usd, medians=medians)
    console.print(qe.format_report(report), markup=False, soft_wrap=True)
    if json_out:
        metrics.mkdir_private(json_out.parent)
        metrics.write_private(json_out, json.dumps(report, ensure_ascii=False, indent=2))
        console.print(f"[dim]Reporte: {json_out}[/dim]")
    if report.get("stopped"):
        raise typer.Exit(code=3)


knowledge_app = typer.Typer(help="Mantenimiento del knowledge del proyecto (sin LLM salvo `init --with-model`).")
app.add_typer(knowledge_app, name="knowledge")


def _knowledge_with_model(draft, project: str, out_dir: Path, max_usd: float | None, yes: bool) -> None:
    """`knowledge init --with-model`: entrada acotada y redactada, estimado y confirmación ANTES de llamar,
    presupuesto de sesión/ráfaga, una llamada estructurada, verificación de citas y anexo al borrador."""
    from minka.core import stacks
    from minka.core.agents.base_agent import build_llm_client, resolve_model_id
    from minka.core.knowledge import model_draft
    from minka.core.orchestrator import budget
    from minka.core.orchestrator.approval_gate import ApprovalGate
    from minka.core.tools.analysis.citations import RepoIndex

    profile = stacks.profile(config)
    if profile.name not in model_draft.MODEL_SUPPORTED_STACKS:
        console.print(f"[red]--with-model solo aplica a {', '.join(model_draft.MODEL_SUPPORTED_STACKS)}; STACK={profile.name}: sin llamada al modelo (sin gasto).[/red]")
        raise typer.Exit(code=2)
    ceiling = float(max_usd if max_usd is not None else getattr(config, "KNOWLEDGE_MODEL_MAX_USD", model_draft.DEFAULT_MAX_USD))
    model = getattr(config, "KNOWLEDGE_MODEL", None) or config.MODELS.get("report_agent", getattr(config, "DEFAULT_MODEL", config.ANTHROPIC_MODEL))
    index = RepoIndex(getattr(config, "REPOS", {}) or {})
    inputs = model_draft.collect_inputs(config, index, profile.extensions)
    if not inputs.files:
        console.print("[red]--with-model: ningún archivo rastreado apto (excluidos, binarios o grandes); sin llamada al modelo (sin gasto).[/red]")
        raise typer.Exit(code=2)
    estimate = model_draft.estimate_usd(inputs.chars, model)
    plan = model_draft.plan_text(inputs, model, estimate, ceiling, private=bool(getattr(config, "PRIVATE_MODE", False)))
    if estimate is None or estimate > ceiling:
        console.print(plan, markup=False, highlight=False)
        console.print(f"[red]--with-model: coste estimado {'sin tarifa' if estimate is None else f'${estimate:.2f}'} supera --max-usd ${ceiling:.2f}; no se llama al modelo.[/red]")
        raise typer.Exit(code=3)
    state = budget.BudgetState()
    try:
        state.before_agent()
        state.check_estimate(estimate, 1)
    except budget.BudgetGate as gate:
        line = gate.line() if callable(getattr(gate, "line", None)) else getattr(gate, "line", str(gate))
        console.print(f"{line} · --with-model no se ejecuta (exit {budget.EXIT_CODE}).", markup=False, style="red")
        raise typer.Exit(code=budget.EXIT_CODE)
    if not yes:
        approved = ApprovalGate(config).request(str(out_dir / "with_model_plan.md"), plan, f"knowledge init --with-model: coste estimado ${estimate:.2f}")
        if not approved:
            console.print("Sin llamada al modelo; el borrador queda determinista.", markup=False)
            return
    _require_llm_backend()
    try:
        client = build_llm_client()
        parsed, error, usage = model_draft.call_model(client, resolve_model_id(model), inputs, project)
    except Exception as exc:  # noqa: BLE001 — sin modelo el borrador determinista sigue valiendo
        parsed, error, usage = None, f"{type(exc).__name__}", {}
    cost = model_draft.cost_usd({**usage, "model": model}, model) if usage else None
    state.after_run(cost, had_agent=True)
    if parsed is None:
        console.print(f"[yellow]--with-model: el modelo no devolvió un borrador válido ({error}); se escribe solo lo determinista.[/yellow]", markup=False)
        return
    result = model_draft.verify_lines(parsed, index, model)
    result.usage = usage
    model_draft.merge_into_draft(draft, result)
    console.print(
        f"--with-model: {len(inputs.files)} archivo(s) enviados · coste {'—' if cost is None else f'${cost:.3f}'} · "
        f"{result.ok} afirmación(es) con cita ok, {result.review} [revisar], {result.discarded} descartada(s)",
        markup=False, highlight=False, style="dim",
    )


@knowledge_app.command(
    "check",
    help="Verifica las citas archivo:línea de knowledge/extracted/ y del catálogo de riesgos "
    "contra los repos de REPOS. Exit 1 si hay citas rotas.",
)
def knowledge_check(
    project: str = typer.Option(
        None, "--project", help="Proyecto a revisar (default: el activo / DEFAULT_PROJECT)."
    ),
):
    from minka.core.tools.analysis import citations, freshness

    _activate_project(project, quiet=True, required=False)
    active = getattr(config, "ACTIVE_PROJECT", None)
    if not active:
        console.print("[red]No hay proyecto activo: usa --project o DEFAULT_PROJECT.[/red]")
        raise typer.Exit(code=2)
    index = citations.RepoIndex(getattr(config, "REPOS", {}))
    if index.empty:
        console.print("[red]REPOS no tiene rutas válidas: nada contra qué verificar.[/red]")
        raise typer.Exit(code=2)
    results = citations.check_project(config, active)
    console.print(citations.format_report(results), markup=False, soft_wrap=True)
    # Aviso de fuentes cambiadas desde la extracción (solo aquí, no en `init --apply`): no toca el exit code.
    notice = freshness.source_notice(config, active)
    if notice:
        console.print(notice, markup=False, soft_wrap=True)
    if citations.broken(results):
        raise typer.Exit(code=1)


@knowledge_app.command(
    "scan",
    help="Busca secretos en knowledge/ del proyecto (sin LLM): ruta:línea y tipo, nunca el valor. "
    "Exit 1 si hay hallazgos de alta confianza; hex/base64 largos solo se marcan 'revisar'.",
)
def knowledge_scan(
    project: str = typer.Option(None, "--project", help="Proyecto a revisar (default: el activo)."),
):
    from minka.core import security

    _activate_project(project, quiet=True, required=False)
    active = getattr(config, "ACTIVE_PROJECT", None)
    if not active:
        console.print("[red]No hay proyecto activo: usa --project o DEFAULT_PROJECT.[/red]")
        raise typer.Exit(code=2)
    root = Path(config.PROJECTS_DIR) / active / "knowledge"
    hits = security.scan_tree(root, getattr(config, "RISK_PATTERNS", None))
    console.print(f"knowledge de {active}: {root}", markup=False)
    console.print(security.format_scan(hits), markup=False, highlight=False)
    if any(h["level"] == "fallo" for h in hits):
        raise typer.Exit(code=1)


@knowledge_app.command(
    "init",
    help="Genera un borrador de knowledge (architecture.md + _sources.json) a partir del código, "
    "sin modelo: árbol, módulos, imports, README, manifiesto y git log, con citas verificadas. "
    "Escribe en output/knowledge_draft/<p>/ y muestra el diff; --apply lo copia sin sobrescribir.",
)
def knowledge_init(
    project: str = typer.Option(None, "--project", help="Proyecto (default: el activo / por cwd)."),
    apply: bool = typer.Option(False, "--apply", help="Copia el borrador a knowledge/extracted/ (pide confirmación)."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Con --apply: no pregunta."),
    with_model: bool = typer.Option(False, "--with-model", help="Añade una narrativa generada con el modelo (solo archivos rastreados, redactados; una cita verificada por afirmación)."),
    max_usd: float = typer.Option(None, "--max-usd", help="Con --with-model: aborta si el coste estimado lo supera (default KNOWLEDGE_MODEL_MAX_USD = 1.00)."),
):
    import difflib

    from minka.core.knowledge import extractor
    from minka.core.tools.analysis import citations

    _activate_project(project, quiet=True, required=True)
    active = getattr(config, "ACTIVE_PROJECT", None)
    try:
        draft = extractor.build_draft(config, active)
    except extractor.UnsupportedStack as exc:
        console.print(f"[red]{exc}[/red]")
        if with_model:
            console.print("[red]--with-model solo aplica a node, python y go: sin extractor aplicable no se llama al modelo (sin gasto).[/red]")
        raise typer.Exit(code=2)
    except extractor.SecretFound as exc:
        console.print(f"[red]{exc}[/red] Revisa y excluye antes de volver a correr:")
        for hit in exc.hits[:50]:
            console.print(f"  {hit}", markup=False)
        if len(exc.hits) > 50:
            console.print(f"  … y {len(exc.hits) - 50} más")
        raise typer.Exit(code=3)

    out_dir = Path(config.OUTPUT_DIR) / "knowledge_draft" / active
    if with_model:
        _knowledge_with_model(draft, active, out_dir, max_usd, yes)
    extractor.write_draft(draft, out_dir)
    console.print(draft.report, markup=False)
    console.print(f"Borrador en {out_dir} ({draft.files_scanned} archivos escaneados, 0 secretos).")

    extracted = Path(config.PROJECTS_DIR) / active / "knowledge" / "extracted"
    current = extracted / "architecture.md"
    old = current.read_text(encoding="utf-8", errors="ignore").splitlines() if current.is_file() else []
    diff = list(difflib.unified_diff(old, draft.architecture.splitlines(), "knowledge/extracted/architecture.md", "borrador", lineterm="", n=1))
    if diff:
        added = sum(1 for ln in diff if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in diff if ln.startswith("-") and not ln.startswith("---"))
        console.print(f"[dim]diff vs knowledge/extracted/architecture.md: +{added} −{removed} líneas"
                      + ("" if current.is_file() else " (no existe todavía)") + "[/dim]")
    if not apply:
        console.print("[dim]Revisa el borrador; con --apply se copia a knowledge/extracted/ (nunca sobrescribe).[/dim]")
        return

    if not yes:
        answer = console.input(f"¿Aplicar el borrador a knowledge/extracted/? {_opts('s/N')}: ").strip().lower()
        if answer not in ("s", "si", "sí", "y", "yes"):
            console.print("Sin cambios.")
            raise typer.Exit(code=0)
    written = extractor.apply_draft(draft, extracted)
    for name, target in written.items():
        note = " (ya existía: se escribió como .new)" if target.name.endswith(".new") else ""
        console.print(f"  escrito {target}{note}", markup=False)
    results = citations.check_project(config, active)
    console.print(citations.format_report(results), markup=False, soft_wrap=True)
    if citations.broken(results):
        raise typer.Exit(code=1)


@app.command(
    "init",
    help="Onboarding guiado: crea el directorio de datos, config_local.py y .env (sin sobrescribir) "
    "y pregunta REPOS y backend. Nunca imprime los valores que escribes.",
)
def init_cmd(
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Sin preguntas: solo copia las plantillas (igual que --init)."
    ),
):
    from minka.core.project_scaffold import apply_init_answers, init_data_dir

    result = init_data_dir()
    data_dir = Path(result["data_dir"])
    console.print(f"Directorio de datos: {data_dir}")
    for path in result["created"]:
        console.print(f"  [green]creado[/green]   {Path(path).name}")
    for path in result["skipped"]:
        console.print(f"  [yellow]ya existe[/yellow] {Path(path).name} (no se toca)")
    if yes or not result["created"]:
        if not result["created"]:
            console.print("[dim]Nada que preguntar: edita config_local.py y .env a mano.[/dim]")
        console.print("[dim]Siguiente: `minka doctor`.[/dim]")
        return

    console.print("\n[bold]Repos del proyecto[/bold] (alias y ruta absoluta; Enter en el alias para terminar)")
    repos: dict[str, str] = {}
    while True:
        alias = console.input("  alias: ").strip()
        if not alias:
            break
        path = console.input(f"  ruta de {alias}: ").strip()
        if not path:
            continue
        repos[alias] = path
        if not Path(path).expanduser().is_dir():
            console.print("  [yellow]aviso:[/yellow] esa ruta no existe todavía; se guarda igual.")
    backend = console.input(f"\n[bold]Backend[/bold] {_opts('bedrock/anthropic')} (Enter = bedrock): ").strip().lower() or "bedrock"
    if backend not in ("bedrock", "anthropic"):
        backend = "bedrock"
    profile = ""
    if backend == "bedrock":
        profile = console.input("Perfil AWS SSO (Enter = bedrock): ").strip() or "bedrock"
    touched = apply_init_answers(data_dir, repos, backend, profile, result["created"])
    console.print(
        f"\n{len(repos)} repo(s) y backend {backend} guardados en {len(touched)} archivo(s)."
    )
    if backend == "anthropic":
        console.print("[dim]Completa ANTHROPIC_API_KEY en .env (no se pide aquí).[/dim]")
    console.print("[dim]Siguiente: `minka doctor` y luego `minka --new-project <nombre>`.[/dim]")


@app.command(
    "new",
    help="Crea un proyecto nuevo (igual que --new-project): pregunta repos, STACK y COMPLIANCE, corre el "
    "doctor y sale. Con --repo/--stack/--yes no pregunta.",
)
def new_cmd(
    name: str = typer.Argument(None, help="Nombre del proyecto en kebab-case (si falta, se pregunta)."),
    stack: str = typer.Option(None, "--stack", help="go | python | node (default: detectado en los repos)."),
    repo: list[str] = typer.Option(None, "--repo", help="alias=ruta del repo (repetible). La ruta debe existir."),
    compliance: list[str] = typer.Option(None, "--compliance", help="Cumplimiento opcional, p. ej. pci (repetible)."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Sin preguntas; usa flags y defaults."),
    rag: bool = typer.Option(None, "--rag/--no-rag", help="Activa la búsqueda semántica (RAG_ENABLED). Default: sí."),
):
    _print_banner()
    _new_project_flow(
        name=(name or "").strip(),
        stack=stack,
        repo_flags=repo or [],
        compliance_flags=compliance or [],
        yes=yes,
        rag=rag,
    )


@app.command("doctor", help="Diagnóstico local del entorno: Python, uv, sesión, REPOS, chromadb, proyecto.")
def doctor_cmd(
    project: str = typer.Option(None, "--project", help="Proyecto a verificar (default: el activo)."),
    limpiar: bool = typer.Option(False, "--limpiar", help="Borra output/state/current_run.json si lleva más de 1 día (único borrado del doctor)."),
    privado: bool = typer.Option(False, "--privado", help="Informe de privacidad: modo, retención y qué de knowledge/team/ hay indexado (solo rutas)."),
    reparar_permisos: bool = typer.Option(False, "--reparar-permisos", help="Aplica 0700/0600 a output/, projects/*/evals y .chromadb y lista lo cambiado."),
    post_instalacion: bool = typer.Option(False, "--post-instalacion", help="Tras instalar: versión, commit, requested_revision, chequeos y tabla resumen."),
):
    from minka._app import version_text
    from minka.core import doctor

    # --project > cwd > DEFAULT_PROJECT; sin ninguno el doctor igual corre y lo marca en ✗.
    _activate_project(project, quiet=True, required=False)
    if reparar_permisos:
        changed = doctor.repair_permissions(config)
        console.print(
            "doctor --reparar-permisos: " + (f"{len(changed)} ruta(s) corregida(s)" if changed else "nada que corregir"),
            markup=False,
        )
        for line in changed:
            console.print(f"  {line}", markup=False, highlight=False)
    if limpiar:
        console.print(
            "doctor --limpiar: current_run.json huérfano borrado" if doctor.clean_orphan_state(config)
            else "doctor --limpiar: nada que borrar (sin current_run.json de más de 1 día)",
            markup=False,
        )
    if privado:
        console.print("\n".join(doctor.private_report(config)), markup=False, highlight=False)
        return
    checks = doctor.run_checks(config)
    if post_instalacion:
        console.print(version_text(), markup=False, highlight=False)
        console.print("", markup=False)
    console.print(doctor.format_report(checks), markup=False, highlight=False)
    if post_instalacion:
        console.print("", markup=False)
        console.print(doctor.post_install_summary(checks), markup=False, highlight=False)
    if doctor.has_critical_failure(checks):
        raise typer.Exit(code=1)


@app.command(
    "verificar",
    help="go build ./... y go vet ./... sobre una foto de cada repo de REPOS (git stash create o HEAD) en un "
    "worktree temporal, sin red y sin go test. Exit 1 si algún repo falla; 2 si no se verificó ninguno.",
)
def verificar_cmd(
    repo: str = typer.Argument(None, help="Alias de REPOS a verificar (default: todos)."),
    project: str = typer.Option(None, "--project", help="Proyecto (default: el activo / DEFAULT_PROJECT)."),
    repo_opt: str = typer.Option(None, "--repo", help="Igual que el argumento: un solo alias de REPOS."),
):
    from minka.core import verify
    from minka.core.tools.analysis.citations import RepoIndex

    _activate_project(project, quiet=True, required=False)
    roots = RepoIndex(getattr(config, "REPOS", {}) or {}).roots
    if not roots:
        console.print("[red]REPOS no tiene rutas válidas: nada que verificar.[/red]")
        raise typer.Exit(code=2)
    only = repo or repo_opt
    if only and only not in roots:
        console.print(f"verificar: alias desconocido {only!r}; REPOS: {', '.join(sorted(roots))}", markup=False)
        raise typer.Exit(code=2)
    console.print(
        f"verificar: {'1 repo' if only else f'{len(roots)} repos'} · go build + go vet sobre una foto "
        f"(stash create o HEAD), tope {verify.TIMEOUT_SECONDS} s por repo; archivos sin seguimiento fuera",
        markup=False, highlight=False, style="dim",
    )
    results = verify.verify(
        roots, only=only,
        on_result=lambda r: console.print(verify.format_result(r), markup=False, highlight=False, soft_wrap=True),
    )
    code = verify.exit_code(results)
    if code:
        raise typer.Exit(code=code)


def cli() -> None:
    """Punto de entrada del ejecutable `minka`: todo lo que el proceso cree nace 0600/0700 aunque el umask
    del shell sea 022 (los helpers de metrics ya lo garantizan archivo a archivo; esto es la red de seguridad)."""
    os.umask(0o077)
    app()


if __name__ == "__main__":
    cli()

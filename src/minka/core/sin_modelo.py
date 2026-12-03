"""Comandos del REPL a coste cero (0.2.28): /buscar, /grep y /leer exponen las herramientas locales de
solo lectura que usa el agente, sin llamar al modelo. Replican los guards de `BaseAgent._execute_tools`
(resolve_repo_paths con is_excluded, security.redact) y además redactan para pantalla y recortan la
salida. Nunca lanzan: todo error vuelve como texto "ERROR: …". No pasan por budget ni suman turnos."""

from __future__ import annotations

import importlib.util
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

from minka.core import security, trace_log
from minka.core.tools.registry import ToolRegistry, resolve_repo_paths

COMMANDS = ("/buscar", "/grep", "/leer")
LABEL = "sin modelo · $0.00 · sin verificar"
MAX_LINES = 60
MAX_CHARS = 4000
TRUNCATED = "… (recortado)"
USAGE = {
    "/buscar": "Uso: /buscar <texto> — búsqueda semántica sobre el código y el knowledge indexados.",
    "/grep": "Uso: /grep <patrón> [repo] — regex sobre los archivos del stack en un repo o en todos.",
    "/leer": "Uso: /leer repo/ruta[:ini-fin] — contenido de un archivo (opcionalmente un rango de líneas).",
}
SEARCH_HINT = "Prueba /grep <patrón> [repo], que no necesita índice."
NO_RELEVANT = "sin resultados relevantes"
MIN_RELEVANCE = 0.30  # /buscar descarta resultados por debajo
SKIP_TITLE = "Auto-guardado por inactividad"  # entradas automáticas del session_log: ruido
_COLLECTIONS = ("codebase", "knowledge_docs")
_RANGE_RE = re.compile(r"^(.*?):(\d+)(?:-(\d+))?$")


@dataclass
class LocalResult:
    command: str
    text: str
    lines: int = 0
    chars: int = 0
    truncated: bool = False
    is_error: bool = False
    ms: int = 0


def is_local_command(line: str) -> bool:
    return (line or "").strip().split(maxsplit=1)[0].lower() in COMMANDS if (line or "").strip() else False


def run(line: str, cfg) -> LocalResult:
    """Ejecuta un comando local y devuelve texto ya redactado y recortado; nunca lanza."""
    started = perf_counter()
    parts = (line or "").strip().split(maxsplit=1)
    command = parts[0].lower() if parts else ""
    arg = parts[1].strip() if len(parts) > 1 else ""
    try:
        if command not in COMMANDS:
            raw = f"ERROR: comando local desconocido: {command}"
        elif not arg:
            raw = USAGE[command]
        elif command == "/buscar":
            raw = _buscar(arg, cfg)
        elif command == "/grep":
            raw = _grep(arg, cfg)
        else:
            raw = _leer(arg, cfg)
    except Exception as exc:  # noqa: BLE001 — a coste cero nunca se rompe el REPL
        raw = f"ERROR: {type(exc).__name__}: {exc}"
    text, _ = security.redact(str(raw))
    text, _ = security.redact_for_screen(text)
    result = _fit(command, text, started)
    _trace(result, arg, cfg)
    return result


# -- comandos -----------------------------------------------------------------------------------


def _buscar(query: str, cfg) -> str:
    if not getattr(cfg, "RAG_ENABLED", False):
        return f"Búsqueda semántica apagada (RAG_ENABLED=False). {SEARCH_HINT}"
    if importlib.util.find_spec("chromadb") is None:
        return f"Búsqueda semántica no disponible: chromadb no está instalado (extra [rag]). {SEARCH_HINT}"
    tool = ToolRegistry.get("semantic_search")
    repos = dict(getattr(cfg, "REPOS", {}) or {})
    out: list[str] = []
    shown = 0
    for collection in _COLLECTIONS:
        try:
            items = tool(query=query, n_results=10, collection=collection)
        except Exception as exc:  # noqa: BLE001 — chromadb ausente, índice corrupto, etc.
            out.append(f"{collection}: no disponible ({type(exc).__name__}: {exc})")
            continue
        if items and isinstance(items[0], dict) and items[0].get("error"):
            out.append(f"{collection}: {items[0]['error']}")
            continue
        kept = [it for it in items or [] if _relevant(it)]
        if not kept:
            out.append(f"{collection}: {NO_RELEVANT}")
            continue
        shown += len(kept)
        out.append(f"{collection}: {len(kept)} resultado(s)")
        for it in kept:
            where = _short_path(it.get("file") or it.get("source") or "?", repos)
            if it.get("start_line"):
                where = f"{where}:{it['start_line']}"
            name = it.get("name") or ""
            origin = it.get("repo") or ""
            rel = it.get("relevance")
            tail = " · ".join(p for p in (name, origin, f"rel {rel}" if rel is not None else "") if p)
            out.append(f"  {where}  {tail}".rstrip())
    if not shown:
        out.append(SEARCH_HINT)
    return "\n".join(out)


def _relevant(item: dict) -> bool:
    """Fuera: relevancia por debajo de MIN_RELEVANCE y las entradas automáticas del session_log."""
    rel = item.get("relevance")
    if rel is not None and float(rel) < MIN_RELEVANCE:
        return False
    title = str(item.get("name") or item.get("section") or "")
    return SKIP_TITLE.lower() not in title.lower()


def _short_path(file: str, repos: dict) -> str:
    """Ruta absoluta del índice → `alias/ruta` según REPOS (ruta tal cual o resuelta) o `knowledge/...`;
    si no encaja en nada, la ruta tal cual."""
    path = Path(file)
    candidates = {path}
    try:
        candidates.add(path.resolve())
    except OSError:
        pass
    for alias, root in repos.items():
        if not root:
            continue
        base = Path(root).expanduser()
        roots = {base}
        try:
            roots.add(base.resolve())
        except OSError:
            pass
        for cand in candidates:
            for r in roots:
                if cand.is_relative_to(r):
                    rel = cand.relative_to(r).as_posix()
                    return f"{alias}/{rel}" if rel != "." else alias
    parts = path.parts
    if "knowledge" in parts:
        return "/".join(parts[parts.index("knowledge"):])
    return file


def _grep(arg: str, cfg) -> str:
    repos = dict(getattr(cfg, "REPOS", {}) or {})
    if not repos:
        return "ERROR: no hay REPOS configurados; define REPOS en config_local.py."
    pattern, _, repo = arg.rpartition(" ")
    if pattern and repo in repos:
        targets = {repo: repo}
    else:
        pattern, targets = arg, {alias: alias for alias in repos}
    tool = ToolRegistry.get("grep_code")
    chunks: list[str] = []
    for alias, path in targets.items():
        kwargs, err = resolve_repo_paths("grep_code", {"pattern": pattern, "path": path}, repos)
        out = err or str(tool(**kwargs)).replace(f"{kwargs['path']}/", f"{alias}/")  # ruta real → alias
        chunks.append(f"## {alias}\n{out}" if len(targets) > 1 else str(out))
    return "\n".join(chunks)


def _leer(arg: str, cfg) -> str:
    repos = dict(getattr(cfg, "REPOS", {}) or {})
    path, start, end = arg, 1, 0
    m = _RANGE_RE.match(arg)
    if m and not arg.endswith(":"):
        path, start = m.group(1), int(m.group(2))
        end = int(m.group(3)) if m.group(3) else start
    kwargs, err = resolve_repo_paths("read_file", {"path": path, "start_line": start, "end_line": end}, repos)
    if err:
        return err
    return str(ToolRegistry.get("read_file")(**kwargs))


# -- salida y registro --------------------------------------------------------------------------


def _fit(command: str, text: str, started: float) -> LocalResult:
    lines = text.splitlines()
    truncated = False
    if len(lines) > MAX_LINES:
        lines, truncated = lines[:MAX_LINES], True
    text = "\n".join(lines)
    if len(text) > MAX_CHARS:
        text, truncated = text[:MAX_CHARS].rstrip(), True
    if truncated:
        text = f"{text}\n{TRUNCATED}"
    return LocalResult(
        command=command, text=text, lines=text.count("\n") + 1 if text else 0, chars=len(text),
        truncated=truncated, is_error=text.startswith("ERROR:"), ms=int((perf_counter() - started) * 1000),
    )


def _trace(result: LocalResult, arg: str, cfg) -> None:
    """Un evento `tool` (agente `repl`) en una traza local si TRACE_ENABLED. En modo privado los argumentos
    van solo como longitud; `trace_log._clean` además redacta y acota lo que sí viaja. Best-effort."""
    try:
        trace = trace_log.open_run(cfg, f"local-{secrets.token_hex(6)}")
        if trace is None:
            return
        private = bool(getattr(cfg, "PRIVATE_MODE", False))
        trace.event(
            "tool", agent="repl", name=result.command.lstrip("/"),
            args={"chars": len(arg)} if private else {"arg": arg},
            result_chars=result.chars, result_lines=result.lines, is_error=result.is_error,
            blocked=False, truncated=result.truncated, ms=result.ms,
        )
    except Exception:  # noqa: BLE001
        return

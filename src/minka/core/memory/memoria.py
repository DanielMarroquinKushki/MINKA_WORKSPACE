"""memoria — memoria con cuarentena: minka PROPONE entradas y una persona las aprueba.

Minka nunca escribe sola en knowledge/team/ ni en el session_log. Al cerrar el REPL (o con
`minka memoria proponer`) se generan hasta MEMORIA_MAX_PROPUESTAS candidatas a partir de los turnos
útiles de la sesión: líneas con cita `archivo:línea` cuyas citas pasan `citation_check` hoy, sin marcas
del verificador ("⚠ sin respaldo", "⚠ sin fuente", "⚠ no existe", "(inferido…"), con ruta completa de repo
(`repo/ruta:línea`), de turnos sin "declarado sin leer" ni conclusión negativa o fuera de alcance (no útil,
ausencias dichas, NEGATIVE_RE), y que no hablen del propio buscador (SELF_SEARCH_RE). Nunca se guarda el
pedido del usuario: solo afirmaciones con cita.

Cuarentena: <PROJECTS_DIR>/<proyecto>/memoria/pendientes/<id>.json (0600 en carpeta 0700), con id,
fecha, texto, citas y estado; MEMORIA_KEEP_DAYS (30) en pendientes; las rechazadas se borran. Con
MINKA_PRIVATE=1 no se generan; una propuesta con hallazgos de security.scan_text se descarta.

`minka memoria revisar` pide a/r/e/s por propuesta; aprobar inserta en el session_log del proyecto una
entrada `## <fecha> — Memoria aprobada por <usuario>` (más reciente arriba, formato del equipo). Es el
único archivo de knowledge/team/ que se toca, y solo con aprobación humana.
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from minka.core import metrics, security
from minka.core.orchestrator import citation_check
from minka.core.orchestrator.claim_check import _MARKS_RE, strip_marks
from minka.core.tools.analysis import citations as cit
from minka.core.tools.git.branches import ABSENCE_RE

DEFAULT_MAX = 5
DEFAULT_KEEP_DAYS = 30
MAX_TEXT_CHARS = 400
ESTADO_PENDIENTE = "pendiente"
APPROVED_TITLE = "Memoria aprobada por {user}"
_ENTRY_RE = re.compile(r"^## \d{4}-\d{2}-\d{2}\b")
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s")
_DISCARD_MARKS = ("⚠", "(inferido", "(solo knowledge", "(depende de runtime", "declarado sin leer")
# Conclusión negativa o fuera de alcance del TURNO (lista cerrada, probada): además de las señales
# estructuradas (turno no útil, ausencias dichas en claims), estas frases descartan el turno entero.
NEGATIVE_RE = re.compile(
    ABSENCE_RE.pattern + r"|\bsin evidencia\b|\b0 hallazgos\b|\bfuera de(?:l)? alcance\b|\bno se encontr\w*\b"
    r"|\bno encontr\w*\b|\bning[uú]n[ao]?\b",
    re.IGNORECASE,
)
# Afirmaciones sobre el propio buscador (lista cerrada, probada): no son hechos del código.
SELF_SEARCH_RE = re.compile(
    r"\b(?:relevancia|ruido|top[- ]?k|ranking|re-?rank\w*|semantic_search|b[úu]squeda sem[áa]ntica|"
    r"[íi]ndice (?:vectorial|rag|sem[áa]ntico)|embeddings?|chroma\w*)\b",
    re.IGNORECASE,
)


@dataclass
class Propuesta:
    id: str
    fecha: str  # ISO, día de creación
    proyecto: str
    texto: str  # afirmación con cita, sin marcas; nunca el pedido del usuario
    citas: list[str] = field(default_factory=list)
    estado: str = ESTADO_PENDIENTE
    origen: str = "sesión"


# -- rutas y configuración -------------------------------------------------------------------------


def pending_dir(cfg, project: str) -> Path:
    return Path(cfg.PROJECTS_DIR) / project / "memoria" / "pendientes"


def session_log_path(cfg, project: str) -> Path:
    return Path(cfg.PROJECTS_DIR) / project / "knowledge" / "team" / "session_log.md"


def max_proposals(cfg) -> int:
    return max(0, int(getattr(cfg, "MEMORIA_MAX_PROPUESTAS", DEFAULT_MAX) or 0))


def keep_days(cfg) -> int:
    return int(getattr(cfg, "MEMORIA_KEEP_DAYS", DEFAULT_KEEP_DAYS) or DEFAULT_KEEP_DAYS)


def enabled(cfg) -> bool:
    """Apagada en modo privado o con MEMORIA_ENABLED=False."""
    if getattr(cfg, "PRIVATE_MODE", False):
        return False
    return bool(getattr(cfg, "MEMORIA_ENABLED", True))


def reviewer() -> str:
    return os.environ.get("MINKA_USER") or getpass.getuser()


# -- candidatas ------------------------------------------------------------------------------------


def negative_turn(turn) -> bool:
    """Turno con conclusión negativa o fuera de alcance: no útil (router.is_useful_result), ausencias dichas
    en sus señales estructuradas (claims["absences_said"]) o una frase de NEGATIVE_RE en el resultado."""
    if not getattr(turn, "useful", True):
        return True
    claims = getattr(turn, "claims", None) or {}
    if int(claims.get("absences_said") or 0) > 0:
        return True
    # Sin las marcas del verificador: "⚠ no existe" sobre una cita no es una conclusión del turno.
    return NEGATIVE_RE.search(strip_marks(getattr(turn, "result", "") or "")) is not None


def full_repo_path(cited: str, index: cit.RepoIndex | None) -> bool:
    """`repo/ruta:línea`: la ruta empieza por un alias de REPOS o por el nombre de la carpeta del repo y
    tiene al menos un componente más."""
    if index is None or index.empty:
        return False
    parts = cited.split("/")
    if len(parts) < 2:
        return False
    heads = set(index.roots) | {root.name for root in index.roots.values()}
    return parts[0] in heads


def _clean_line(line: str) -> str:
    line = re.sub(r"^\s*[-*•]\s+", "", line.strip())
    return strip_marks(line).strip()


def candidate_lines(result: str, index: cit.RepoIndex | None) -> list[tuple[str, list[str]]]:
    """(texto limpio, citas) de las líneas del resultado que valen como memoria: con cita archivo:línea,
    sin marcas del verificador, sin encabezados ni bloques de código, y con TODAS sus citas ok hoy."""
    out: list[tuple[str, list[str]]] = []
    in_fence = False
    for raw in (result or "").splitlines():
        if raw.strip().startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence or _HEADING_RE.match(raw) or not raw.strip():
            continue
        if any(m in raw for m in _DISCARD_MARKS) or _MARKS_RE.search(raw):
            continue
        if SELF_SEARCH_RE.search(raw):
            continue
        cites = [m.group(0) for m in cit.CITATION_RE.finditer(raw) if m.group(2)]
        if not cites:
            continue
        if not all(full_repo_path(m.group(1), index) for m in cit.CITATION_RE.finditer(raw) if m.group(2)):
            continue  # sin ruta completa de repo no se propone
        if index is not None and not index.empty:
            checked = citation_check.verify(raw, index)
            if checked.missing or checked.symbol_far or checked.symbol_absent or checked.total != checked.ok:
                continue
        elif index is None or index.empty:
            continue  # sin repos no hay verificación posible: no se propone
        text = _clean_line(raw)
        if not text or len(text) > MAX_TEXT_CHARS:
            continue
        out.append((text, cites))
    return out


def _proposal_id(project: str, text: str, day: str) -> str:
    digest = hashlib.sha256(f"{project}\n{text}".encode("utf-8")).hexdigest()[:10]
    return f"{day}-{digest}"


def propose_from_turns(cfg, project: str, turns, index: cit.RepoIndex | None, today: date | None = None) -> list[Propuesta]:
    """Genera y guarda hasta MEMORIA_MAX_PROPUESTAS propuestas a partir de los turnos de la sesión.
    `turns`: objetos con .result, .useful, .agents y (opcional) .claims. Devuelve las guardadas."""
    if not project or not enabled(cfg):
        return []
    limit = max_proposals(cfg)
    if limit <= 0:
        return []
    day = (today or date.today()).isoformat()
    folder = pending_dir(cfg, project)
    existing = {p.id for p in list_pending(cfg, project)}
    saved: list[Propuesta] = []
    seen_text: set[str] = set()
    for turn in turns:
        if not getattr(turn, "agents", None) or negative_turn(turn):
            continue  # conclusión negativa o fuera de alcance: nada de ese turno entra
        claims = getattr(turn, "claims", None) or {}
        if int(claims.get("unread") or 0) > 0:
            continue  # "declarado sin leer" en ese paso: nada de ese turno entra
        for text, cites in candidate_lines(getattr(turn, "result", "") or "", index):
            if len(saved) >= limit:
                break
            if text in seen_text:
                continue
            seen_text.add(text)
            if security.scan_text(text, f"memoria/{project}"):
                continue  # cualquier hallazgo del escaneo descarta la propuesta
            pid = _proposal_id(project, text, day)
            if pid in existing:
                continue
            prop = Propuesta(id=pid, fecha=day, proyecto=project, texto=text, citas=cites)
            metrics.mkdir_private(folder)
            metrics.write_private(folder / f"{pid}.json", json.dumps(asdict(prop), ensure_ascii=False, indent=2) + "\n")
            saved.append(prop)
            existing.add(pid)
        if len(saved) >= limit:
            break
    return saved


# -- cuarentena ------------------------------------------------------------------------------------


def list_pending(cfg, project: str, today: date | None = None) -> list[Propuesta]:
    """Pendientes vigentes (aplica la retención: lo que pasa de MEMORIA_KEEP_DAYS se borra)."""
    folder = pending_dir(cfg, project)
    if not folder.is_dir():
        return []
    cutoff = (today or date.today()) - timedelta(days=keep_days(cfg))
    out: list[Propuesta] = []
    for p in sorted(folder.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            prop = Propuesta(**{k: data.get(k) for k in Propuesta.__dataclass_fields__ if k in data})
            if date.fromisoformat(prop.fecha) < cutoff:
                p.unlink()
                continue
            out.append(prop)
        except (OSError, ValueError, TypeError):
            continue
    out.sort(key=lambda p: (p.fecha, p.texto))
    return out


def discard(cfg, project: str, proposal_id: str) -> bool:
    """Rechazar = borrar."""
    p = pending_dir(cfg, project) / f"{proposal_id}.json"
    if not p.is_file():
        return False
    p.unlink()
    return True


def discard_all(cfg, project: str) -> int:
    n = 0
    for prop in list_pending(cfg, project):
        n += int(discard(cfg, project, prop.id))
    return n


def approve(cfg, project: str, proposal_id: str, text: str | None = None, user: str | None = None, today: date | None = None) -> Path:
    """Escribe la propuesta (o el texto editado) en el session_log del proyecto bajo la entrada del día
    `## <fecha> — Memoria aprobada por <usuario>` (más reciente arriba) y la retira de pendientes.
    Único archivo de knowledge/team/ que se toca; siempre tras la decisión humana."""
    folder = pending_dir(cfg, project)
    path = folder / f"{proposal_id}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    final_text = strip_marks(text if text is not None else data["texto"]).strip()
    if not final_text:
        raise ValueError("texto vacío")
    if security.scan_text(final_text, f"memoria/{project}"):
        raise ValueError("el texto tiene hallazgos del escaneo de secretos")
    log = session_log_path(cfg, project)
    day = (today or date.today()).isoformat()
    title = f"## {day} — {APPROVED_TITLE.format(user=user or reviewer())}"
    stamp = datetime.now(timezone.utc).astimezone().strftime("%H:%M")
    bullet = f"- {final_text} _(aprobada {stamp})_"
    lines = log.read_text(encoding="utf-8").splitlines() if log.is_file() else []
    if title in lines:
        i = lines.index(title)
        j = i + 1
        while j < len(lines) and not _ENTRY_RE.match(lines[j]):
            j += 1
        while j > i + 1 and not lines[j - 1].strip():
            j -= 1
        lines[j:j] = [bullet]
    else:
        block = [title, "", bullet, ""]
        first = next((k for k, ln in enumerate(lines) if _ENTRY_RE.match(ln)), None)
        if first is None:
            lines = lines + ([""] if lines and lines[-1].strip() else []) + block
        else:
            lines[first:first] = block
    metrics.mkdir_private(log.parent)
    metrics.write_private(log, "\n".join(lines).rstrip("\n") + "\n")
    path.unlink()
    return log


def format_proposal(prop: Propuesta, n: int | None = None, total: int | None = None) -> str:
    head = f"[{n}/{total}] " if n is not None and total is not None else ""
    return f"{head}{prop.id} · {prop.fecha}\n  {prop.texto}\n  citas: {', '.join(prop.citas) or '—'}"

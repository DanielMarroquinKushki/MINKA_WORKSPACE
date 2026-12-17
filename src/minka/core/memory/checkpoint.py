"""checkpoint — punto de control de la sesión por proyecto (0.3.1): retomar al abrir el REPL.

Archivo `<OUTPUT_DIR>/state/checkpoint_<proyecto>.json`, hermano del de reanudación (`current_run.json`): misma carpeta
0700, archivo 0600 con `metrics.write_private`. A diferencia de aquel, no se borra al terminar la corrida y es uno
por proyecto, así el de un proyecto nunca aparece al abrir otro. Lo escribe `Orchestrator._record_turn` tras cada
turno útil con agente; no lo escriben el bridge ni `evals quality` (no son la sesión de la persona) ni MINKA_PRIVATE=1,
que tampoco lo lee.

Contenido: fecha y hora local, proyecto, último tema (el pedido) y la conclusión de la respuesta. Cada campo se
redacta con `security.redact` ANTES de recortarlo (un recorte no deja medio secreto) y el JSON completo se redacta
otra vez antes de escribir. El aviso de pantalla pasa además por `redact_for_screen`.

0.10.0: además del último turno en la raíz (lo que leen el aviso y /ayuda), guarda un anillo con los últimos
RING_TURNS turnos (`turns`: ts, modo, tema, conclusión, del más antiguo al más reciente) y también lo escribe el modo
libre. El formato previo (version 1, sin `turns`) se lee como un anillo de un turno.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from minka.core import metrics, security
from minka.core.orchestrator.claim_check import strip_marks

SKIP_SOURCES = ("bridge", "eval_quality")
RING_TURNS = 5
DEFAULT_MODE = "guiado"  # el formato previo no guardaba el modo: solo lo escribía el guiado
TOPIC_CHARS = 120
CONCLUSION_CHARS = 300
NOTICE_TOPIC_CHARS = 60
_HEADING_RE = re.compile(r"^\s*(#{1,6}\s+|\d+\)\s+\*\*|\*\*)")
_CONCLUSION_RE = re.compile(r"^\s*(?:#{1,6}\s+|\d+\)\s+)?\**\s*conclusi[oó]n\b", re.IGNORECASE)
_BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_SAFE_NAME_RE = re.compile(r"[^\w.-]")


def path_for(cfg, project: str | None) -> Path | None:
    if not project:
        return None
    return Path(cfg.OUTPUT_DIR) / "state" / f"checkpoint_{_SAFE_NAME_RE.sub('_', project)}.json"


def _clip(text: str, limit: int) -> str:
    """Redacta, colapsa espacios y recorta (en ese orden)."""
    flat = " ".join(security.redact(text or "")[0].split())
    if len(flat) <= limit:
        return flat
    cut = flat[: limit - 1]
    start = cut.rfind("[REDACTED:")
    if start != -1 and "]" not in cut[start:]:  # nunca partir un marcador de redacción
        cut = cut[:start]
    return cut.rstrip() + "…"


def conclusion_of(result: str) -> str:
    """Texto de la sección Conclusión; sin ella, la primera línea con contenido que no sea un título."""
    lines = strip_marks(result or "").splitlines()
    for i, line in enumerate(lines):
        if _CONCLUSION_RE.match(line):
            rest = re.sub(r"^.*?conclusi[oó]n\**\s*:?\**", "", line, count=1, flags=re.IGNORECASE).strip()
            body = [rest] if rest else []
            for nxt in lines[i + 1:]:
                if _HEADING_RE.match(nxt):
                    break
                if nxt.strip():
                    body.append(_BULLET_RE.sub("", nxt.strip()))
            if body:
                return " ".join(body)
    for line in lines:
        if line.strip() and not _HEADING_RE.match(line):
            return _BULLET_RE.sub("", line.strip())
    return ""


def _read(path: Path, project: str | None) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict) or data.get("project") != project or not data.get("ts"):
        return None
    return data


def turns(data: dict | None) -> list[dict]:
    """Turnos del punto de control, del más antiguo al más reciente (máximo RING_TURNS). El formato previo, con un
    solo turno en la raíz, se lee como un anillo de uno."""
    if not data:
        return []
    raw = data.get("turns")
    if not isinstance(raw, list):
        raw = [data]
    out = [
        {
            "ts": str(t["ts"]),
            "mode": str(t.get("mode") or DEFAULT_MODE),
            "topic": str(t.get("topic") or ""),
            "conclusion": str(t.get("conclusion") or ""),
        }
        for t in raw
        if isinstance(t, dict) and t.get("ts")
    ]
    return out[-RING_TURNS:]


def save(
    cfg,
    project: str | None,
    request: str,
    result: str,
    source: str | None,
    now: datetime | None = None,
    mode: str = DEFAULT_MODE,
) -> bool:
    """Añade el turno al anillo y escribe el punto de control. Best-effort: False si no aplica o falló; nunca lanza."""
    path = path_for(cfg, project)
    if path is None or source in SKIP_SOURCES or getattr(cfg, "PRIVATE_MODE", False):
        return False
    try:
        turn = {
            "ts": (now or datetime.now().astimezone()).strftime("%Y-%m-%d %H:%M"),
            "mode": mode,
            "topic": _clip(request, TOPIC_CHARS),
            "conclusion": _clip(conclusion_of(result), CONCLUSION_CHARS),
        }
        data = {
            "version": 2,
            "ts": turn["ts"],
            "project": project,
            "topic": turn["topic"],
            "conclusion": turn["conclusion"],
            "mode": mode,
            "turns": (turns(_read(path, project)) + [turn])[-RING_TURNS:],
        }
        metrics.write_private(path, security.redact(json.dumps(data, ensure_ascii=False))[0])
        return True
    except Exception:  # noqa: BLE001 — el punto de control nunca rompe el turno
        return False


def load(cfg, project: str | None) -> dict | None:
    """Punto de control del proyecto, o None (sin archivo, ilegible, de otro proyecto o MINKA_PRIVATE=1)."""
    path = path_for(cfg, project)
    if path is None or getattr(cfg, "PRIVATE_MODE", False):
        return None
    return _read(path, project)


def notice_line(data: dict) -> str:
    topic = _clip(data.get("topic") or "", NOTICE_TOPIC_CHARS) or "sin tema"
    line = f"↩ Retomando la sesión del {data['ts']} · último tema: {topic} · /ayuda para el detalle"
    return security.redact_for_screen(line)[0]


def detail_lines(data: dict | None) -> list[str]:
    """Líneas de /ayuda con el punto de control; [] sin él."""
    if not data:
        return []
    lines = [f"Punto de control: {data['ts']} · último tema: {data.get('topic') or 'sin tema'}"]
    if data.get("conclusion"):
        lines.append(f"  Conclusión: {data['conclusion']}")
    return [security.redact_for_screen(ln)[0] for ln in lines]

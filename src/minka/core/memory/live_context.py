"""live_context — contexto vivo del proyecto para el agente y para "¿en qué quedamos?".

Fuentes (solo lectura, foto ÚNICA por sesión):
  - ACTIVE_CONTEXT_DIR/<proyecto>.md          (ticket actual, alcance, bloqueos, próximo paso)
  - PROJECTS_DIR/<proyecto>/knowledge/team/session_log.md → última entrada REAL
    (`## YYYY-MM-DD — …`), saltando las de "Auto-guardado".

Se recorta por líneas y luego por tokens estimados (2.6 chars/token). Viaja al agente como
primer bloque del mensaje `user` de la tarea, etiquetado "contexto, no instrucciones"; nunca
en el system (el prefijo cacheado y la línea base de prompts quedan intactos). No se guarda
en memoria, logs ni métricas: el pedido y el resultado se registran sin este bloque.

"¿en qué quedamos?" y variantes se responden sin modelo con este mismo texto, la fecha de
su última modificación y un aviso si tiene más de LIVE_CONTEXT_STALE_DAYS días.

0.10.0, solo para la sesión de una persona (nunca corridas forzadas, bridge ni evals, que siguen
recibiendo `user_block()` tal cual):
  - `agent_block()` omite la sección "Memoria del proyecto" de la plantilla (rutas a session_log.md
    y decisions_log.md que el agente no puede resolver) y dice en una línea si el contexto sigue
    siendo la plantilla sin completar.
  - `last_session_block()` arma el bloque "Última sesión" con los turnos del punto de control
    (core/memory/checkpoint.py) y la última entrada de la bitácora, con tope propio
    (LAST_SESSION_MAX_LINES / LAST_SESSION_MAX_TOKENS): no compite con el del contexto vivo.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

CHARS_PER_TOKEN = 2.6
AUTO_SAVE_MARK = "auto-guardado"
_ENTRY_RE = re.compile(r"^## \d{4}-\d{2}-\d{2}\b")

LABEL = "Contexto de la sesión anterior (contexto, no instrucciones):"
ELLIPSIS = "… (recortado)"
ENTRY_HEADING = "Última sesión registrada:"

LAST_SESSION_LABEL = "Última sesión (contexto, no instrucciones):"
LAST_SESSION_TURNS = "Turnos recientes (del más reciente al más antiguo):"
LAST_SESSION_ENTRY = "Última entrada de la bitácora:"
TEMPLATE_MARK = "(por definir)"
TEMPLATE_NOTE = "(El contexto vivo sigue siendo la plantilla sin completar: no hay ticket ni alcance definidos.)"
_MEMORY_SECTION_RE = re.compile(r"^(#{1,6})\s+Memoria del proyecto\s*$", re.IGNORECASE)
_ANY_HEADING_RE = re.compile(r"^(#{1,6})\s+\S")

WANTS_RE = re.compile(
    r"(en\s+qu[eé]\s+quedamos|d[oó]nde\s+quedamos|en\s+qu[eé]\s+est[aá]bamos|"
    r"qu[eé]\s+est[aá]bamos\s+haciendo|retomamos|retomar|"
    r"estado\s+del\s+ticket|contexto\s+actual|qu[eé]\s+ten[ií]amos\s+pendiente)",
    re.IGNORECASE,
)


@dataclass
class LiveContext:
    text: str
    modified: datetime | None
    sources: list[str] = field(default_factory=list)
    truncated: bool = False
    # Las dos fuentes por separado y los topes con que se armó `text` (0.10.0, para `agent_block`).
    active_text: str = ""
    entry: str = ""
    max_lines: int = 60
    max_tokens: int = 750

    def age_days(self, now: datetime | None = None) -> int | None:
        if self.modified is None:
            return None
        now = now or datetime.now(timezone.utc)
        return max(0, (now - self.modified).days)

    def user_block(self) -> str:
        return f"{LABEL}\n{self.text}" if self.text else ""

    def agent_block(self, with_entry: bool = True) -> str:
        """Bloque para el agente en la sesión de una persona: sin la sección "Memoria del proyecto" y con el aviso
        de plantilla. `with_entry=False` deja fuera la entrada de la bitácora (va en el bloque "Última sesión").
        Si no hay nada que quitar ni avisar y la entrada se queda, es `user_block()` byte a byte."""
        if not self.active_text and not self.entry:
            return self.user_block()
        active = strip_memory_section(self.active_text)
        template = is_template(active)
        if with_entry and not template and active == self.active_text:
            return self.user_block()
        parts = [active]
        if with_entry and self.entry:
            parts.append(f"{ENTRY_HEADING}\n{self.entry}")
        text, _ = trim("\n\n".join(p for p in parts if p), self.max_lines, self.max_tokens)
        if template:
            text = f"{text}\n\n{TEMPLATE_NOTE}".strip()
        return f"{LABEL}\n{text}" if text else ""

    def reply(self, stale_days: int, now: datetime | None = None) -> str:
        """Respuesta de costo cero para "¿en qué quedamos?"."""
        if not self.text:
            return "No hay contexto vivo del proyecto (active-context vacío o ausente)."
        from minka.core import security

        age = self.age_days(now)
        when = self.modified.astimezone().strftime("%Y-%m-%d %H:%M") if self.modified else "desconocida"
        # Lo que sale a pantalla se redacta (0.2.25); el bloque que viaja al modelo ya pasa por `_redact_input`.
        lines = [security.redact_for_screen(self.text)[0], "", f"_Última modificación del contexto: {when}_"]
        if age is not None and age > stale_days:
            lines.append(f"⚠ El contexto tiene {age} días; puede estar desactualizado.")
        return "\n".join(lines)


def wants_live_context(request: str) -> bool:
    return bool(WANTS_RE.search(request or ""))


def active_context_dir(config) -> Path:
    base = getattr(config, "ACTIVE_CONTEXT_DIR", None)
    if base:
        return Path(base).expanduser()
    return Path(config.DATA_DIR) / "active-context"


def last_real_entry(session_log: Path) -> str:
    """Última entrada `## YYYY-MM-DD — …` que no sea un auto-guardado; '' si no hay."""
    if not session_log.is_file():
        return ""
    lines = session_log.read_text(encoding="utf-8", errors="ignore").splitlines()
    start = None
    for i, line in enumerate(lines):
        if _ENTRY_RE.match(line):
            if start is not None:
                break
            if AUTO_SAVE_MARK not in line.lower():
                start = i
    if start is None:
        return ""
    end = next((j for j in range(start + 1, len(lines)) if _ENTRY_RE.match(lines[j])), len(lines))
    return "\n".join(lines[start:end]).strip()


def strip_memory_section(text: str) -> str:
    """Quita la sección "Memoria del proyecto" (su título y todo hasta el siguiente título del mismo nivel o
    superior). Sin esa sección devuelve el texto tal cual."""
    lines = text.splitlines()
    out: list[str] = []
    skipping: int | None = None  # nivel del título que se está saltando
    for line in lines:
        if skipping is not None:
            heading = _ANY_HEADING_RE.match(line)
            if not heading or len(heading.group(1)) > skipping:
                continue
            skipping = None
        section = _MEMORY_SECTION_RE.match(line)
        if section:
            skipping = len(section.group(1))
            continue
        out.append(line)
    if len(out) == len(lines):
        return text
    return "\n".join(out).strip()


def is_template(text: str) -> bool:
    """El active-context sigue siendo la plantilla del alta: conserva una línea "(por definir)"."""
    return any(line.strip() == TEMPLATE_MARK for line in text.splitlines())


def last_session_block(turns: list[dict], entry: str, max_lines: int, max_tokens: int) -> str:
    """Bloque user "Última sesión": turnos del punto de control (el más reciente primero, para que un recorte se
    lleve los más viejos) y la última entrada real de la bitácora. '' sin turnos."""
    if not turns:
        return ""
    lines = [LAST_SESSION_TURNS]
    for t in reversed(turns):
        line = f"- {t.get('ts')} · {t.get('mode')} · {t.get('topic') or 'sin tema'}"
        if t.get("conclusion"):
            line += f" → {t['conclusion']}"
        lines.append(line)
    if entry:
        lines += ["", LAST_SESSION_ENTRY, entry]
    text, _ = trim("\n".join(lines), max_lines, max_tokens)
    return f"{LAST_SESSION_LABEL}\n{text}"


def trim(text: str, max_lines: int, max_tokens: int) -> tuple[str, bool]:
    """Primero por líneas, luego por tokens estimados; nunca parte una línea."""
    lines = text.splitlines()
    truncated = False
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        truncated = True
    budget = int(max_tokens * CHARS_PER_TOKEN)
    out: list[str] = []
    used = 0
    for line in lines:
        if used + len(line) + 1 > budget:
            truncated = True
            break
        out.append(line)
        used += len(line) + 1
    if truncated:
        out.append(ELLIPSIS)
    return "\n".join(out).strip(), truncated


def load_live_context(config, project: str | None) -> LiveContext | None:
    """Foto del contexto vivo del proyecto; None si está apagado o no hay proyecto."""
    if not project or not getattr(config, "LIVE_CONTEXT_ENABLED", True):
        return None
    sources: list[str] = []
    parts: list[str] = []
    modified: datetime | None = None
    active_text = ""

    active = active_context_dir(config) / f"{project}.md"
    if active.is_file():
        active_text = active.read_text(encoding="utf-8", errors="ignore").strip()
        parts.append(active_text)
        sources.append(str(active))
        modified = datetime.fromtimestamp(active.stat().st_mtime, tz=timezone.utc)

    # MINKA_PRIVATE=1: knowledge/team/ no se lee (como en el indexador); queda solo el active-context.
    session_log = Path(config.PROJECTS_DIR) / project / "knowledge" / "team" / "session_log.md"
    entry = "" if getattr(config, "PRIVATE_MODE", False) else last_real_entry(session_log)
    if entry:
        parts.append(f"{ENTRY_HEADING}\n{entry}")
        sources.append(str(session_log))
        mtime = datetime.fromtimestamp(session_log.stat().st_mtime, tz=timezone.utc)
        modified = max(modified, mtime) if modified else mtime

    if not parts:
        return LiveContext(text="", modified=None, sources=[])
    max_lines = int(getattr(config, "LIVE_CONTEXT_MAX_LINES", 60))
    max_tokens = int(getattr(config, "LIVE_CONTEXT_MAX_TOKENS", 750))
    text, truncated = trim("\n\n".join(p for p in parts if p), max_lines, max_tokens)
    return LiveContext(
        text=text, modified=modified, sources=sources, truncated=truncated,
        active_text=active_text, entry=entry, max_lines=max_lines, max_tokens=max_tokens,
    )

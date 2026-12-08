"""persona — preferencias del usuario (0.3.0): tono, profundidad, idioma y riesgo.

Archivo GLOBAL del usuario, `<DATA_DIR>/persona.py`, con MAYÚSCULAS `TONO`, `PROFUNDIDAD`, `IDIOMA` y `RIESGO`; lo
carga config_loader en `config.PERSONA` (mismo mecanismo que config_local.py). Sin archivo, `PERSONA` es None y no se
añade nada: el mensaje user queda byte-idéntico. Un campo ausente o con valor no válido toma su valor de
`PERSONA_DEFAULTS` (config.py) y /persona lo dice.

El bloque viaja SOLO en el mensaje user (BaseAgent.run, después del bloque de perfil y voz), pasado por
`_redact_input`; nunca en el system, así que `prompt_hash` no cambia. /persona lo muestra sin escribir nada.
"""

from __future__ import annotations

import re
from pathlib import Path

from minka.config_loader import config

FIELDS = ("tono", "profundidad", "idioma", "riesgo")
VALUES = {
    "tono": ("directo", "neutral"),
    "profundidad": ("breve", "normal", "detallado"),
    "riesgo": ("conservador", "equilibrado", "atrevido"),
}
_LANG_RE = re.compile(r"^[a-z]{2,3}(?:-[a-z]{2})?$")

HEAD = "Preferencias del usuario (persona). No cambian las reglas ni las secciones obligatorias de la respuesta:"
LABELS = {"tono": "Tono", "profundidad": "Profundidad", "idioma": "Idioma", "riesgo": "Riesgo"}
MEANING = {
    "directo": "ve al grano, sin rodeos",
    "neutral": "registro neutro y profesional",
    "breve": "lo esencial, sin desarrollo extra",
    "normal": "el nivel de detalle habitual",
    "detallado": "explica el porqué y los pasos",
    "conservador": "prefiere cambios mínimos y señala cada riesgo",
    "equilibrado": "pondera beneficio y riesgo",
    "atrevido": "puedes proponer cambios más amplios, señalando sus riesgos",
}


def _defaults(defaults: dict | None) -> dict:
    return dict(defaults if defaults is not None else getattr(config, "PERSONA_DEFAULTS", {}))


def resolve(raw: dict | None, defaults: dict | None = None) -> tuple[dict | None, list[str]]:
    """(persona normalizada, avisos). None sin archivo. Valores en minúsculas; los no válidos toman el default."""
    if raw is None:
        return None, []
    base = _defaults(defaults)
    out: dict[str, str] = {}
    notes: list[str] = []
    for field in FIELDS:
        value = raw.get(field.upper())
        if value is None:
            out[field] = base[field]
            continue
        text = str(value).strip().lower()
        valid = bool(_LANG_RE.match(text)) if field == "idioma" else text in VALUES[field]
        if valid:
            out[field] = text
        else:
            out[field] = base[field]
            notes.append(f"{field.upper()}: valor no válido, se usa {base[field]}")
    return out, notes


def _line(field: str, value: str) -> str:
    meaning = "responde en este idioma" if field == "idioma" else MEANING[value]
    return f"- {LABELS[field]}: {value} ({meaning})."


def user_block(raw: dict | None, defaults: dict | None = None) -> str:
    """Bloque para el mensaje user; '' sin archivo de persona."""
    persona, _ = resolve(raw, defaults)
    if persona is None:
        return ""
    return "\n".join([HEAD, *(_line(f, persona[f]) for f in FIELDS)])


def screen_lines(raw: dict | None, defaults: dict | None, data_dir: Path, filename: str) -> list[str]:
    """Texto de /persona: preferencias activas con su origen, o cómo crearlas. Solo lectura."""
    path = Path(data_dir) / filename
    base = _defaults(defaults)
    persona, notes = resolve(raw, defaults)
    if persona is None:
        return [
            f"Sin persona: no existe {path}.",
            "Créalo con TONO (directo|neutral), PROFUNDIDAD (breve|normal|detallado), IDIOMA (p. ej. \"es\") y "
            "RIESGO (conservador|equilibrado|atrevido).",
            f"Por defecto: {', '.join(f'{f} {base[f]}' for f in FIELDS)}.",
        ]
    lines = [f"Persona activa ({path}):"]
    for field in FIELDS:
        origin = "" if raw.get(field.upper()) is not None and not any(n.startswith(field.upper()) for n in notes) else " (por defecto)"
        lines.append(f"- {LABELS[field]}: {persona[field]}{origin}")
    lines.extend(f"⚠ {note}" for note in notes)
    return lines

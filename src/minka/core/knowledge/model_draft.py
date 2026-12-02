"""model_draft — `minka knowledge init --with-model`: narrativa del borrador generada con el modelo.

El extractor determinista (extractor.py) fija hechos con cita; aquí el modelo solo REDACTA prosa sobre
archivos del repo que se le envían, y cada afirmación debe traer una cita `alias/ruta:línea` que luego se
verifica con citation_check: la que no verifica se descarta (cita inexistente o sin cita) o queda marcada
`[revisar]` (ruta real pero línea o símbolo que no cuadran). Nada de lo determinista se toca: las secciones
del modelo se anexan al final de architecture.md con su marca de generación.

Entrada al modelo: solo archivos con seguimiento de git (`git ls-files`), sin `.env*`, llaves, certificados,
credenciales, `vendor/`, `node_modules/`, binarios ni archivos grandes (KNOWLEDGE_MODEL_MAX_FILE_BYTES), con
tope total KNOWLEDGE_MODEL_MAX_TOTAL_CHARS; cada archivo pasa por security.redact y security.scan_text
(un hallazgo lo excluye). Prioridad: package.json, tsconfig*.json, serverless.yml, README y luego el código del
stack. Coste: estimado ANTES de llamar (chars/2.6 tokens + salida fija) con la tarifa del modelo; se corta
si supera --max-usd y se pide confirmación con ApprovalGate; respeta el tope de sesión y la ráfaga (budget).

El prompt de este borrador vive aquí y NO entra en prompt_hash (core/baseline.py solo mira PROMPT_NAMES,
schemas de tools de agentes y MODELS).
"""

from __future__ import annotations

import fnmatch
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field

from minka.core import security
from minka.core.knowledge import extractor
from minka.core.orchestrator import citation_check
from minka.core.pricing import cost_usd
from minka.core.tools.analysis import citations as cit

DEFAULT_MAX_USD = 1.00
DEFAULT_MAX_FILE_BYTES = 60_000
DEFAULT_MAX_TOTAL_CHARS = 120_000
CHARS_PER_TOKEN = 2.6
OUTPUT_TOKENS = 2_000
MODEL_SUPPORTED_STACKS = ("node", "python", "go")
PRIORITY_NAMES = ("package.json", "tsconfig.json", "tsconfig.*.json", "serverless.yml", "serverless.yaml", "README.md", "readme.md", "go.mod", "pyproject.toml")
REVIEW_MARK = "[revisar]"
MODEL_MARK = "_(generado con modelo {model}; citas verificadas con citation_check)_"
NARRATIVE_HEADING = "## Narrativa (generada con modelo)"

SYSTEM_PROMPT = (
    "Eres quien documenta la arquitectura de un repositorio para el equipo que lo mantiene. Recibes archivos "
    "del repo con cada línea precedida por su cita `alias/ruta:línea`. Escribe en español secciones breves "
    "(flujo principal, componentes, configuración e infraestructura declarada, dependencias) donde CADA "
    "afirmación lleve exactamente una cita copiada tal cual de las líneas recibidas. Prohibido inventar "
    "endpoints, tablas, variables, servicios o archivos que no aparezcan en el texto recibido; si algo no está, "
    "no lo menciones. Nada de juicios (riesgo, deuda, bug): solo hechos."
)


class DraftLine(BaseModel):
    text: str = Field(description="Afirmación breve en español, sin la cita dentro del texto.")
    cite: str = Field(description="Cita exacta `alias/ruta:línea` tomada de las líneas recibidas.")


class DraftSection(BaseModel):
    title: str = Field(description="Título corto de la sección.")
    lines: list[DraftLine] = Field(min_length=1, max_length=12)


class ModelDraft(BaseModel):
    sections: list[DraftSection] = Field(min_length=1, max_length=8)


@dataclass
class InputFile:
    alias: str
    rel: str
    text: str  # ya redactado, con prefijo alias/rel:n por línea
    chars: int


@dataclass
class Inputs:
    files: list[InputFile] = field(default_factory=list)
    skipped_secret: int = 0  # excluidos por scan_text
    skipped_excluded: int = 0  # .env, llaves, vendor, binarios, grandes
    truncated: bool = False  # se alcanzó el tope total

    @property
    def chars(self) -> int:
        return sum(f.chars for f in self.files)


@dataclass
class ModelResult:
    sections: list[tuple[str, list[str]]]  # (título, líneas renderizadas)
    ok: int = 0
    review: int = 0
    discarded: int = 0
    usage: dict = field(default_factory=dict)
    model: str = ""
    error: str | None = None


# -- entrada ---------------------------------------------------------------------------------------


def _tracked(root: Path) -> list[str]:
    proc = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, timeout=60)
    if proc.returncode != 0:
        return []
    return [p for p in proc.stdout.decode("utf-8", errors="ignore").split("\0") if p]


def _priority(rel: str) -> int:
    name = Path(rel).name
    for i, pat in enumerate(PRIORITY_NAMES):
        if fnmatch.fnmatch(name, pat):
            return i
    return len(PRIORITY_NAMES)


def collect_inputs(cfg, index: cit.RepoIndex, extensions: tuple[str, ...]) -> Inputs:
    """Archivos rastreados de cada repo de REPOS que entran al modelo, ya redactados y escaneados."""
    max_file = int(getattr(cfg, "KNOWLEDGE_MODEL_MAX_FILE_BYTES", DEFAULT_MAX_FILE_BYTES))
    max_total = int(getattr(cfg, "KNOWLEDGE_MODEL_MAX_TOTAL_CHARS", DEFAULT_MAX_TOTAL_CHARS))
    out = Inputs()
    candidates: list[tuple[int, str, Path, str, Path]] = []
    for alias, root in index.roots.items():
        for rel in _tracked(root):
            path = root / rel
            if _priority(rel) == len(PRIORITY_NAMES) and path.suffix.lower() not in extensions:
                continue
            if not path.is_file() or extractor.is_excluded(path, root) or security.is_excluded(rel, cfg):
                out.skipped_excluded += 1
                continue
            try:
                if path.stat().st_size > max_file:
                    out.skipped_excluded += 1
                    continue
            except OSError:
                continue
            candidates.append((_priority(rel), alias, path, rel, root))
    candidates.sort(key=lambda c: (c[0], c[1], c[3]))
    for _, alias, path, rel, root in candidates:
        text = extractor.safe_read(path, root)
        if text is None:
            out.skipped_excluded += 1
            continue
        if security.scan_text(text, f"{alias}/{rel}"):  # se escanea ANTES de redactar: un hallazgo excluye el archivo
            out.skipped_secret += 1
            continue
        text, _ = security.redact(text)
        numbered = "\n".join(f"{alias}/{rel}:{n} {line}" for n, line in enumerate(text.splitlines(), 1))
        if out.chars + len(numbered) > max_total:
            out.truncated = True
            break
        out.files.append(InputFile(alias, rel, numbered, len(numbered)))
    return out


def estimate_usd(chars: int, model: str) -> float | None:
    usage = {"input_tokens": int(chars / CHARS_PER_TOKEN) + 400, "output_tokens": OUTPUT_TOKENS, "model": model}
    return cost_usd(usage, model)


def plan_text(inputs: Inputs, model: str, estimate: float | None, max_usd: float, private: bool = False) -> str:
    """Lo que se mostrará y quedará en el recibo del ApprovalGate; en privado sin la lista de archivos."""
    lines = [
        f"knowledge init --with-model · modelo {model}",
        f"archivos que se envían: {len(inputs.files)} · {inputs.chars:,} caracteres (redactados y escaneados)",
        f"excluidos: {inputs.skipped_excluded} por política/binarios/tamaño · {inputs.skipped_secret} por hallazgos del escaneo"
        + (" · tope total alcanzado" if inputs.truncated else ""),
        f"coste estimado: {'sin tarifa' if estimate is None else f'${estimate:.2f}'} (tope --max-usd ${max_usd:.2f})",
        "",
        *([] if private else [f"- {f.alias}/{f.rel} ({f.chars:,} c)" for f in inputs.files]),
        "",
    ]
    return "\n".join(lines)


# -- modelo ----------------------------------------------------------------------------------------


def call_model(client, model: str, inputs: Inputs, project: str) -> tuple[ModelDraft | None, str | None, dict]:
    """Una llamada estructurada; (borrador | None, error | None, usage)."""
    from minka.core.structured import call_structured_result

    body = "\n\n".join(f"=== {f.alias}/{f.rel} ===\n{f.text}" for f in inputs.files)
    messages = [{"role": "user", "content": f"Proyecto: {project}. Documenta la arquitectura con una cita por afirmación.\n\n{body}"}]
    draft, error, _retries, usage = call_structured_result(
        client, model, SYSTEM_PROMPT, messages, schema_model=ModelDraft, tool_name="borrador_arquitectura",
        tool_description="Secciones de arquitectura, cada afirmación con su cita alias/ruta:línea.",
        max_tokens=OUTPUT_TOKENS, retry_transient=True,
    )
    return draft, (f"{error.kind}: {error.message}" if error else None), dict(usage or {})


# -- verificación y render -------------------------------------------------------------------------


def verify_lines(draft: ModelDraft, index: cit.RepoIndex, model: str) -> ModelResult:
    """Cada afirmación: cita verificada → se queda; ruta real con línea/símbolo que no cuadra → `[revisar]`;
    sin cita válida o ruta inexistente → se descarta. Salida y texto pasan por scan_text y redact."""
    result = ModelResult(sections=[], model=model)
    for section in draft.sections:
        rendered: list[str] = []
        for line in section.lines:
            raw_text = line.text.strip()
            cite = (line.cite or "").strip().strip("`()")
            m = cit.CITATION_RE.fullmatch(cite)
            if not raw_text or not m or not m.group(2) or security.scan_text(raw_text, "borrador") or extractor.contains_judgement(raw_text):
                result.discarded += 1  # sin cita válida, con hallazgo del escaneo o con juicio: fuera
                continue
            text = security.redact(raw_text)[0]
            checked = citation_check.verify(f"{text} ({cite})", index)
            status = checked.items[0].status if checked.items else cit.STATUS_MISSING
            if checked.total == 1 and checked.ok == 1 and status == cit.STATUS_OK:
                rendered.append(f"- {text} ({cite})")
                result.ok += 1
            elif status in (cit.STATUS_OUT_OF_RANGE, cit.STATUS_SYMBOL_MOVED, cit.STATUS_SYMBOL_ABSENT, cit.STATUS_AMBIGUOUS):
                rendered.append(f"- {text} ({cite}) {REVIEW_MARK}")
                result.review += 1
            else:
                result.discarded += 1
        if rendered:
            result.sections.append((security.redact(section.title.strip())[0] or "Sección", rendered))
    return result


def render_narrative(result: ModelResult) -> str:
    if not result.sections:
        return ""
    out = ["", NARRATIVE_HEADING, "", MODEL_MARK.format(model=result.model), ""]
    for title, lines in result.sections:
        out += [f"### {title}", "", MODEL_MARK.format(model=result.model), "", *lines, ""]
    return "\n".join(out)


def merge_into_draft(draft: extractor.Draft, result: ModelResult) -> extractor.Draft:
    """Anexa la narrativa al borrador determinista sin tocar lo ya fijado; registra el modelo en _sources."""
    narrative = render_narrative(result)
    draft.architecture = draft.architecture.rstrip("\n") + "\n" + narrative if narrative else draft.architecture
    draft.sources.setdefault("model", {})
    draft.sources["model"] = {
        "model": result.model, "sections": len(result.sections), "lines_ok": result.ok,
        "lines_review": result.review, "lines_discarded": result.discarded,
        "input_tokens": int(result.usage.get("input_tokens") or 0), "output_tokens": int(result.usage.get("output_tokens") or 0),
    }
    draft.report = draft.report.rstrip("\n") + (
        f"\nNarrativa con modelo {result.model}: {len(result.sections)} sección(es), {result.ok} afirmación(es) con cita ok, "
        f"{result.review} {REVIEW_MARK}, {result.discarded} descartada(s).\n"
    )
    return draft


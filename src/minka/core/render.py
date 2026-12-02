"""render — salida legible del resultado del agente (Markdown con rich), como Claude Code.

Renderiza solo cuando hay alguien mirando: stdout TTY, sin --quiet, sin --json-out, sin
--plain / MINKA_PLAIN=1 y sin MINKA_SOURCE=bridge. En cualquier otro caso imprime el texto
crudo con `markup=False` (los corchetes como `[rag]` salen literales también en Markdown:
rich no interpreta su propio markup dentro de un Markdown).

El texto que se guarda en memoria, en el historial y en --json-out es siempre el crudo:
aquí solo se decide cómo se imprime.

Los encabezados h1/h2 van alineados a la izquierda (rich centra el h1 por defecto).

Limitación conocida: Markdown interpreta `__x__` o `**x**` sueltos como negrita (un
`__init__` sin backticks sale como "init"); los guiones bajos intra-palabra y los
asteriscos sin cierre quedan literales. Si una respuesta se ve rara, `--plain` o
MINKA_PLAIN=1 imprimen el texto tal cual.

Capa de presentación (0.2.20, solo donde `should_render` da verdadero): `print_response` parte
el Markdown por `##`/`###` en paneles con título a la izquierda (sin encabezados, un solo
panel), colorea cada cita según `citation_check.CitationItem` y las marcas del verificador
(conjunto cerrado: el texto de la marca se conserva siempre junto al color, para NO_COLOR y
daltonismo), y `footer` arma la línea de cobertura para stdout. En modo crudo delega en
`print_result` tal cual: la salida es la de siempre.
"""

from __future__ import annotations

import os
import re
import sys

from rich.console import Console
from rich.markdown import Heading, Markdown, Paragraph, TableDataElement
from rich.panel import Panel
from rich.text import Text

from minka._app import PLAIN_ENV, SOURCE_ENV
from minka.core.tools.analysis import citations as cit


class LeftHeading(Heading):
    """Encabezado a la izquierda: h1 en negrita subrayada, el resto en negrita."""

    def __rich_console__(self, console, options):
        text = self.text
        text.justify = "left"
        text.stylize("bold underline" if self.tag == "h1" else "bold")
        yield text


class PlainMarkdown(Markdown):
    elements = {**Markdown.elements, "heading_open": LeftHeading}


def should_render(*, quiet: bool = False, json_out: bool = False, plain: bool = False) -> bool:
    if quiet or json_out or plain:
        return False
    if os.getenv(PLAIN_ENV, "").strip().lower() in ("1", "true", "yes"):
        return False
    if os.getenv(SOURCE_ENV) == "bridge":
        return False
    return bool(getattr(sys.stdout, "isatty", lambda: False)())


def print_result(text: str, console: Console, *, render: bool, rule: bool = True) -> None:
    """Imprime la respuesta separada del ruido previo (tools, progreso) por una regla fina."""
    if rule and render:
        console.rule(style="dim")
    if render:
        console.print(PlainMarkdown(text or ""))
    else:
        console.print(strip_voice_emojis(text or ""), markup=False)


VOICE_EMOJIS = ("🔴", "🟠", "🟡")


def strip_voice_emojis(text: str) -> str:
    """Salida cruda (--plain, sin TTY): sin los semáforos de la voz."""
    for e in VOICE_EMOJIS:
        text = text.replace(e + " ", "").replace(e, "")
    return text


def dim_line(text: str) -> Text:
    """Línea atenuada sin interpretar corchetes (nombres de agente, pedidos)."""
    return Text(text, style="dim")


# -- capa de presentación (solo TTY interactivo) -----------------------------------------------

STYLE_OK, STYLE_WARN, STYLE_BAD, STYLE_INFO = "green", "yellow", "red", "dim"

# Marcas del verificador por color. Conjunto cerrado (citation_check / claim_check / search_tools /
# orquestador): nunca se interpreta prosa del modelo, solo estas cadenas, que se conservan intactas.
_MARK_STYLES: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"⚠ no existe(?: \(¿quisiste decir [^)\n]*\?\))?|⚠ línea fuera de rango|⚠ sin respaldo|⚠ id inexistente en el catálogo"), STYLE_BAD),
    (re.compile(r"⚠ símbolo a \d+ líneas|⚠ símbolo no está en el archivo|⚠ sin fuente|⚠ inconsistente con la corrida anterior|\(solo knowledge[^)\n]*\)"), STYLE_WARN),
    (re.compile(r"\((?:doc|inferido sin herramienta|depende de runtime|entrada del)[^)\n]*\)|\(propuesto\)|Búsqueda sobre:[^\n]*|Respuesta acotada; pide 'en detalle' para ampliar\.|\[fuera del stack: \d+ coincidencias\]"), STYLE_INFO),
)

_SECTION_RE = re.compile(r"^(#{2,3})\s+(.+?)\s*#*\s*$")
_H1_RE = re.compile(r"^#\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")


def _style_for(item) -> str:
    """Color de una cita según su CitationItem: verde verificada; ámbar símbolo lejano/ausente; rojo
    inexistente, fuera de rango o fuera de REPOS; gris sin línea, ambigua o elidida."""
    if item.status in cit.BROKEN_STATUSES:
        return STYLE_BAD
    if item.status in (cit.STATUS_SYMBOL_MOVED, cit.STATUS_SYMBOL_ABSENT):
        return STYLE_WARN
    if item.status == cit.STATUS_OK and item.line is not None:
        return STYLE_OK
    return STYLE_INFO


def citation_styles(items) -> dict[str, str]:
    """{"ruta:línea" | "ruta": estilo} a partir de los CitationItem de la corrida."""
    out: dict[str, str] = {}
    for item in items or ():
        key = f"{item.path}:{item.line}" if item.line is not None else item.path
        out[key] = _style_for(item)
    return out


def colorize(text: Text, styles: dict[str, str] | None) -> Text:
    """Aplica color a las citas conocidas y a las marcas del verificador, sin tocar el texto."""
    for pattern, style in _MARK_STYLES:
        text.highlight_regex(pattern, style)
    if styles:
        for m in cit.CITATION_RE.finditer(text.plain):
            key = f"{m.group(1)}:{m.group(2)}" if m.group(2) else m.group(1)
            style = styles.get(key)
            if style:
                text.stylize(style, m.start(), m.end())
    return text


class _ColorParagraph(Paragraph):
    styles: dict[str, str] | None = None

    @classmethod
    def create(cls, markdown, token):
        element = super().create(markdown, token)
        element.styles = getattr(markdown, "citation_styles", None)
        return element

    def __rich_console__(self, console, options):
        colorize(self.text, self.styles)
        yield from super().__rich_console__(console, options)


class _ColorTableData(TableDataElement):
    @classmethod
    def create(cls, markdown, token):
        element = super().create(markdown, token)
        element.styles = getattr(markdown, "citation_styles", None)
        return element

    def on_leave(self, context):
        colorize(self.content, getattr(self, "styles", None))


class ColorMarkdown(PlainMarkdown):
    """PlainMarkdown con color por cita y por marca en párrafos, ítems de lista y celdas de tabla."""

    elements = {
        **PlainMarkdown.elements,
        "paragraph_open": _ColorParagraph,
        "td_open": _ColorTableData,
        "th_open": _ColorTableData,
    }

    def __init__(self, markup: str, styles: dict[str, str] | None = None, **kwargs) -> None:
        super().__init__(markup, **kwargs)
        self.citation_styles = styles


def split_sections(text: str) -> tuple[str | None, list[tuple[str | None, str]]]:
    """(h1, [(título, cuerpo)]): corta por `##`/`###` fuera de bloques ```; un `# h1` inicial sale
    aparte. Sin encabezados de sección, una sola entrada sin título."""
    h1: str | None = None
    sections: list[tuple[str | None, list[str]]] = [(None, [])]
    in_fence = False
    for i, line in enumerate(text.split("\n")):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
        elif not in_fence:
            if h1 is None and len(sections) == 1 and not any(ln.strip() for ln in sections[0][1]):
                m1 = _H1_RE.match(line)
                if m1:
                    h1 = m1.group(1)
                    continue
            m = _SECTION_RE.match(line)
            if m:
                sections.append((m.group(2), []))
                continue
        sections[-1][1].append(line)
    out = [(title, "\n".join(body).strip("\n")) for title, body in sections]
    if len(out) > 1:
        out = [(t, b) for t, b in out if b or t]
    return h1, out


def print_response(
    text: str, console: Console, *, render: bool, citations=None, rule: bool = True
) -> None:
    """Respuesta por paneles con color (modo render) o cruda, idéntica a `print_result` (modo crudo)."""
    if not render:
        print_result(text, console, render=False, rule=rule)
        return
    if rule:
        console.rule(style="dim")
    styles = citation_styles(citations)
    h1, sections = split_sections(text or "")
    if h1:
        console.print(PlainMarkdown(f"# {h1}"))
    for title, body in sections:
        console.print(
            Panel(
                ColorMarkdown(body, styles),
                title=Text(title, style="bold") if title else None,
                title_align="left",
                border_style="dim",
                padding=(0, 1),
            )
        )


def footer(record: dict, profile: str | None, absences=None) -> Text:
    """Línea de cobertura para stdout (solo modo render): agente, perfil, costo, citas, respaldo,
    declarado sin leer (si hay) y ausencias. Las palabras van siempre; el color solo las acompaña."""
    from minka.core import metrics

    total = int(record.get("citations_total") or 0)
    missing = int(record.get("citations_missing") or 0)
    ok = int(record.get("citations_ok") or 0)
    unsupported = int(record.get("claims_unsupported") or 0)
    unread = int(record.get("claims_unread") or 0)
    said = int(getattr(absences, "said", 0) or 0)
    refuted = int(getattr(absences, "refuted", 0) or 0)

    out = Text(style=STYLE_INFO)
    out.append(metrics.agents_label(record))
    out.append(f" · perfil {profile or '?'} · ")
    out.append(metrics.fmt_usd(record.get("cost_usd")), style="not dim")
    cites_style = STYLE_BAD if missing else (STYLE_OK if total and ok == total else (STYLE_WARN if total else STYLE_INFO))
    out.append(" · ")
    out.append(f"citas {ok}/{total} ok", style=cites_style)
    out.append(" · ")
    out.append(f"{unsupported} sin respaldo", style=STYLE_BAD if unsupported else STYLE_INFO)
    if unread:
        out.append(" · ")
        out.append(f"{unread} declarado sin leer", style=STYLE_WARN)
    out.append(" · ")
    out.append(
        f"ausencias {said} dicha{'s' if said != 1 else ''}, {refuted} refutada{'s' if refuted != 1 else ''}",
        style=STYLE_BAD if refuted else STYLE_INFO,
    )
    return out

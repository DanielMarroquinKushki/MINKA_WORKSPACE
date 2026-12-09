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

0.8.0: identificadores en línea sin fondo (STYLE_CODE), citas ruta:número en STYLE_CITE y texto pegado al borde
izquierdo del panel (sin padding izquierdo ni columna en blanco antes de las viñetas).
0.8.2: recuadro en gris fijo con un espacio tras el borde, "(doc: X)" en gris apagado y pie sin ✓ si hay ausencias.
"""

from __future__ import annotations

import logging
import math
import os
import re
import sys

from rich.console import Console
from rich.markdown import Heading, ListItem, Markdown, Paragraph, TableDataElement
from rich.panel import Panel
from rich.segment import Segment
from rich.text import Text
from rich.theme import Theme

from minka._app import PLAIN_ENV, SOURCE_ENV
from minka.core import security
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
# 0.8.0: identificadores en línea (`x`) en azul acero y citas ruta:número en verde-azulado, sin fondo ni negrita.
# STYLE_* son nombres de estilo que resuelve el tema activo. Rich baja el hex a 256 colores (67 / 36) y lo quita con
# NO_COLOR; en 16 colores el más cercano al azul acero es el gris claro, así que ahí van fijos azul y cian.
STYLE_CODE, STYLE_CITE = "markdown.code", "minka.cite"
COLOR_CODE, COLOR_CITE = "#5f87af", "#3cc4a0"  # 0.8.2: cita más verde y clara (79 en 256 colores) para separarla
# 0.8.2: etiquetas "(doc: X)" en gris apagado (sin `dim` encima, que las volvería ilegibles); "↩" y fecha de la línea
# de retomar en el azul de los identificadores, sin atenuar; recuadro de sección en gris fijo (`dim` depende del terminal).
STYLE_DOC, STYLE_RESUME, STYLE_BORDER = "minka.doc", "minka.resume", "bright_black"
COLOR_DOC = "#6c6c6c"
RENDER_THEME = Theme({STYLE_CODE: COLOR_CODE, STYLE_CITE: COLOR_CITE, STYLE_DOC: f"not dim {COLOR_DOC}",
                      STYLE_RESUME: f"not dim {COLOR_CODE}"})
RENDER_THEME_16 = Theme({STYLE_CODE: "blue", STYLE_CITE: "cyan", STYLE_DOC: "not dim bright_black",
                         STYLE_RESUME: "not dim blue"})
_DOC_LABEL_RE = re.compile(r"\(doc:[^)\n]*\)")


def render_theme(console: Console) -> Theme:
    return RENDER_THEME_16 if console.color_system in ("standard", "windows") else RENDER_THEME
_INLINE_CODE_RE = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")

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
# Título "a la manera del modelo" (0.2.28): una línea que es solo `N) **texto**`, `N. **texto**` o `**texto**`, con ":"
# opcional, de hasta BOLD_TITLE_MAX_CHARS. Cuenta como sección solo si hay al menos BOLD_TITLE_MIN en el texto (fuera de
# bloques de código): una negrita aislada o una lista de viñetas largas no se parten.
_BOLD_TITLE_RE = re.compile(r"^\s*(?:\d+[.)]\s+)?\*\*([^*\n]+?)\*\*\s*:?\s*$")
BOLD_TITLE_MAX_CHARS = 60
BOLD_TITLE_MIN = 2


def _style_for(item) -> str:
    """Color de una cita según su CitationItem: verde-azulado verificada; ámbar símbolo lejano/ausente; rojo
    inexistente, fuera de rango o fuera de REPOS; gris sin línea, ambigua o elidida."""
    if item.status in cit.BROKEN_STATUSES:
        return STYLE_BAD
    if item.status in (cit.STATUS_SYMBOL_MOVED, cit.STATUS_SYMBOL_ABSENT):
        return STYLE_WARN
    if item.status == cit.STATUS_OK and item.line is not None:
        return STYLE_CITE
    return STYLE_INFO


def citation_styles(items) -> dict[str, str]:
    """{"ruta:línea" | "ruta": estilo} a partir de los CitationItem de la corrida."""
    out: dict[str, str] = {}
    for item in items or ():
        key = f"{item.path}:{item.line}" if item.line is not None else item.path
        out[key] = _style_for(item)
    return out


def colorize(text: Text, styles: dict[str, str] | None) -> Text:
    """Aplica color a las citas y a las marcas del verificador, sin tocar el texto. Una cita ruta:número que el
    verificador no trae sale en STYLE_CITE; las que trae, según su estado."""
    for pattern, style in _MARK_STYLES:
        text.highlight_regex(pattern, style)
    styles = styles or {}
    for m in cit.CITATION_RE.finditer(text.plain):
        key = f"{m.group(1)}:{m.group(2)}" if m.group(2) else m.group(1)
        style = styles.get(key) or (STYLE_CITE if m.group(2) else None)
        if style:
            text.stylize(style, m.start(), m.end())
    text.highlight_regex(_DOC_LABEL_RE, STYLE_DOC)  # al final: la etiqueta entera uniforme, también su ruta
    return text


def resume_text(line: str, ts: str | None = None) -> Text:
    """Línea "↩ Retomando la sesión del <fecha> · …" (0.8.2): tenue, con el "↩" y la fecha en STYLE_RESUME. Mismo texto."""
    out = Text(line, style="dim")
    if line.startswith("↩"):
        out.stylize(STYLE_RESUME, 0, 1)
    at = line.find(ts) if ts else -1
    if at >= 0:
        out.stylize(STYLE_RESUME, at, at + len(ts))
    return out


def inline_code_text(line: str) -> Text:
    """Respuesta de una línea (sin Markdown): los `identificadores` salen en STYLE_CODE y sin los backticks, como en
    Markdown. Un backtick sin pareja o doble queda literal."""
    out, pos = Text(), 0
    for m in _INLINE_CODE_RE.finditer(line):
        out.append(line[pos:m.start()])
        out.append(m.group(1), style=STYLE_CODE)
        pos = m.end()
    out.append(line[pos:])
    return out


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


class _FlushListItem(ListItem):
    """Ítem de lista sin la columna en blanco que rich pone antes de la viñeta o del número."""

    def _lines(self, console, options, lead: str, style_name: str):
        style = console.get_style(style_name, default="none")
        lines = console.render_lines(self.elements, options.update(width=options.max_width - len(lead)), style=self.style)
        for i, line in enumerate(lines):
            yield Segment(lead if i == 0 else " " * len(lead), style)
            yield from line
            yield Segment("\n")

    def render_bullet(self, console, options):
        yield from self._lines(console, options, "• ", "markdown.item.bullet")

    def render_number(self, console, options, number, last_number):
        yield from self._lines(console, options, f"{number}".rjust(len(str(last_number))) + " ", "markdown.item.number")


class ColorMarkdown(PlainMarkdown):
    """PlainMarkdown con color por cita y por marca en párrafos, ítems de lista y celdas de tabla."""

    elements = {
        **PlainMarkdown.elements,
        "paragraph_open": _ColorParagraph,
        "list_item_open": _FlushListItem,
        "td_open": _ColorTableData,
        "th_open": _ColorTableData,
    }

    def __init__(self, markup: str, styles: dict[str, str] | None = None, **kwargs) -> None:
        super().__init__(markup, **kwargs)
        self.citation_styles = styles


def _bold_title(line: str) -> str | None:
    """Texto del título si la línea es solo un título numerado/en negrita (ver _BOLD_TITLE_RE); si no, None."""
    if len(line.strip()) > BOLD_TITLE_MAX_CHARS:
        return None
    m = _BOLD_TITLE_RE.match(line)
    return m.group(1).strip().rstrip(":").strip() or None if m else None


def _bold_titles_outside_fences(text: str) -> int:
    in_fence, n = False, 0
    for line in text.split("\n"):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
        elif not in_fence and _bold_title(line):
            n += 1
    return n


def split_sections(text: str) -> tuple[str | None, list[tuple[str | None, str]]]:
    """(h1, [(título, cuerpo)]): corta por `##`/`###` fuera de bloques ```; un `# h1` inicial sale
    aparte. También por títulos `N) **texto**` / `**texto**` cuando hay al menos BOLD_TITLE_MIN (el
    título se muestra sin número ni negritas). Sin encabezados de sección, una sola entrada sin título."""
    h1: str | None = None
    sections: list[tuple[str | None, list[str]]] = [(None, [])]
    in_fence = False
    bold_ok = _bold_titles_outside_fences(text) >= BOLD_TITLE_MIN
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
            if bold_ok:
                title = _bold_title(line)
                if title:
                    sections.append((title, []))
                    continue
        sections[-1][1].append(line)
    out = [(title, "\n".join(body).strip("\n")) for title, body in sections]
    if len(out) > 1:
        out = [(t, b) for t, b in out if b or t]
    return h1, out


RENDER_ERRORS: list[str] = []  # fallos del dibujo nuevo (se registran, no se muestran); el texto nunca se pierde
_log = logging.getLogger("minka.render")


def note_render_error(where: str, exc: BaseException) -> None:
    RENDER_ERRORS.append(f"{where}: {type(exc).__name__}")
    _log.debug("render %s falló: %s", where, exc, exc_info=False)


def is_one_liner(text: str) -> bool:
    """Una sola línea de prosa sin encabezados (saludos, confirmaciones): sale sin caja."""
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    return len(lines) == 1 and not _SECTION_RE.match(lines[0]) and not lines[0].lstrip().startswith("#")


def print_response(
    text: str, console: Console, *, render: bool, citations=None, rule: bool = True
) -> None:
    """Respuesta por paneles con color (modo render) o cruda, idéntica a `print_result` (modo crudo).
    Si el dibujo nuevo falla por lo que sea, se imprime con `print_result` (render de 0.2.22 en crudo): el
    texto del modelo se muestra completo siempre. Solo en modo render pasa antes por `security.redact_for_screen`
    (0.2.34); el modo crudo queda byte-idéntico."""
    if not render:
        print_result(text, console, render=False, rule=rule)
        return
    text = security.redact_for_screen(text or "")[0]
    try:
        if rule:
            console.rule(style="dim")
        styles = citation_styles(citations)
        with console.use_theme(render_theme(console)):
            if is_one_liner(text):
                console.print(colorize(inline_code_text((text or "").strip()), styles))
                return
            h1, sections = split_sections(text or "")
            if h1:
                console.print(PlainMarkdown(f"# {h1}"))
            for title, body in sections:
                console.print(
                    Panel(
                        ColorMarkdown(body, styles),
                        title=Text(title, style=f"bold {STYLE_BORDER}") if title else None,
                        title_align="left",
                        border_style=STYLE_BORDER,
                        padding=(0, 1),
                    )
                )
    except Exception as exc:  # noqa: BLE001 — el dibujo nunca se lleva la respuesta
        note_render_error("print_response", exc)
        print_result(text, console, render=False, rule=False)


# -- "Revisa antes de confiar" (0.2.23; 0.7.0 en lenguaje plano): solo excepciones del verificador ------------------

REVIEW_TITLE = "Revisa antes de confiar:"
STYLE_WARN_BRIGHT, STYLE_BAD_BRIGHT, STYLE_INFO_BRIGHT = "bright_yellow", "bright_red", "bright_black"
# estado → (qué pasa, qué revisar, estilo). `ok` con línea no es excepción y no se lista.
_EXCEPTION_TEXT = {
    cit.STATUS_SYMBOL_MOVED: ("el nombre citado está en el archivo, pero lejos de esa línea",
                              "abre el archivo y ubica la línea correcta antes de usarla", STYLE_WARN_BRIGHT),
    cit.STATUS_SYMBOL_ABSENT: ("no encontré el nombre citado en ese archivo",
                               "confirma que la cita apunta al archivo correcto", STYLE_WARN_BRIGHT),
    cit.STATUS_MISSING: ("ese archivo no existe en los repos",
                         "no te apoyes en esa cita sin encontrar el archivo real", STYLE_BAD_BRIGHT),
    cit.STATUS_OUT_OF_RANGE: ("el archivo tiene menos líneas que la citada",
                              "busca la línea correcta antes de usarla", STYLE_BAD_BRIGHT),
    cit.STATUS_OUTSIDE: ("la ruta está fuera de los repos configurados (REPOS)",
                         "compruébala a mano porque no se pudo verificar", STYLE_BAD_BRIGHT),
    cit.STATUS_AMBIGUOUS: ("esa ruta existe en más de un repo",
                           "confirma de cuál repo habla la respuesta", STYLE_INFO_BRIGHT),
    cit.STATUS_ELIDED: ("la ruta viene abreviada",
                        "pide la ruta completa para poder comprobarla", STYLE_INFO_BRIGHT),
}
_NO_LINE_TEXT = ("la cita no trae número de línea", "ubica la línea antes de usarla", STYLE_INFO_BRIGHT)
_BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")


def _same_cite(a: tuple[str, int | None], b: tuple[str, int | None]) -> bool:
    """Misma cita con y sin prefijo de repo: `pos/service/x.go:42` y `service/x.go:42` cuentan una vez."""
    (pa, la), (pb, lb) = a, b
    if la != lb:
        return False
    return pa == pb or pa.endswith("/" + pb) or pb.endswith("/" + pa)


def _phrase_with(text: str, needle: str) -> str:
    """Primera línea de la respuesta que contiene `needle`, sin marcas del verificador ni viñeta."""
    from minka.core.orchestrator.claim_check import strip_marks

    for line in (text or "").splitlines():
        if needle in line:
            return _BULLET_RE.sub("", strip_marks(line).strip()).strip("#").strip()
    return ""


_UNSUPPORTED_RE = re.compile(r"⚠ sin respaldo: ([^\n]*?)(?= ⚠ |$)", re.MULTILINE)
_UNSUPPORTED_BLOCK_RE = re.compile(r"^\d+ de \d+ identificadores .*\((.*)\)$")


def unsupported_values(text: str) -> list[str]:
    """Valores que claim_check marcó `⚠ sin respaldo: a, b` en el texto (lista al final de la línea, o la forma de
    bloque "N de M identificadores … (a, b)"), en orden y sin repetir. Solo se lee la marca cerrada del verificador;
    los tokens de `ClaimResult.unsupported_tokens` no llegan al registro de la corrida (solo el conteo)."""
    values: list[str] = []
    for found in _UNSUPPORTED_RE.findall(text or ""):
        block = _UNSUPPORTED_BLOCK_RE.match(found.strip())
        raw = block.group(1) if block else found
        for token in raw.split(","):
            token = token.strip().strip("`")
            if token and token != "…" and token not in values:
                values.append(token)
    return values


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def _exception_items(items):
    """(item, `ruta:línea`) de las citas que son excepción, una por cita (sin duplicar por prefijo de repo)."""
    seen: list[tuple[str, int | None]] = []
    for item in items or []:
        if item.status == cit.STATUS_OK and item.line is not None:
            continue
        key = (item.path, item.line)
        if any(_same_cite(key, s) for s in seen):
            continue
        seen.append(key)
        yield item, (f"{item.path}:{item.line}" if item.line is not None else item.path)


def evidence_rows(text: str, items, absences=None, unsupported: int = 0) -> list[tuple[str, str]]:
    """(estilo, frase completa) SOLO para excepciones: citas con estado distinto de ok con línea, ausencias refutadas
    y afirmaciones sin respaldo (`unsupported` = `claims_unsupported` del registro). Solo datos del verificador. Cada
    frase dice qué pasa y qué revisar, sin símbolos ni recortes; la línea citada de la respuesta y los valores sin
    respaldo van a /detalle (`review_details`)."""
    rows: list[tuple[str, str]] = []
    for item, source in _exception_items(items):
        what, check, style = _NO_LINE_TEXT if item.status == cit.STATUS_OK else _EXCEPTION_TEXT.get(
            item.status, (f"la cita quedó como {item.status}", "compruébala a mano", STYLE_INFO_BRIGHT))
        rows.append((style, f"{source}: {what}; {check}."))
    for ab in getattr(absences, "items", None) or []:
        if getattr(ab, "status", "") != "refutada":
            continue
        where = f"en {ab.found_in}" if getattr(ab, "found_in", None) else "en los repos"
        rows.append((STYLE_BAD_BRIGHT, f'La respuesta afirma que "{ab.name}" no existe, pero la búsqueda lo encontró '
                                       f"{where}; revisa esa afirmación antes de confiar en ella."))
    if unsupported:
        one = unsupported == 1
        rows.append((STYLE_WARN_BRIGHT, f"{unsupported} {'dato' if one else 'datos'} de la respuesta no "
                                        f"{'aparece' if one else 'aparecen'} en lo que se leyó; "
                                        f"{'compruébalo antes de usarlo' if one else 'compruébalos antes de usarlos'}."))
    return rows


def review_details(text: str, items, record: dict | None = None) -> list[str]:
    """Para /detalle (0.7.0): la línea de la respuesta que trae cada cita con excepción y los valores sin respaldo,
    lo que el bloque "Revisa antes de confiar:" ya no muestra."""
    lines = []
    for _, source in _exception_items(items):
        phrase = _phrase_with(text, source).rstrip(".")
        if phrase:
            lines.append(f'revisar {source}: la respuesta dice "{phrase}"')
    if int((record or {}).get("claims_unsupported") or 0):
        values = unsupported_values(text)
        if values:
            lines.append(f"datos sin respaldo: {', '.join(values)}")
    return lines


def evidence_table(text: str, items, absences=None, width: int | None = None, record: dict | None = None):
    """Bloque "Revisa antes de confiar:" (solo modo render, 0.7.0): una línea por excepción del verificador con una
    frase completa que dice qué revisar, más una línea si hay afirmaciones que citan archivos que no se abrieron. Sin
    símbolos ni recortes: la consola hace el salto de línea. Sin excepciones devuelve None (no se muestra). `width` se
    conserva por compatibilidad de la llamada."""
    from rich.console import Group

    record = record or {}
    rows = evidence_rows(text, items, absences, unsupported=int(record.get("claims_unsupported") or 0))
    unread = int(record.get("claims_unread") or 0)
    if unread:
        rows.append((STYLE_WARN_BRIGHT, f"{unread} {_plural(unread, 'afirmación cita', 'afirmaciones citan')} archivos "
                                        f"que no se abrieron en esta corrida; ábrelos antes de confiar en "
                                        f"{_plural(unread, 'ella', 'ellas')}."))
    if not rows:
        return None
    return Group(Text(REVIEW_TITLE, style="bold"), *(Text(sentence, style=style) for style, sentence in rows))


def footer_text(record: dict, profile: str | None, absences=None) -> Text:
    """Pie de una sola línea en texto (0.2.22): agente · perfil · coste · tiempo · citas N/M ok · ausencias. Sin
    agente (saludos, respuestas de $0 del router): solo el coste. Es la caída de `footer` cuando el dibujo falla."""
    from minka.core import metrics

    out = Text(style=STYLE_INFO)
    if not record.get("plan"):
        out.append(metrics.fmt_usd(record.get("cost_usd")), style="not dim")
        return out
    total = int(record.get("citations_total") or 0)
    missing = int(record.get("citations_missing") or 0)
    ok = int(record.get("citations_ok") or 0)
    said = int(getattr(absences, "said", 0) or 0)
    refuted = int(getattr(absences, "refuted", 0) or 0)
    out.append(metrics.agents_label(record))
    out.append(f" · perfil {profile or '?'} · ")
    out.append(metrics.fmt_usd(record.get("cost_usd")), style="not dim")
    out.append(f" · {float(record.get('duration_s') or 0):.0f} s · ")
    cites_style = STYLE_BAD if missing else (STYLE_OK if total and ok == total else (STYLE_WARN if total else STYLE_INFO))
    out.append(f"citas {ok}/{total} ok", style=cites_style)
    out.append(" · ")
    out.append(
        f"{said} afirmaci{'ones' if said != 1 else 'ón'} de 'no existe'; {refuted} contradicha{'s' if refuted != 1 else ''} por la búsqueda",
        style=STYLE_BAD if refuted else STYLE_INFO,
    )
    return out


# -- pie visual (0.2.23) ----------------------------------------------------------------------------

BAR_CELLS = 10
BAR_FULL, BAR_EMPTY = "▰", "▱"
FOOTER_SEP = " │ "
DOT = "●"
# (estilo, palabra para NO_COLOR) por estado del punto.
DOT_OK, DOT_WARN, DOT_BAD, DOT_NONE = (STYLE_OK, "ok"), (STYLE_WARN, "aviso"), (STYLE_BAD, "error"), (STYLE_INFO, "sin citas")


def footer_dot(record: dict, items=None, absences=None) -> tuple[str, str]:
    """Estado del pie como (estilo, palabra). Rojo: cita inexistente/fuera de rango/fuera de REPOS o ausencia
    refutada. Ámbar: algo declarado sin leer, símbolo lejano/ausente, cita ambigua o alguna ausencia dicha (aunque no
    esté refutada). Gris: sin citas. Verde: todo ok."""
    statuses = {getattr(i, "status", None) for i in (items or ())}
    if (
        int(record.get("citations_missing") or 0)
        or int(getattr(absences, "refuted", 0) or 0)
        or statuses & set(cit.BROKEN_STATUSES)
    ):
        return DOT_BAD
    far = int(record.get("citations_symbol_far") or 0) + int(record.get("citations_symbol_absent") or 0)
    if (
        int(record.get("claims_unread") or 0)
        or int(record.get("claims_unsupported") or 0)
        or int(getattr(absences, "said", 0) or 0)  # 0.8.2: con "ausencias N" al lado el punto no queda verde
        or far
        or statuses & {cit.STATUS_SYMBOL_MOVED, cit.STATUS_SYMBOL_ABSENT, cit.STATUS_AMBIGUOUS}
    ):
        return DOT_WARN
    if not int(record.get("citations_total") or 0):
        return DOT_NONE
    return DOT_OK


def cost_bar(session_usd: float | None, ceiling: float | None, cells: int = BAR_CELLS) -> str:
    """Barra del gasto de la sesión sobre el tope: `cells` celdas, al menos una llena si hay gasto y todas al
    alcanzar el tope. Sin tope (0 o None) o sin dato no hay barra."""
    if not ceiling or ceiling <= 0 or session_usd is None:
        return ""
    usd = max(float(session_usd), 0.0)
    filled = 0 if usd == 0 else min(cells, max(1, math.ceil(usd / float(ceiling) * cells)))
    return BAR_FULL * filled + BAR_EMPTY * (cells - filled)


def footer(
    record: dict,
    profile: str | None,
    absences=None,
    *,
    items=None,
    session_usd: float | None = None,
    ceiling: float | None = None,
    width: int | None = None,
    compact: bool = False,
) -> Text:
    """Pie visual de una línea para stdout (solo modo render):
    `● agente · perfil │ $coste ▰▱▱▱▱▱▱▱▱▱ │ N s │ ✓ N/M │ /detalle`, más `ausencias N` solo si N > 0.
    El punto resume el verificador (`footer_dot`); la barra es el gasto de la sesión sobre el tope (`cost_bar`). Sin
    agente (saludos, respuestas de $0 del router): solo el coste. Con NO_COLOR el punto lleva su palabra. Si no cabe
    en `width`, cae primero la barra y luego los segundos. Tokens, cache, ramas, declarado sin leer y el detalle de
    ausencias siguen en /detalle. `compact` (0.7.0, PIE="compacto"): `● agente · perfil │ ✓ N/M │ /detalle`, sin
    coste, barra ni segundos; el coste exacto queda en /detalle."""
    from minka.core import metrics

    if compact and record.get("plan"):
        return _compact_footer(record, profile, absences, items)
    if not record.get("plan"):
        out = Text(style=STYLE_INFO)
        out.append(metrics.fmt_usd(record.get("cost_usd")), style="not dim")
        return out

    dot_style, dot_word = footer_dot(record, items, absences)
    said = int(getattr(absences, "said", 0) or 0)
    seconds = f"{float(record.get('duration_s') or 0):.0f} s"
    bar = cost_bar(session_usd, ceiling)

    def build(with_bar: bool, with_seconds: bool) -> Text:
        out = Text(style=STYLE_INFO)
        out.append(DOT, style=dot_style)
        if os.getenv("NO_COLOR"):
            out.append(" " + dot_word)
        out.append(f" {metrics.agents_label(record)} · {profile or '?'}")
        out.append(FOOTER_SEP)
        out.append(metrics.fmt_usd(record.get("cost_usd")), style="not dim")
        if with_bar and bar:
            out.append(" " + bar)
        if with_seconds:
            out.append(FOOTER_SEP + seconds)
        out.append(FOOTER_SEP)
        cites, cites_style = _citations_part(record, said)
        out.append(cites, style=cites_style)
        if said:
            out.append(FOOTER_SEP)
            out.append(f"ausencias {said}", style=STYLE_BAD if getattr(absences, "refuted", 0) else STYLE_INFO)
        out.append(FOOTER_SEP + "/detalle")
        return out

    line = build(True, True)
    if width is not None and len(line.plain) > width:
        line = build(False, True)
        if len(line.plain) > width:
            line = build(False, False)
    return line


def _citations_part(record: dict, said: int = 0) -> tuple[str, str]:
    """`✓ N/M` en verde solo si todas las citas están ok y la respuesta no trae ausencias (0.8.2: con "ausencias N"
    al lado el ✓ daría una falsa señal de todo bien); si no, `N/M citas` sin marca."""
    total = int(record.get("citations_total") or 0)
    ok = int(record.get("citations_ok") or 0)
    return (f"✓ {ok}/{total}", STYLE_OK) if total and ok == total and not said else (f"{ok}/{total} citas", STYLE_INFO)


def _compact_footer(record: dict, profile: str | None, absences, items) -> Text:
    from minka.core import metrics

    dot_style, dot_word = footer_dot(record, items, absences)
    out = Text(style=STYLE_INFO)
    out.append(DOT, style=dot_style)
    if os.getenv("NO_COLOR"):
        out.append(" " + dot_word)
    out.append(f" {metrics.agents_label(record)} · {profile or '?'}")
    out.append(FOOTER_SEP)
    said = int(getattr(absences, "said", 0) or 0)
    cites, style = _citations_part(record, said)
    out.append(cites, style=style)
    if said:
        out.append(FOOTER_SEP)
        out.append(f"ausencias {said}", style=STYLE_BAD if getattr(absences, "refuted", 0) else STYLE_INFO)
    out.append(FOOTER_SEP + "/detalle")
    return out

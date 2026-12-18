# CLAUDE.md — dev-agent

Guía para trabajar en este proyecto. Léela antes de tocar código.

---

## Iniciar el agente (instrucciones para Claude Code)

Cuando el developer diga "inicia el agente", "abre el agente" o similar
→ ejecuta en tu terminal: `minka`

Backend y perfil AWS se configuran en `<DATA_DIR>/config_local.py` o en
`<DATA_DIR>/.env` (LLM_BACKEND, AWS_PROFILE).

**Proyectos (Arnés Global):**
- `minka` → usa `DEFAULT_PROJECT` de `<DATA_DIR>/config_local.py`
- `minka --project <nombre>` → cambia de proyecto
- Proyecto nuevo: `minka new <nombre>` (alias de `--new-project`; ver `projects/_template/README.md`
  y `docs/ONBOARDING.md`)
- Onboarding y diagnóstico: `minka init` (guiado, nunca sobrescribe) y `minka doctor`
  (✓/✗: Python, uv, sesión, REPOS, chromadb, proyecto, contexto vivo)

**Comandos y flags de la CLI:**
- `minka "pedido"` / `minka` (REPL). `--agent <a>` salta el planner; sale completo salvo que el
  pedido sea una consulta de información simple (misma regla que `info_direct`): entonces breve.
- `--completo` fuerza la respuesta completa; por defecto las consultas puntuales
  (`router=info_direct`) salen breves con todas las citas y una nota "respuesta acotada".
  "en detalle" en el pedido hace lo mismo. `--debug` también desactiva el perfil breve.
- `--plain` / `MINKA_PLAIN=1`: salida sin renderizar Markdown (`core/render.py`). Sin TTY,
  con `--quiet`, `--json-out` o `MINKA_SOURCE=bridge` ya sale cruda.
- **Capa de presentación (solo TTY interactivo)**: actúa únicamente donde `render.should_render` da
  verdadero (stdout es terminal y no hay `--plain`, `MINKA_PLAIN`, `--quiet`, `--json-out` ni
  `MINKA_SOURCE=bridge`). Fuera de ahí la salida es la cruda de siempre, byte a byte, y la línea de
  stderr del pie de corrida no cambia. Piezas: paneles por sección, color por cita y pie de cobertura
  (0.2.20, `core/render.py` `print_response`/`footer`, llamados desde `main.py`); encabezado de arranque
  del REPL con la marca "minka", barra inferior de `prompt_toolkit` y `/status` en paneles (0.2.22,
  `core/shell.py`, `main.py` bajo el gate `nivel2`, `core/repl_input.py` `ReplReader(toolbar=…)`). Sin
  Rich Live, sin spinner, sin temas; nunca toca prompts, schemas ni la respuesta cruda.
  - **0.8.0 (estilo en línea y margen, `core/render.py`)**: identificadores entre backticks sin fondo ni negrita en
    azul acero (`COLOR_CODE` `#5f87af`) y citas `ruta:número` en verde-azulado (`COLOR_CITE` `#2aa198`), que reemplaza
    al verde de la cita verificada y pinta las no verificadas; ámbar y rojo siguen para las rotas y una ruta sin
    número no verificada va sin color. `STYLE_CODE`/`STYLE_CITE` son nombres de estilo que resuelve un tema local
    (`render_theme`: `RENDER_THEME`, o `RENDER_THEME_16` con azul/cian fijos en terminales de 16 colores); el
    `Console` global no cambia y `NO_COLOR` quita el color. Los paneles conservan la caja y pierden el padding
    izquierdo; viñetas y números de lista sin la columna en blanco (`_FlushListItem`). En respuestas de una línea
    los backticks se consumen (`inline_code_text`). Tests: `tests/test_presentacion_080.py`.
  - **0.8.1 (banner de arranque, `core/shell.py` `header`/`Banner`, `main._print_header_nivel2`)**: sin caja. Si el
    ancho alcanza (`Banner.min_width`: logo 34 + 3 + panel; 76 columnas con datos típicos) sale el logo (tejido
    ámbar, MINKA verde, lema tenue "personas + agentes sobre tu código") y a la derecha `usuario@proyecto` con
    versión, proyecto, backend, sesión AWS, persona (`tono · idioma`), modo, última ses., gasto hoy y memoria
    (`N notas · M por revisar` o `desactivada`); sin topes (están en `/status`) ni repo del cwd (sigue en la barra
    inferior). Si no alcanza, una línea: `╱╲ minka <versión> · <proyecto> · <modo> · persona: <tono> · retomando
    <fecha>`, que suelta los tramos del final si tampoco cabe (nunca se parte). El usuario es `MINKA_USER` o
    `getpass.getuser()` completo. Los datos salen de `main._banner_fields`, todos locales y cada uno tolerante a
    fallos; el conteo de pendientes no aplica la retención (no borra). Tests: `tests/test_presentacion_081.py`.
  - **0.8.2 (pulido)**: el recuadro de cada sección va en gris fijo (`render.STYLE_BORDER` = `bright_black`, borde
    y título; `dim` dependía del terminal) con un espacio tras `│` (`padding=(0, 1)`; las viñetas siguen sin la
    columna extra). La cita sube a `#3cc4a0` (79 en 256 colores) para separarse del identificador. Las etiquetas
    `(doc: X)` van enteras en gris apagado (`STYLE_DOC`, `#6c6c6c`), aplicado después de las citas. El pie no
    muestra `✓` si hay ausencias (`_citations_part(record, said)`): sale `N/M citas` y el punto `●` pasa a ámbar
    (`footer_dot`). La línea "↩ Retomando…" pinta
    el `↩` y la fecha en el azul de los identificadores (`render.resume_text`, `STYLE_RESUME`) y el resto tenue. La
    barra inferior lista los mismos comandos que la línea "Comandos:" del arranque (`shell.SHORTCUTS`; se corta con
    `…` si no cabe) y ya no lleva fondo (`TOOLBAR_STYLE` sin `bg:`). Tests: `tests/test_presentacion_082.py`.
  - **0.8.3 (`/tokens`)**: `/tokens` (solo modo render; en crudo sigue siendo comando desconocido) muestra una fila
    por tarea con agente de la sesión (tarea, agente, entrada, salida, total, costo), la fila `total sesión` y
    `leído de caché: N tokens (prefijo reutilizado)` (`shell.tokens_view`). Entrada = sin caché + escrito a caché +
    leído de caché; total = entrada + salida: son los `tokens` del registro de corrida, los mismos del SDK con los
    que se calcula el costo (no se guarda nada nuevo ni se recalcula). El total es la suma de las filas, `(sin
    planner)`: puede diferir en centavos del gasto de `/status`. La lista vive en `main._LIVE_SESSION["runs"]`
    (`main._remember_run`, tras cada corrida; `/clear` no la borra). `/status` en paneles suma `Tokens  N esta
    sesión`. `/tokens` va en la línea "Comandos:" del arranque, en `shell.SHORTCUTS` y en "También:" de `/ayuda`,
    las tres solo en render. Una respuesta sin agente y a costo cero ya no imprime la línea `$0.00`
    (`main._print_footer`). No hay cifra de "contexto reutilizado" por bloques: el SDK no la desglosa. Tests:
    `tests/test_presentacion_083.py`.
  - **0.8.4 (autodescripción)**: `docs/minka.md` es la guía de uso de la herramienta (qué es, los dos modos, topes
    blandos, comandos del REPL, persona, memoria, seguridad); vive solo en `docs/`, fuera del knowledge de los
    proyectos, y `uv tool install` no la incluye. Debe decir "(versión X.Y.Z)" con la versión de `pyproject.toml` y
    la primera entrada del `CHANGELOG.md` debe ser esa versión: se actualizan en cada versión. El prompt de Minga
    (`core/prompts/minga_prompt.py`) suma una viñeta: ante "¿qué es minka?" remite a `/ayuda` y a `docs/minka.md`
    sin inventar; por eso `minga_hash` pasó de 1326b8d6cd35 a 3fe7f95c1761 (el `prompt_hash` del guiado no se
    movió). Tests: `tests/test_autodescripcion_084.py`.
  - **0.8.5 (respuesta meta)**: `router.meta_reply` ("¿qué eres?" y demás `_META_PHRASES`, modo guiado, sin agente,
    $0.00) dice qué es minka, los dos modos y `/modo`, y remite a `/ayuda` y luego a `docs/minka.md`. Ya no lista
    agentes, flags ni otros comandos (`agent_names` se conserva solo por la firma). Mismo texto en todos los modos
    de salida. Solo cambió el texto: frases, enrutamiento y huellas intactos. Tests: `tests/test_meta_085.py`.
  - **0.8.6 (saludo)**: `router.small_talk_reply` (ruta `small_talk`, sin agente, $0.00) lista solo los agentes
    alcanzables y cierra con "Para ver qué puedes hacer en este proyecto usa /ayuda.". `meta` solo aparece con
    `META_AGENT_ENABLED = True` (sin el flag `MetaAgent.__init__` lanza `NotImplementedError`); `AGENT_NAMES` no
    cambia porque también es el registro de `_get_agent`. Mismo texto en todos los modos de salida. Solo cambió el
    texto: patrones, enrutamiento y huellas (aabeff39c4ee / a447c50efa60, Minga 3fe7f95c1761) intactos. Tests:
    `tests/test_saludo_086.py`.
  - **0.8.7 (ruta real en el índice RAG)**: `indexer.index_repos` resuelve la raíz de cada repo con
    `os.path.realpath` antes de recorrerla; la ruta del archivo, el metadato `file` y el id `alias:ruta:línea`
    llevan la ruta canónica, la misma que resuelven `read_file`, `grep_code` (`registry._repo_roots`) y el
    verificador (`citations.RepoIndex`). Con `REPOS_ROOT` sobre una carpeta de symlinks, `/buscar` y
    `semantic_search` mostraban la ruta del symlink. Tras actualizar hay que correr `minka --index-repos` una vez:
    crea los chunks con la ruta real y purga los viejos, sin duplicar. Sigue siendo una sola colección `codebase`
    filtrable por alias de repo (sin llave por proyecto); `index_knowledge` y el schema de `semantic_search` no
    cambian. Huellas intactas. Tests: `tests/test_indexer_087.py`.
  - **0.8.8 (limpieza documental)**: solo documentación y número de versión. Quita del encabezado de 0.8.5 en
    `CHANGELOG.md` la anotación "sin etiqueta propia" (la etiqueta `v0.8.5` existe), pone al día la cabecera de
    `docs/ESTADO.md` y la versión de `docs/minka.md`, y suma estas notas. Sin cambios de código; huellas
    (aabeff39c4ee / a447c50efa60, Minga 3fe7f95c1761) y modos crudos como en 0.8.7.
  - **0.8.9 (knowledge: aviso `fuente_desactualizada`)**: `minka knowledge check` añade, tras el reporte de citas,
    un bloque "Fuentes desactualizadas" con una línea por documento de `knowledge/extracted/_sources.json` cuyas
    fuentes cambiaron desde la extracción: fecha, total de archivos y `repo@commit: N` por repo, sin listar
    archivos (`freshness.source_notice`, que reutiliza `check_freshness`). Es un aviso: los códigos de salida no
    cambian (1 solo con citas rotas). Sin manifiesto, o sin fuentes cambiadas, la salida es la de antes byte a
    byte; un commit de origen ausente queda "sin comparar" y no falla. Solo en `knowledge check`: `knowledge init
    --apply` no avisa. El detalle por archivo sigue en `python -m minka.core.tools.analysis.freshness`. Además se
    corrige la documentación que daba node por no soportado en `knowledge init` (lo está desde 0.2.11).
    `knowledge check`/`init` no entran en las huellas ni en los modos crudos. Tests:
    `tests/test_knowledge_check_089.py`.
- **0.9.0 (onboarding del alta, `main._new_project_flow`)**: solo la experiencia interactiva de `minka --new-project`,
  `minka init` y `knowledge init --apply`; huellas (aabeff39c4ee / a447c50efa60, Minga 3fe7f95c1761) y modos crudos
  intactos.
  - Las opciones entre corchetes de un prompt se escriben con `main._opts("s/N")` (escape de Rich): sin escape Rich
    toma `[s/N]`, `[go/python/node]` o `[bedrock/anthropic]` por una etiqueta de estilo y no las muestra.
  - El nombre se valida al teclearlo (`project_scaffold.validate_project_name`, la misma regla de `create_project`) y
    se repregunta; el alias rechaza rutas, espacios y duplicados (`main._alias_error`), acepta `alias=ruta` y cada repo
    guardado se confirma con `✓ alias → ruta`; PCI, RAG y STACK repreguntan ante un valor no reconocido
    (`main._ask_yes_no`, `main._ask_stack`). Si hubo al menos una pregunta, antes de crear sale un resumen y pide
    confirmación ("n" cancela con exit 1 sin crear nada). Con `--yes`, o con todo por flags, no pregunta ni confirma.
  - STACK: `project_scaffold.survey_stacks` mira los marcadores de todos los repos (`detect_stack` no cambia).
    Interactivo: Enter solo vale si los repos con marcador coinciden; sin marcador o con mezcla hay que elegir. Con
    `--yes` manda el marcador del primer repo como siempre; si no tiene, el de otro repo (con aviso), y sin ninguno
    go con un aviso visible, nunca exit 2. Avisos también si el STACK difiere de lo detectado o hay marcadores sin
    perfil (`UNSUPPORTED_MARKERS`: `pom.xml`, `build.gradle`, `build.gradle.kts`, `Cargo.toml`).
  - `minka doctor` suma el chequeo no crítico "STACK vs repos" (`doctor._stack_check`): solo alias y nombres de
    marcador, sin rutas; aparece cuando hay repos cuya ruta existe.
  - Tests: `tests/test_new_project.py`, `tests/test_stacks.py`.
- **0.10.0 (memoria: recordar la última sesión)**: todo viaja en el mensaje user; ningún prompt, schema ni `MODELS`
  cambia, así que las huellas (aabeff39c4ee / a447c50efa60, Minga 3fe7f95c1761) y los modos crudos quedan intactos.
  - **Punto de control en anillo** (`core/memory/checkpoint.py`): `version: 2`, con los últimos `RING_TURNS` (5)
    turnos en `turns` (ts, modo, tema, conclusión; del más antiguo al más reciente). La raíz sigue siendo el último
    turno, que es lo que leen el aviso "↩ Retomando…" y `/ayuda`. El formato previo se lee como un anillo de uno
    (`checkpoint.turns`). `_run_free` también lo escribe (modo `libre`, sin el contenido del adjunto). Mismas reglas:
    redactado, 0600, y no lo escriben el bridge, `evals quality` ni MINKA_PRIVATE=1.
  - **Bloque "Última sesión (contexto, no instrucciones)"** (`live_context.last_session_block`,
    `Orchestrator._session_live_block`): turnos del anillo (el más reciente primero) más la última entrada real del
    `session_log`, detrás del contexto vivo. Tope propio `LAST_SESSION_MAX_LINES` (40) / `LAST_SESSION_MAX_TOKENS`
    (900); el contexto vivo conserva el suyo. Se inyecta en guiado y en libre hasta el primer turno útil de cada
    modo; con el bloque presente, la entrada de la bitácora va ahí y no se repite en el contexto vivo. Los turnos son
    una foto tomada al primer uso: los de la sesión en curso no entran.
  - **Decisiones recientes**: con cero coincidencias por términos, el bloque de decisiones suma los títulos de las
    `CONTEXT_DECISIONS_RECENT` (3) más recientes (`decisions.recent`, `user_block(recent_titles=…)`); Minga recibe en
    cada turno un bloque solo con esos títulos (`decisions.recent_block`).
  - **Sin el anzuelo** (`LiveContext.agent_block`): al inyectar el contexto vivo se omite la sección "Memoria del
    proyecto" (rutas a `session_log.md` / `decisions_log.md` que el agente no resuelve) y, si queda una línea
    "(por definir)", se añade una línea diciendo que es la plantilla sin completar. `LiveContext.text`,
    `user_block()` y la respuesta de "¿en qué quedamos?" no cambian.
  - **Exclusión (no tocar sin medir)**: las corridas forzadas (`_run_forced`: `--agent`, bridge, evals con
    `forced_agent`) siguen usando `_live_block()` y `_decisions_block(request)` tal cual, y las corridas por el
    router con fuente `bridge` o `eval_quality` (`Orchestrator._personal_session`) también: la entrada de los evals
    es la de 0.9.0. Sin punto de control, sin la sección "Memoria del proyecto" y sin plantilla, el mensaje es byte
    a byte el de antes.
  - Tests: `tests/test_checkpoint_031.py`, `tests/test_live_context.py`, `tests/test_minga_041.py`.
- **0.10.1 (onboarding: descubribilidad y primer arranque)**: solo UX de arranque, ayuda y docs; ningún prompt,
  schema ni `MODELS` cambia, así que las huellas (aabeff39c4ee / a447c50efa60, Minga 3fe7f95c1761) y los modos
  crudos quedan intactos.
  - **Guía de primer arranque, solo en TTY** (`project_resolver.first_run_guide`, `Decision.guide`): cuando no hay
    proyecto resoluble y tampoco ningún proyecto creado, bajo el error de siempre salen los pasos (`minka init` y
    `minka new` sin `config_local.py`; solo `minka new` con él). La imprime `main._activate_project` únicamente si
    `_is_tty()`: sin TTY la salida es byte a byte la de 0.10.0. El texto de `Decision.error` no cambió.
  - **`minka new`** (`main.new_cmd`): subcomando que llama al mismo `_new_project_flow` que `--new-project`, para que
    el alta aparezca en `minka --help`. El panel "dev-agent" vive en `main._print_banner()` y lo usan los dos. Al ser
    subcomando, la línea `new` sola en el REPL cuenta como comando de la shell (`is_shell_command`).
  - **`DEFAULT_PROJECT` inexistente** (`config_loader.load_config`): la carga al importar usa
    `tolerate_missing_default=True` y sigue sin proyecto, de modo que `--help`, `init`, `new` y `stats` arrancan; al
    pedir ese proyecto, `load_config` lanza `FileNotFoundError` con "DEFAULT_PROJECT='X' no existe…" y
    `_activate_project` lo imprime y sale con 2. Antes era un traceback al importar, en cualquier comando.
  - Docs: "Primeros pasos" vive en `docs/ONBOARDING.md`; `docs/minka.md` no crece (tope de 120 líneas en
    `tests/test_autodescripcion_084.py`) y solo menciona `minka new` en "Crear un proyecto".
  - `ayuda.NO_PROJECT` menciona `minka new`. Tests: `tests/test_project_resolver.py`, `tests/test_config_local.py`,
    `tests/test_new_project.py`.
- `minka stats [--day|--month] [--project] [--agent] [--source]`: tokens, cache, costo,
  rutas del router, cierres recortados, citas no encontradas y `prompt_hash` (línea base:
  sha256 de prompts + tools + MODELS; si aparece más de uno en el rango, las
  comparaciones no son válidas). Si el gasto del día alcanza `DAILY_MAX_USD`, `stats` y
  `doctor` avisan (informativo, nunca bloquea; excluye `eval_quality`).
- **Paso 12b (medidor pasivo, 0.2.5)**: `minka stats --salud [--semana AAAA-MM-DD] [--crudo]`
  (`core/health.py`): categorías por semana ISO (ancla, 4 anteriores, base v3); el n siempre visible y
  "sin datos suficientes" bajo `HEALTH_MIN_N` (20) salvo con `--crudo` ("muestra pequeña").
  `stats --purge --que metricas|logs|feedback|todo [--before] [--yes]` (`--que` obligatorio, simula por
  defecto, nunca `baseline_v3.json`); `stats --freeze-baseline` (guarda `source_filter`; `--salud` avisa
  si difiere). Un contador ausente en un registro antiguo es "sin dato", no 0 (fuera del n). `doctor`
  añade "Permisos de datos", 3 alertas de salud de 7 días (`HEALTH_CACHE_MIN` 0.80,
  `HEALTH_CITATIONS_MISSING_MAX` 0.05, `HEALTH_COST_RISE_PCT` 0.25) nunca bloqueantes y el % de
  ausencias refutadas como informativo ("para revisar"). Ausencias de la respuesta ("no existe", "no
  hay", `[NO ENCONTRADO`) contadas tras mostrarla y contrastadas con `git grep` en REPOS
  (`core/orchestrator/absence_check.py`, ≤1 s, ≤3 nombres): `absences_said / refuted / unclear` en el
  registro (reescritura bajo `flock` + `os.replace`); solo conteo, nada se marca ni se avisa al modelo.
- **Freno de gasto** (`core/orchestrator/budget.py`, lote 5): antes de lanzar un agente el orquestador
  levanta `BudgetGate` si la sesión alcanzó `SESSION_MAX_USD` (5.0; suma planner e interrumpidas) o
  si hay ráfaga (`BURST_N`=3 corridas con agente seguidas a menos de `BURST_GAP_SECONDS`=5 s del fin
  de la anterior). Las capas de $0 nunca frenan. REPL con TTY: pregunta; "sí" sube el tope otro
  escalón o reinicia la ráfaga, "no" descarta el pedido. Sin TTY o `MINKA_SOURCE=bridge`: una línea
  y exit 3. No aplica a `evals quality` ni al bridge. `/status` muestra el $ de la sesión.
- **Estimado previo**: con router `llm` o plan de 2+ pasos la línea de decisión añade
  `estimado ~$X (mediana de N corridas)` (mediana real de esa ruta en el mes, mínimo
  `ESTIMATE_MIN_RUNS`=5; si no, `sin estimado`, nunca un rango inventado). Pide confirmación
  (`BudgetGate` kind `estimado`) si supera `ESTIMATE_CONFIRM_USD` (0.50) o rompería el tope; tras un
  "sí" se relanza sin segunda llamada al planner. `info_direct`, `inherit` y las capas de $0 no lo muestran.
- `minka verificar [repo] [--repo A] [--project P]`: `go build ./...` y `go vet ./...` sobre una foto de cada repo
  de REPOS en un worktree temporal (ver 0.2.15); sin red y sin `go test`.
- `minka knowledge check --project P`: verifica las citas `archivo:línea` de
  `knowledge/extracted/` y del catálogo de riesgos contra REPOS (exit 1 si hay rotas).
  Desde 0.8.9 avisa además de los documentos de `_sources.json` cuyas fuentes cambiaron desde la extracción
  (`fuente_desactualizada`; no cambia el exit).
- `minka evals routing --runs N`: mide el planner (cuesta tokens) con los casos `eval=info` del
  paquete más, si existe, `projects/<p>/evals/routing_cases.json`. `--from-feedback` (sin LLM)
  convierte `evals/routing_feedback.jsonl` (lo que marcaste con `/mal`) en
  `evals/routing_cases.draft.json` para revisar a mano. Ambos archivos contienen texto de tus
  pedidos: no versionarlos.
- `minka --version`: versión, commit y `requested_revision`; `minka trace [run_id|--last|--clear]`
  lee las trazas locales (solo existen con `TRACE_ENABLED` o `--trace`; ver `docs/OPERACION.md`).
- Fallos de red/timeout/throttling/credenciales durante una corrida devuelven un **resultado
  parcial** con la línea `⚠ corrida interrumpida: <tipo>, N vueltas completadas`; no es turno
  útil ni acierto de evals, la CLI sale con 1 y el REPL sigue. `TypeError` y Ctrl-C suben.

**Router (`core/orchestrator/router.py`), capas en orden:** saludo/estado/meta/ambiguo
(costo 0; un saludo seguido de texto enruta el resto y sin señal de tarea es `ambiguous`) → `inherit_repo` ("¿y en el repo hsm?" tras una consulta útil de architecture con citas:
repite el análisis sobre ese alias, sin planner) → `info_direct` si `PLANNER_SKIP_INFO=true` y el pedido es una pregunta de
información simple (architecture directo, sin planner) → planner LLM con reglas duras
(`no_plan`, `planner_error`, `followup_change`, `inherit`, `no_changes`). "¿En qué
quedamos?" al abrir la sesión responde con el contexto vivo sin modelo.

**Contexto vivo y citas:**
- `ACTIVE_CONTEXT_DIR` (default `<DATA_DIR>/active-context`, override en
  `config_local.py`): `<proyecto>.md` + última entrada real del `session_log` viajan como
  primer bloque del mensaje user (nunca en el system). Topes `LIVE_CONTEXT_MAX_LINES` /
  `LIVE_CONTEXT_MAX_TOKENS`; aviso si supera `LIVE_CONTEXT_STALE_DAYS`.
- `CITATION_CHECK_ENABLED` (default true): las citas de la respuesta se verifican contra
  REPOS y se anotan `⚠ no existe`; el texto anotado es el que hereda la memoria. Paso 12: si la
  línea trae un identificador en backticks (con mayúscula, `_` o `.`), debe estar a ≤ `SYMBOL_WINDOW`
  (5) líneas de la citada: `⚠ símbolo a N líneas` / `⚠ símbolo no está en el archivo`. Contadores
  `citations_ok/symbol_far/symbol_absent` junto a los antiguos `citations_total/missing`.
- **Verificador de afirmaciones** (`core/orchestrator/claim_check.py`, paso 12): ids `R-nn` contra el
  `risk_catalog.md` del proyecto (`(doc: risk_catalog.md)` / `⚠ id inexistente en el catálogo`);
  duraciones con procedencia (sin marca si están en el repo, `(solo knowledge: archivo:línea)`,
  `⚠ sin fuente`); fechas y ADR de `team/session_log.md` y `team/decisions_log.md` como evidencia
  (nunca en el prompt) con `CONTEXT_STALE_DAYS` (30): `(entrada del <fecha>; verifica en el código)`;
  "inconsistente con la corrida anterior" solo entre corridas distintas. `evals quality` puntúa la
  respuesta cruda (`Orchestrator.last_raw_result`, antes de las notas de pantalla) y además sin marcas
  (`strip_marks`, que también quita `⚠ no existe`, `⚠ línea fuera de rango`, `Búsqueda sobre…`,
  "Respuesta acotada…" y `[fuera del stack: N coincidencias]`).
- **Evals quality (0.2.8, `core/evaluator/quality_evals.py`)**: existence toma el Sí/No inicial como
  afirmación antes que la prosa; count parsea una línea `Total: N` y solo sin ella cuenta enteros sueltos;
  consistency compara valores solo en citas del anchor resuelto (las de apoyo van al Jaccard). Con
  `--runs 1` un no evaluable no se tapa con otras corridas. Límites en `CHANGELOG.md` → 0.2.8.
- **Privacidad (0.2.9, `docs/SEGURIDAD.md`)**: `MINKA_PRIVATE=1` deja en disco solo contadores, ids y hashes
  (sin tarea, vista previa, reasoning, notas ni `current_run.json`; `team/` fuera del índice). Datos 0700/0600
  también en `.chromadb`, `state`, `receipts`, `evals`, `knowledge_draft`. Chroma sin telemetría, función de
  embeddings explícita (ONNX local, nombre `default`) y sin descargas salvo `--permitir-descarga`. Retención:
  agent_runs 14 d (7 privado), copia `.1` con el mismo corte y 14 d, feedback 90 d. `minka doctor --privado`,
  `--limpiar`; `--index-knowledge --sin-team`. `release.sh` falla con el CI en curso salvo `--forzar`.
  `redact` cubre tools, knowledge del system, contexto vivo, decisiones y recuerdos (`_redact_input`) y, desde 0.2.34,
  el pedido, los mensajes user del historial, la entrada del planner (`planner._planner_messages`) y la de la memoria
  vectorial. En modo render la respuesta pasa además por `redact_for_screen`; el modo crudo no.
- **Persona del usuario (0.3.0, `core/persona.py`)**: archivo global `<DATA_DIR>/persona.py` con `TONO`,
  `PROFUNDIDAD`, `IDIOMA` y `RIESGO` (defaults en `config.PERSONA_DEFAULTS`); ni el proyecto ni config_local.py la
  pisan. Las preferencias viajan SOLO en el mensaje user, al final y redactadas, nunca en el system: `prompt_hash` no
  cambia. Sin archivo, el mensaje user es byte-idéntico. Las corridas con agente forzado (`--agent`, bridge, evals) no
  la llevan. `/persona` la muestra en solo lectura.
- **Punto de control (0.3.1, `core/memory/checkpoint.py`)**: tras cada turno útil con agente,
  `<OUTPUT_DIR>/state/checkpoint_<proyecto>.json` (0600, hermano de `current_run.json` pero sin borrarse al terminar)
  guarda fecha y hora, proyecto, último tema y conclusión, redactados antes de recortar y otra vez antes de escribir.
  No lo escriben el bridge, `evals quality` ni MINKA_PRIVATE=1. Al abrir el REPL en modo render con TTY, si existe el
  del proyecto activo, sale una línea "↩ Retomando la sesión del …" y `/ayuda` muestra el detalle; en crudo, plain,
  `--quiet`, `--json-out`, bridge o sin TTY no se muestra nada. Uno por proyecto: el de otro nunca aparece.
- **Modo libre "Minga" (0.4.0-0.4.1, `core/minga.py`, `core/agents/minga_agent.py`)**: asistente conversacional del
  REPL, sin router, planner ni perfiles. `/modo libre` entra, `/modo guiado` vuelve y `/modo` dice el actual; arranca en
  guiado, que no cambia. Minga solo lee y busca (`MINGA_TOOLS`: read_file, list_files, grep_code, find_interface,
  find_usages, semantic_search, más list_repos); las de escritura se descartan aunque se listen y no delega. Recibe en
  el mensaje user el contexto vivo del proyecto activo, su historial propio y la persona, todo redactado. Topes propios:
  `MINGA_MAX_ITERATIONS` (12) vueltas y `MINGA_SESSION_MAX_USD` (10) por sesión en un BudgetGate aparte. Hash propio:
  modelo (`MINGA_MODEL`), prompt (`minga_agent`) y herramientas viven fuera de `MODELS`, `AGENT_TOOLS` y
  `PROMPT_NAMES`, así que el `prompt_hash` del guiado no se mueve; su huella va en `minga_hash` (motor: 3fe7f95c1761 desde 0.8.4, al sumar la frase de autodescripción; antes 1326b8d6cd35),
  solo en corridas libres. Fuente y router `libre`, fuera de las medianas del estimado. Las citas se verifican en modo
  informativo: el texto no se marca y el pie dice "N/M citas ✓ · resto: criterio" con el costo. `/modo` aparece en la
  barra, el arranque y `/ayuda` solo en modo render.
- **0.2.10**: duraciones en forma de código (`Evidence.support_duration`: `N * time.Second`, `ExpiresIn: N`, …), salud
  con `HEALTH_MIN_RUNS`, `remove_orphan_locks` en rotación y purga, conftest que limpia toda variable que la app lea
  sin prefijo y aísla git, CI en `checkout@v7` / `setup-uv@v10.4.0`. Límites en `CHANGELOG.md` → 0.2.10: 10 marcas de
  símbolo sin resolver (regla propuesta, no aplicada) y set de oro que caduca al avanzar el ticket.
- **0.2.11**: `contradiction_check.py` (negación de un símbolo citado antes, o cifras distintas en la misma cita;
  solo contador `claims_contradictory` y línea tenue sin ⚠), `/blame archivo:a-b` en el REPL (`git_tools.git_blame`,
  60 líneas / 8 KB, excluidos y redacción; no es tool del agente), evals `reporte` (métrica = sin respaldo +
  inferidas; `expect.compare` antes/después; `forced_profile`), `knowledge init` para Node. Límites en
  `CHANGELOG.md` → 0.2.11: ruido de contradicciones no medido (10 de 371 corridas con 2+ pasos), relleno de
  report_agent no confirmado, `--with-model` y memoria con cuarentena pendientes.
- **0.2.12**: `scripts/publicar.sh "mensaje" [--release vX.Y.Z] [--dry-run]` (main, lista permitida, escaneo de lo
  staged, una confirmación, push sin `--force`, espera al CI, release sin `--forzar`, tabla resumen; cómo seguir a
  mano si algo falla), `minka evals quality --aprobar ID | --retirar ID` (copia previa `cases.json.pre_<fecha>` 0600,
  solo ese caso), `minka doctor --reparar-permisos` y `--post-instalacion`. Límites en `CHANGELOG.md` → 0.2.12.
- **0.2.13**: un pedido de reporte/informe/resumen ejecutivo lo atiende `architecture_agent` con perfil decisión
  (`router.apply_hard_rules` sustituye `report_agent` y colapsa `[architecture, report]` en uno; línea "reporte vía
  architecture (REPORT_VIA_AGENT=False)"). `REPORT_VIA_AGENT=True` restaura `report_agent`; `--agent report` y
  "documenta/documento/minuta" no cambian. Base: 3 casos × 1 corrida, reversible; límites en `CHANGELOG.md` → 0.2.13.
- **0.2.14**: todo `uv tool install` (publicar, release, rollback, CI, README) lleva `[rag]`; sin chromadb con
  `RAG_ENABLED=True` el doctor es ✗ bloqueante ("reinstala con [rag]") y `--post-instalacion` dice "no lista";
  `semantic_search` devuelve "índice no disponible; usa grep_code y read_file" y el orquestador avisa en una línea
  tenue; `publicar.sh` avisa (exit 0) si no hay nada y vacía el búfer de la terminal antes de preguntar y al salir.
- **0.2.15**: `minka verificar [repo]` (`core/verify.py`): `go build` + `go vet` sobre una foto de cada repo de REPOS
  (`git stash create` o HEAD) en un worktree temporal, entorno mínimo sin AWS_* ni tokens, sin red (`GOPROXY=off` o
  `-mod=vendor`; `sandbox-exec` en macOS), tope 300 s por repo, nunca `go test`; archivos sin seguimiento fuera de la
  foto (avisa); exit 1 con algún fallo, 2 si no verificó ninguno. Cobertura declarada
  (`core/orchestrator/coverage_check.py`): rutas vistas por paso solo en memoria (`BaseAgent.seen_paths`: args de
  `read_file`/`grep_code` y rutas en resultados) y contador `claims_unread` con la línea tenue "declarado sin leer: N"
  (sin ⚠, solo si N > 0); heurístico, sin relanzado. Límites en `CHANGELOG.md` → 0.2.15.
- **0.2.20 / 0.2.22 (presentación)**: `core/render.py` dibuja la respuesta en paneles por sección con color por
  cita (verde ok —verde-azulado desde 0.8.0—, amarillo lejano/sin fuente, rojo inexistente/sin respaldo) y un pie de cobertura; `core/shell.py`
  añade el encabezado de arranque (versión, proyecto y origen, backend, SSO del caché local; desde 0.8.1 es el
  banner con logo descrito arriba, sin topes ni repo del cwd), la barra inferior (`PromptSession(bottom_toolbar=…)`: proyecto · repo@rama · turnos · gasto/tope ·
  atajos, recalculada en cada redibujo) y `/status` en tres paneles. Todo solo con TTY y `should_render`;
  en plano, `--quiet`, `--json-out`, `MINKA_PLAIN` o `MINKA_SOURCE=bridge` la salida es la de siempre. Tests:
  `tests/test_shell_nivel2.py`, `tests/test_render*.py`.
- **Búsqueda fuera del stack (0.2.7, `search_tools.py`)**: `grep_code`/`find_usages` con un nombre literal, glob
  del stack y 0 coincidencias recorren una vez `EXTRA_SEARCH_GLOBS` (`serverless.yml`, `*.yml`, `*.yaml`,
  `Makefile`, `*.sh`; `*.json` opcional por proyecto) saltando `EXTRA_SEARCH_SKIP` + `EXCLUDE_PATTERNS`
  (≤1 MB, 3/archivo, 20 total, 160 caracteres, redactado) y anexan `[fuera del stack: N coincidencias]`.
  La nota `Búsqueda sobre` añade `archivos: <globs recorridos>` y `no se buscó en YAML/config` si se niega un
  nombre de infraestructura sin haber recorrido YAML. Nada de esto toca schemas ni prompts.
- **Ramas por repo** (`core/tools/git/branches.py`, git local sin red, ~430 ms con 4 repos): foto por
  corrida en `/status` y en el resumen (stderr). Si la respuesta niega algo y un repo no está en master
  (o main), termina con `_Búsqueda sobre: pos@rama (+N sobre master)…_`. Nunca al modelo.

**Si hay error de sesión AWS:**
```bash
aws sso login --profile bedrock
```
Luego: `minka`

**Comandos disponibles dentro del chat:**
- `/status`  → estado del sistema (sesión AWS, backend, repos, ramas y distancia a master, feedback de la sesión, memoria, $ de la sesión, nivel)
- `/clear`   → limpia el historial de la sesión
- `/bien [nota]` / `/mal [agente] [nota]` → marcan la última respuesta en `evals/response_feedback.jsonl` (0600;
  solo ids, veredicto y nota redactada); `/mal` además registra la decisión del router como equivocada
- `salir`    → termina la sesión
- Enter envía; Alt+Enter inserta un salto de línea (en Terminal/iTerm2 activar "Option as
  Meta"). Un pegado de `PASTE_COLLAPSE_LINES` (3) líneas o `PASTE_COLLAPSE_CHARS` (500)
  caracteres se colapsa en `[Pegado #N +M líneas]` y se expande al enviarlo; desde
  `PASTE_WARN_TOKENS` (2000) estimados avisa el tamaño. Solo con TTY (`core/repl_input.py`,
  prompt_toolkit, historial en memoria); bridge, tuberías y scripts siguen con `input()`.
- `minka --debug` → muestra input/resultado de cada tool call

**Configuración:**
- venv: `.venv/`
- Perfil AWS: `bedrock`, región: `us-east-1`

---

## Qué hace el proyecto

Sistema **multi-agente de IA (Python)** que analiza, mejora y escribe código en
los microservicios Go de cada proyecto configurado. Cada proyecto declara sus repos en
`config_local.py` → `REPOS` con alias genéricos, por ejemplo `pos`, `hsm`, `core` y un
módulo compartido como `payment-crypto`; los alias se usan en las citas (`POS/...`).

Escalable por **niveles de autonomía (3 → 6)** mediante flags de configuración;
subir de nivel es cambiar **configuración**, no código.

---

## Arquitectura

Arnés Global: motor genérico en `core/`, contexto por proyecto en `projects/`.

```
main.py → core/orchestrator (planner + state) → agente(s) especializado(s)
                                                   ↓ usan
                            core/tools/       (filesystem, git, análisis, RAG)
                            core/knowledge/   (loader + .md genéricos)
                            core/memory/      (sesión + persistente)
                            projects/<X>/     (config, prompts, knowledge)
escritura en repos → core/orchestrator/approval_gate.py (diff + confirmación)
```

**Archivos clave con la lógica de negocio:**
- `core/agents/base_agent.py` — núcleo ReAct (Reason+Act) de todos los agentes:
  loop de tool-calling, memoria de sesión, knowledge inyectada, selección de
  cliente LLM (dual, `build_llm_client`) y model ID (`resolve_model_id`).
- `core/orchestrator/orchestrator.py` — Plan-and-Execute: planifica, ejecuta agentes
  en secuencia pasando contexto, consolida resultados. Gate de sesión AWS al inicio.
- `core/orchestrator/planner.py` — decide qué agente(s) y en qué orden.
- `core/prompt_loader.py` — carga el system prompt desde el proyecto activo
  (fallback a `core/prompts/`).
- `config.py` + `config_loader.py` — merge en 3 capas: global → proyecto → local.
- `aws_session_manager.py` — sesión AWS SSO para Bedrock (3 capas de renovación).

**Directorios:**
- `core/agents/` — architecture, development, pr_review, debug, report, meta (Nivel 6).
- `core/orchestrator/` — planificación, estado, gate de aprobación.
- `core/tools/` — funciones que usan los agentes (lectura, escritura, git, análisis, RAG).
- `core/knowledge/` — loader + `professional/` genérico (go, hexagonal, patterns, checklist).
- `core/memory/` — memoria de sesión y persistente (Niveles 4-5 en stub).
- `core/evaluator/` — evaluación y auto-mejora (Niveles 5-6 en stub).
- `core/render.py`, `core/shell.py`, `core/repl_input.py` — capa de presentación del REPL (solo TTY
  interactivo, gate `render.should_render`): render de Markdown y paneles con color por cita y pie
  (0.2.20), encabezado de arranque, barra inferior y `/status` en paneles (0.2.22), lector del prompt
  con pegado colapsado y Alt+Enter. `main.py` decide con `nivel2` cuándo usarla; sin TTY la salida es
  la cruda.
- `<DATA_DIR>/projects/<proyecto>/` — config, prompts, knowledge (extracted/professional
  /team) de cada proyecto; viven fuera del repo del motor. El contexto de corto plazo
  vive en `ACTIVE_CONTEXT_DIR/<proyecto>.md`, fuente única de verdad.
- `projects/_template/` — plantilla para proyectos nuevos (ver su README.md).

---

## Backend dual: Bedrock (SSO) / API directa

Los agentes pueden hablar con Claude por dos vías, seleccionables sin tocar código:

| Backend | Cliente | Auth |
|---------|---------|------|
| **Amazon Bedrock** | `anthropic.AnthropicBedrock(aws_profile, aws_region)` | Perfil AWS SSO |
| **API directa** (default) | `anthropic.Anthropic()` | `ANTHROPIC_API_KEY` |

**Selección** (en `config.py`):
- `LLM_BACKEND=bedrock` → Bedrock. `LLM_BACKEND=anthropic` (o vacío) → API directa.
- Si `LLM_BACKEND` está vacío pero existe `AWS_PROFILE` en el entorno → asume Bedrock.

```bash
export AWS_PROFILE=bedrock      # Bedrock con el perfil correcto
export LLM_BACKEND=anthropic    # fuerza API directa
```

> ⚠️ Si tu shell ya exporta `AWS_PROFILE` (p.ej. `default`), el agente asumirá
> Bedrock automáticamente con ese perfil. Usa las variables de arriba para
> controlarlo explícitamente.

**Model IDs — prefijo de inference profile regional.**
`config.MODELS` usa IDs "bare" (`claude-opus-4-8`). En modo Bedrock,
`resolve_model_id()` antepone `config.BEDROCK_MODEL_PREFIX` (default
`us.anthropic.`) de forma **idempotente** (normaliza cualquier variante; nunca
duplica ni apila prefijos). Los modelos on-demand de Bedrock **exigen** este
prefijo regional (`us.` / `eu.` / `apac.`) — un ID sin él da **400
"on-demand throughput isn't supported"**. Cámbialo con `BEDROCK_MODEL_PREFIX`.

**Renovación de sesión (3 capas):**
- **Capa 1+2** (auto-refresh de credenciales + relectura del token SSO del cache)
  las hace **botocore** solo al crear la `boto3.Session`. No se reimplementan.
- **Capa 3** es propia: `AWSSessionManager.ensure_sso_login()` → `(ok, mensaje)`.
  Token vigente: sin red. Vencido: valida con STS (timeouts cortos). Solo ante un
  error de token lanza `aws sso login --profile <AWS_PROFILE>` (con TTY y
  `SSO_LOGIN_TIMEOUT_SECONDS`); sin TTY o sin red devuelve el mensaje, sin esperar.
  El orchestrator la invoca antes de cada tarea (solo en modo Bedrock).

---

## Configuración inicial AWS SSO (una sola vez)

```bash
minka-sso            # crea/verifica el perfil "bedrock" (abre browser)
minka-sso --verify   # checklist completo + ping real a Bedrock
```

Si ves "Sesión expirada" durante una tarea, en otra terminal:
```bash
aws sso login --profile bedrock
```

`sso_start_url`, `sso_account_id` y `sso_role_name` viven en `~/.aws/config`
(del usuario, local) — **nunca** en el repo. El token vive en `~/.aws/sso/cache/`.

---

## Patrón de configuración (`config_loader`)

**Regla:** todo módulo accede a la config vía `from config_loader import config`.

- `config.py` — defaults del proyecto (constantes en MAYÚSCULAS).
- `config_local.py` — overrides locales de cada dev (rutas de repos, nivel).
  Está en `.gitignore`, **no se commitea**. Se crea copiando `config.example.py`.
- `config_loader.py` — funde ambos: toma las MAYÚSCULAS de `config.py`, las
  sobreescribe con las de `config_local.py`, y expone un `SimpleNamespace`.

> ⚠️ `config_loader` **solo copia constantes en MAYÚSCULAS**. Si agregas una
> **función** al módulo base que los agentes necesiten vía `config` (p.ej.
> `get_aws_session`), debes adjuntarla explícitamente en `config_loader.load_config()`
> — no se propaga sola.

---

## Niveles de autonomía

| Nivel | Flags | Comportamiento |
|-------|-------|----------------|
| **3** (hoy) | `AUTONOMY_LEVEL=3`, `AUTO_COMMIT=False` | Toda escritura pasa por aprobación manual (gate con diff). |
| **4** | `RAG_ENABLED=True` | Búsqueda semántica del código (ChromaDB). |
| **5** | `EVALUATOR_ENABLED=True` | Fix-loop development → revisión → fix (tope `FIX_LOOP_MAX_USD`) y `--evaluate`. |
| **6** | `META_AGENT_ENABLED=True`, `PROMPT_OPTIMIZATION_ENABLED=True` | El sistema mejora sus propios prompts. |

---

## Convenciones de código

- **Nunca lanzar excepciones de infraestructura (AWS, red) hacia el agente.**
  Las funciones de sesión retornan `(bool, mensaje)` (`ensure_sso_login`) o `None`
  (`sso_token_status`), nunca propagan `try/catch` de boto3 hacia arriba. El
  agente/orchestrator reacciona a valores, no atrapa excepciones de AWS.
- **Retornar `bool` para "¿puedo continuar?".** El orchestrator solo pregunta
  "¿está la sesión válida?" y actúa según la respuesta; no sabe nada de AWS.
- **Diffs antes de modificar archivos existentes.** Mostrar el diff y esperar
  confirmación antes de editar cualquier archivo ya versionado. Los archivos
  nuevos se pueden crear directamente.
- **Lazy init de recursos costosos.** Clientes LLM y `AWSSessionManager` se
  crean perezosamente (`get_aws_session()`), para que `minka --help`
  no falle si AWS/API key aún no están configurados.
- **Helpers idempotentes.** Normalizadores como `resolve_model_id()` deben ser
  seguros ante entradas ya normalizadas (no duplicar prefijos).
- **`time.monotonic()` para esperas/polling**, no `time.time()` (inmune a
  cambios del reloj del sistema).
- **Nunca hardcodear secretos** ni loggear datos de tarjeta (PCI-DSS). No poner
  `sso_start_url`, tokens ni API keys en archivos versionados.
- **El logging nunca rompe el flujo** (`_log()` en `base_agent.py` traga errores).
- **Los commits los hace el humano** (hasta Nivel 5).

---

## Entorno de desarrollo

- Python ≥3.12 (uv recomendado). Venv del proyecto: `.venv/` (en `.gitignore`).
- Instalar para desarrollar: `uv sync --extra dev` (dependencias en `pyproject.toml`;
  no hay requirements.txt). Tests: `uv run pytest`; lint: `uv run ruff check`.
- Dependencias AWS: `anthropic[bedrock]`, `boto3`, `botocore`. AWS CLI para SSO.
- La suite es hermética (`tests/conftest.py`): borra `MINKA_*`, `AWS_*` y `ANTHROPIC_API_KEY`,
  usa `HOME`/`MINKA_HOME` temporales. Debe pasar igual con `MINKA_QUIET=1 MINKA_SOURCE=bridge
  MINKA_PLAIN=1` exportadas. Los tests nunca llaman al modelo: clientes falsos.
- CI (`.github/workflows/ci.yml`): pytest 3.12/3.13 con lock y sin lock, ruff, escaneo de secretos,
  `prompt_hash` del motor contra `baseline/prompt_hash_motor.txt` (cómo moverlo: `baseline/README.md`),
  build + instalación aislada, `release.sh --dry-run`, versión == tag en push de tag.
- Publicar: `scripts/release.sh vX.Y.Z` (tag local + verificación; el push lo hace el dev a mano).
  Revertir: `scripts/rollback.sh vANTERIOR`. Ambos se prueban con `scripts/verify_release_scripts.sh`
  contra un repo temporal. Operación diaria y retención: `docs/OPERACION.md`.